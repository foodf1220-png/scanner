# -*- coding: utf-8 -*-
"""
go_core.py - "가는 차트" (급등 추세) 10시 점수. 백테스트(go_backtest.py)와 모의(vw_live.py 의 B 전략)가 같은 코드를 씀
2026-12-08 사용자 지정: 모의매매에 대박 패턴 신호 하나 더 (사용자가 붙여넣은 분석 - 시가 대비 +10% 이상 오르고 고가 근처에서
마감한 급등주의 공통점, 모두 10시 전에 보이는 모양)

[10시 체크 5개] 뉴욕 09:30~09:59 정규장 1분봉 (10:00 봉은 아직 안 봄 -> 미래 데이터 없음)
  1. 시가가 고점이 아님: 첫 30분 고점이 개장 10분 이후에 나옴 (hi_after_min)
  2. VWAP 위에 머무름: 첫 30분 1분봉 중 종가 >= 그 시각 누적 VWAP 인 봉 비율 >= above_vwap_pct
  3. 첫 30분 범위 상단: (09:59 종가 - 30분 저가) / (30분 고가 - 30분 저가) >= range_pos_min (상단 40% 안 = 0.6)
  4. 10분마다 저점이 높아짐: 09:30~39 저가 < 09:40~49 저가 < 09:50~59 저가
  5. 프리마켓 고가를 넘김: 09:59 종가 > 프리마켓 (04:00~09:29) 고가
[신호] 갭 +10% 이상 · 09:59 종가 $1 이상 · 09:59 까지 거래대금 $100만 이상 · 점수 >= score_min (5 = 만점)
  -> 10:00 봉 시가에 매수 (실시간: 10:00 봉 시작 직후 토스 현재가). 익절·손절은 vw_core.sim_exit (+6/-6), 15:58 정리
[주의] 붙여넣은 분석의 결론: 0점은 거의 안 감 (거르기에 유용), 5점 만점도 3개 중 2개는 밀림 (따라 사기엔 돈이 안 됨)
"""
import numpy as np
import pandas as pd

import fl_core as FC
import vw_core as VC

GO_DEFAULTS = {
    "check_et": "10:00",
    "gap_min_pct": 10.0,
    "min_price": 1.0,
    "min_dollar_vol": 1_000_000,
    "score_min": 5,
    "hi_after_min": 10,
    "above_vwap_pct": 70.0,
    "range_pos_min": 0.6,
    "min_bars": 20,
}
CHECK_KO = ("시가 뒤 고점", "VWAP 위", "범위 상단", "저점 상승", "프리마켓 고가 돌파")


def go_cfg(cfg):
    """vw_config.json 의 go 항목 (없으면 기본값)"""
    return {**GO_DEFAULTS, **{k: v for k, v in (cfg.get("go") or {}).items() if not k.startswith("_") and k != "variants"}}


def split_pre(raw, W):
    """야후 1분봉 (prepost=True) -> (그날 정규장 봉, 그날 프리마켓 고가 또는 None)"""
    reg = FC.regular_1m(raw, W)
    if raw is None or len(raw) == 0:
        return reg, None
    df = raw.dropna(subset=["High"])
    idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
    t = idx.tz_convert(FC.ET_S)
    pre = df[(t >= W["open"].normalize() + pd.Timedelta(hours=4)) & (t < W["open"])]
    return reg, (float(pre["High"].max()) if len(pre) else None)


def score(bars, pm_high, G, W):
    """bars = 그날 정규장 1분봉 (check_et 전 봉만 사용). 점수·항목별 값 dict, 봉이 모자라면 None"""
    chk = VC._hm(G["check_et"])
    b = bars[[(t.hour * 60 + t.minute) < chk for t in bars.index]] if len(bars) else bars
    if len(b) < G["min_bars"]:
        return None
    D = VC.day_arrays(b)
    o0 = W["open"]
    mins = np.array([(t - o0).total_seconds() / 60 for t in b.index])
    h, l, c, vw = D["h"], D["l"], D["c"], D["vw"]
    hi_min = float(mins[int(np.argmax(h))])
    above = float(np.mean(c >= vw) * 100)
    hi, lo = float(h.max()), float(l.min())
    pos = (float(c[-1]) - lo) / (hi - lo) if hi > lo else 0.0
    span = (chk - (o0.hour * 60 + o0.minute)) / 3
    lows = [float(l[(mins >= span * j) & (mins < span * (j + 1))].min()) if np.any((mins >= span * j) & (mins < span * (j + 1)))
            else np.nan for j in range(3)]
    rising = bool(not np.isnan(lows).any() and lows[0] < lows[1] < lows[2])
    pm_break = bool(pm_high is not None and c[-1] > pm_high)
    checks = [hi_min >= G["hi_after_min"], above >= G["above_vwap_pct"], pos >= G["range_pos_min"], rising, pm_break]
    return dict(score=int(sum(checks)), checks=[bool(x) for x in checks], hi_min=hi_min, above_pct=above, range_pos=pos,
                lows=lows, pm_high=pm_high, pm_gap_pct=((c[-1] / pm_high - 1) * 100) if pm_high else None,
                close=float(c[-1]), open=float(D["o"][0]), vwap=float(vw[-1]), dollar_m=float(D["dollar"][-1] / 1e6),
                t_last=b.index[-1])


def passes(s, gap, G):
    """신호 조건 (점수 외 갭·가격·거래대금 포함). 맞으면 None, 아니면 이유"""
    if s is None:
        return "10시 전 1분봉 부족"
    if gap < G["gap_min_pct"]:
        return f"갭 +{gap:.0f}% ({G['gap_min_pct']:g}% 이상만)"
    if s["close"] < G["min_price"]:
        return f"가격 {FC.money(s['close'])} (${G['min_price']:g} 이상만)"
    if s["dollar_m"] * 1e6 < G["min_dollar_vol"]:
        return f"거래대금 ${s['dollar_m']:.1f}M"
    if s["score"] < G["score_min"]:
        return f"{s['score']}점 ({G['score_min']}점 이상만)"
    return None


def check_text(s):
    """'✅시가 뒤 고점(20분) ✅VWAP 위(93%) ...' 한 줄씩"""
    vals = (f"{s['hi_min']:.0f}분째", f"{s['above_pct']:.0f}%", f"{s['range_pos']:.2f}",
            "→".join(FC.money(x) for x in s["lows"]) if not np.isnan(s["lows"]).any() else "-",
            (f"{s['pm_gap_pct']:+.1f}%" if s["pm_gap_pct"] is not None else "프리마켓 없음"))
    return [f"{'✅' if ok else '❌'} {name} ({val})" for ok, name, val in zip(s["checks"], CHECK_KO, vals)]
