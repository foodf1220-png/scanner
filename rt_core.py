# -*- coding: utf-8 -*-
"""
rt_core.py - ⚡ 실시간돌파매매 판단 (모의, vw_live.py 의 RTPaper 가 씀). 2026-12-12 사용자 지정:
  '실시간으로 10% 이상 빠르게 스캔해서 급등한 돌파 차트 들어가서 7% 로 빠르게 먹고 나오는 매매, 5분 안에 5% 부근 안 오면 청산,
   손절 -3%, 매매 들어갔을 때 실시간 딜레이 계산해서'

[검색] scan_sec (15초) 마다 야후 '+10% 이상' 검색 (0.3초) -> 보통주 · 전일 대비 +chg_min_pct · $min_price · 오늘 거래대금
       $min_dollar_vol 이상 -> 감시 (거래대금 큰 순서 max_watch 종목)
[돌파 준비] 1분봉 마감마다: 감시 종목의 당일 고가 (끝난 정규장 1분봉) 가 base_bars (2) 개 봉 전 이상에 나왔으면
       (= 고가를 찍고 잠시 쉼) 그 고가가 '돌파 기준가'
[돌파] poll_sec (2초) 마다 토스 현재가 (여러 종목 한 번에): 기준가를 넘으면 돌파. 기준가 +max_chase_pct (1%) 넘게 이미 뛰었으면
       추격 안 함. 그 순간도 전일 대비 +chg_min_pct 이상이어야. 기준가마다 한 번
[체결 딜레이] 실전 봇은 신호 -> 주문까지 보통 6~9초 (12/10 실전 기록 분석) -> 돌파 감지 entry_delay_sec (8초) 뒤의 토스 현재가로
       가상 체결 (+ 가격대별 슬리피지). 거래마다 신호가·체결가·딜레이 초·딜레이 %·토스 시세 시각 지연을 기록
[청산] 익절 / 손절 (체결가 기준, vw_config rt.variants), 진입 early_min 분 지나도록 최고가가 +early_need_pct 에 못 갔으면
       그때 가격으로 청산, 진입 hold_min 분 지나면 청산 (둘 다 '시간 청산', 0 = 없음). 뉴욕 15:58 정리
       처음 (12/12 낮) 익절 +7 · 5분 안 +4.5% -> 12/12 저녁 20거래일 분석 뒤 익절 +3 · 5분 안 +2% · 최대 60분
       (청산 규칙 352개 전부 거래당 -0.9% 안팎 · 비용 전 0 = 돌파 진입에 우위 없음, 덜 나쁜 것으로 바꾼 것 - vw_config _설명 rt)
[신호만] 12/12 밤 사용자 '모의매매는 하지말고 신호만 나오게' -> signal_only: 돌파 순간 🧪 알림 + 기록만 (종목당 하루
       max_signals_per_ticker 번), 장 마감에 신호 목록. 위 청산 규칙은 signal_only 끄면 다시 쓰임
"""
import numpy as np
import pandas as pd

RT_DEFAULTS = {
    "title": "⚡ 실시간돌파매매",
    "scan_sec": 15,
    "chg_min_pct": 10.0,
    "min_price": 1.0,
    "min_dollar_vol": 1_000_000,
    "max_watch": 40,
    "base_bars": 2,
    "max_chase_pct": 1.0,
    "poll_sec": 2,
    "entry_delay_sec": 8,
    "max_quote_age_sec": 30,
    "early_min": 5,
    "early_need_pct": 4.5,
    "signal_only": False,                # True = 돌파 알림만 (가상 매수·청산 없음) - 12/12 밤~ vw_config 에서 켬
    "max_signals_per_ticker": 1,         # 신호만일 때 종목당 하루 알림 수
}


def rt_cfg(cfg):
    """vw_config.json 의 rt 항목 (없으면 기본값)"""
    return {**RT_DEFAULTS, **{k: v for k, v in (cfg.get("rt") or {}).items() if not k.startswith("_") and k != "variants"}}


def scan_filter(quotes, uni, day, R, epoch_date):
    """야후 검색 결과 -> {종목: dict(pc, chg, px, dollar_m)} (거래대금 큰 순서 max_watch 개). epoch_date = 야후 시각 -> 뉴욕 날짜"""
    out = []
    for x in quotes:
        s = x.get("symbol")
        if s not in uni or epoch_date(x.get("regularMarketTime")) != day:
            continue
        px, pc, vol = x.get("regularMarketPrice") or 0, x.get("regularMarketPreviousClose") or 0, x.get("regularMarketVolume") or 0
        if pc <= 0 or px < R["min_price"]:
            continue
        chg = (px / pc - 1) * 100
        dollar = px * vol
        if chg < R["chg_min_pct"] or dollar < R["min_dollar_vol"]:
            continue
        out.append((s, dict(pc=float(pc), chg=round(chg, 2), px=float(px), dollar_m=round(dollar / 1e6, 3))))
    out.sort(key=lambda a: -a[1]["dollar_m"])
    return dict(out[: int(R["max_watch"])])


def arm_level(bars, R):
    """끝난 정규장 1분봉 -> 돌파 기준가 dict(level, t_hod) 또는 None.
    당일 고가가 마지막 봉보다 base_bars 개 이상 앞에 있어야 (같은 고가를 다시 찍으면 그 봉부터 다시 셈)"""
    if bars is None or len(bars) < R["base_bars"] + 1:
        return None
    h = bars["High"].to_numpy(dtype=float)
    if np.isnan(h).all():
        return None
    hi = np.nanmax(h)
    idx = int(np.flatnonzero(h >= hi)[-1])
    if len(h) - 1 - idx < R["base_bars"]:
        return None
    return dict(level=float(hi), t_hod=pd.Timestamp(bars.index[idx]))


def breakout(px, level, R):
    """현재가 vs 기준가: 'buy' (넘음, 추격 한도 안) / 'chase' (너무 뜀) / None (아직)"""
    if px is None or px <= level:
        return None
    return "buy" if px <= level * (1 + R["max_chase_pct"] / 100) else "chase"


def held_min(p, now):
    return (pd.Timestamp(now) - pd.Timestamp(p["t_in"])).total_seconds() / 60


def early_exit(p, now, R):
    """진입 early_min 분 지났는데 최고가가 체결가 +early_need_pct 에 못 감 -> True (early_min 0 = 이 규칙 없음)"""
    if not R.get("early_min"):
        return False
    return held_min(p, now) >= R["early_min"] and p.get("peak", p["E"]) < p["E"] * (1 + R["early_need_pct"] / 100)


def hold_exit(p, now, hold):
    """진입 hold 분 지남 -> True (hold 0 = 시간 제한 없음)"""
    return bool(hold) and held_min(p, now) >= hold
