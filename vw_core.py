# -*- coding: utf-8 -*-
"""
vw_core.py - VWAP 2.5σ 양봉 매매법 공통 판단 (1분봉 정규장). 백테스트(vw_backtest.py)와 실시간 모의(vw_live.py)가 같은 코드를 씀

[한 줄] 갭 상승 급등주가 그날 VWAP 보다 평소 흔들림(σ)의 2.5배 넘게 빠진 자리에서 처음 양봉이 나오면 다음 봉 시가에 사서
        정해진 % 에 익절·손절, 일정 시간 안에 정리
[지표] 09:30 부터 봉 i 까지 누적 (봉 i 가 끝난 뒤 판단 -> 미래 데이터 없음)
  대표가 = (고가 + 저가 + 종가) / 3
  VWAP   = Σ(대표가 x 거래량) / Σ거래량
  σ      = √( Σ(대표가² x 거래량) / Σ거래량 - VWAP² )
  하단선 = VWAP - k x σ   (k = sigma_k, 기본 2.5)
[신호] 봉 i (시작 시각 기준 뉴욕 09:51 ~ 15:00):
  ① 갭 상승 >= gap_min_pct (그날 시가 / 전일 종가, 종목 단위로 확인)
  ② 종가 >= min_price ($1)  ③ 09:30 부터 거래대금 Σ(대표가 x 거래량) >= min_dollar_vol ($100만)
  ④ 종가 <= 하단선  ⑤ 양봉 (종가 > 시가)
  -> 다음 봉 시가에 매수 (실시간: 봉 끝난 직후 현재가)
[계좌 규칙] (버전마다 따로) 동시 보유 max_positions, 같은 종목 보유 중 추가 매수 없음·하루 max_entries_per_ticker 번,
  그날 실현 손실이 자본의 day_stop_pct % 에 닿으면 그날 신규 매수 끝, loss_streak 연속 손실이면 rest_min 분 쉼
"""
import copy
import json
import os

import numpy as np
import pandas as pd

import fl_core as FC
from fl_core import round_near

CONFIG_FILE = os.path.join(FC.HERE, "vw_config.json")
VW_DEFAULTS = {
    "sigma_k": 2.5,
    "gap_min_pct": 10.0,
    "min_price": 1.0,
    "min_dollar_vol": 1_000_000,
    "sig_start_et": "09:51",
    "sig_end_et": "15:00",
}
ACCOUNT_DEFAULTS = {
    "capital": 10000.0,
    "trade_usd": 1000.0,
    "max_positions": 3,
    "max_entries_per_ticker": 3,
    "day_stop_pct": 2.0,
    "loss_streak": 3,
    "rest_min": 30,
}


def load_config(path=CONFIG_FILE):
    """vw_config.json -> 시간표·비용은 fl_core 기본값 위에, pattern·account 는 위 기본값 위에.
    research = bf_research.Research 가 읽는 모양 (버전·수수료·확인 주기)"""
    with open(path, encoding="utf-8") as f:
        user = json.load(f)
    cfg = copy.deepcopy(FC.DEFAULTS)
    for k, v in user.items():
        if not k.startswith("_") and k not in ("pattern", "account", "variants"):
            cfg[k] = v
    strip = lambda d: {k: v for k, v in (d or {}).items() if not str(k).startswith("_")}
    cfg["pattern"] = {**VW_DEFAULTS, **strip(user.get("pattern"))}
    cfg["account"] = {**ACCOUNT_DEFAULTS, **strip(user.get("account"))}
    cfg["research"] = dict(enabled=True, fee_pct=float(user.get("fee_pct", 0.1)), tick_sec=float(user.get("tick_sec", 4)),
                           price_ranges=[], variants=user["variants"])
    return cfg


def sigma_of(v, P):
    return float(v.get("sigma_k") or P["sigma_k"])


def bar_et(t):
    """신호 봉 시작 시각 -> 뉴욕 'HH:MM'"""
    return f"{pd.Timestamp(t).tz_convert(FC.ET_S):%H:%M}"


def filter_reason(v, P, f):
    """버전 조건에 안 맞으면 이유, 맞으면 None (모의 봇 VWPaper.reject · 백테스트 pick 공용)
    f: dist_sigma (VWAP 아래 몇 σ) · sigma_pct (σ / VWAP %) · bar (신호 봉 뉴욕 HH:MM). 없는 값은 확인 안 함
    filter.min_sigma_pct = σ 가 VWAP 의 이 % 이상만 / filter.before_et = 신호 봉이 뉴욕 이 시각 전만"""
    k = sigma_of(v, P)
    if f.get("dist_sigma") is not None and f["dist_sigma"] < k:
        return f"VWAP -{f['dist_sigma']:.1f}σ ({k:g}σ 이상만)"
    flt = v.get("filter") or {}
    lo = flt.get("min_sigma_pct")
    if lo and (f.get("sigma_pct") or 0) < lo:
        return f"σ {f.get('sigma_pct', 0):.1f}% ({lo:g}% 이상만)"
    end = flt.get("before_et")
    if end and f.get("bar") and _hm(f["bar"]) >= _hm(end):
        return f"신호 봉 뉴욕 {f['bar']} ({end} 전만)"
    return None


# ═════════════════════ 지표 ═════════════════════
def day_arrays(bars):
    """그날 정규장 1분봉 (fl_core.regular_1m 결과) -> 배열 + 누적 VWAP·σ·거래대금. 봉 없으면 None"""
    if bars is None or len(bars) == 0:
        return None
    o, h, l, c = (bars[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    v = bars["Volume"].to_numpy(float)
    tp = (h + l + c) / 3
    cv, cpv, cp2v = np.cumsum(v), np.cumsum(tp * v), np.cumsum(tp * tp * v)
    with np.errstate(invalid="ignore", divide="ignore"):
        vw = np.where(cv > 0, cpv / np.where(cv > 0, cv, 1), np.nan)
        var = np.where(cv > 0, cp2v / np.where(cv > 0, cv, 1) - vw * vw, np.nan)
    sd = np.sqrt(np.clip(var, 0, None))
    t = bars.index
    hm = np.array([x.hour * 60 + x.minute for x in t])
    return dict(o=o, h=h, l=l, c=c, v=v, t=t, hm=hm, vw=vw, sd=sd, dollar=cpv, n=len(c))


def _hm(s):
    a, b = s.split(":")
    return int(a) * 60 + int(b)


def signal_at(D, i, P, k):
    """봉 i 가 신호면 특징 dict, 아니면 None (봉 i 까지 데이터만 사용). 갭 조건은 종목 단위로 밖에서 확인"""
    if not (_hm(P["sig_start_et"]) <= D["hm"][i] <= _hm(P["sig_end_et"])):
        return None
    c, o, vw, sd = D["c"][i], D["o"][i], D["vw"][i], D["sd"][i]
    if not (c >= P["min_price"] and D["dollar"][i] >= P["min_dollar_vol"] and sd == sd and sd > 0):
        return None
    lower = vw - k * sd
    if not (c <= lower and c > o):
        return None
    return dict(i=i, t=D["t"][i], bar_open=float(o), bar_close=float(c), vwap=float(vw), sigma=float(sd), lower=float(lower),
                sigma_pct=float(sd / vw * 100), dist_sigma=float((vw - c) / sd), dollar_m=float(D["dollar"][i] / 1e6), k=k)


def scan_day(D, P, k):
    """그날 모든 신호 (봉 순서)"""
    if D is None:
        return []
    return [s for s in (signal_at(D, i, P, k) for i in range(D["n"])) if s]


# ═════════════════════ 청산 (백테스트) ═════════════════════
def levels(E, v):
    return round_near(E * (1 + v["tp_pct"] / 100)), round_near(E * (1 - v["sl_pct"] / 100))


def sim_exit(D, k, v, cfg, flat, fee=None):
    """봉 k 시가에 매수 -> (수익률 %, 청산 시각, 이유, 진입 시각, 체결가 E, 청산가 X)
    봉 k 부터 확인: 시가가 손절·익절 밖이면 시가 (k 봉은 시가 = 진입가라 해당 없음), 같은 봉에 둘 다 닿으면 손절 먼저.
    진입 후 hold_min 분이 된 봉의 시가에 시간 청산, 전량 청산 시각 flat 이면 그 봉 시가. 청산가에서 슬리피지 빼고 수수료 x 2"""
    fee = float(cfg.get("fee_pct", 0.1)) / 100 if fee is None else fee
    o, h, l, c, t = D["o"], D["h"], D["l"], D["c"], D["t"]
    slip = lambda x: FC.slip_pct(x, cfg) / 100
    E = o[k] * (1 + slip(o[k]))
    TP, SL = levels(E, v)
    hold = float(v.get("hold_min") or 0)
    dead = t[k] + pd.Timedelta(minutes=hold) if hold else None
    X, why, tx = None, "flat", None
    for j in range(k, D["n"]):
        if t[j] >= flat:
            X, why, tx = o[j], "flat", t[j]
            break
        if dead is not None and t[j] >= dead:
            X, why, tx = o[j], "time", t[j]
            break
        if j > k and o[j] <= SL:
            X, why, tx = o[j], "sl", t[j]
            break
        if j > k and o[j] >= TP:
            X, why, tx = o[j], "tp", t[j]
            break
        if l[j] <= SL:
            X, why, tx = SL, "sl", t[j] + FC.MIN
            break
        if h[j] >= TP:
            X, why, tx = TP, "tp", t[j] + FC.MIN
            break
    if X is None:
        X, tx = c[-1], t[-1] + FC.MIN
    ret = (X * (1 - slip(X)) * (1 - fee)) / (E * (1 + fee)) - 1
    return ret * 100, tx, why, t[k], E, X


# ═════════════════════ 계좌 규칙 ═════════════════════
def account_block(A, now, tk, open_rows, closed_today):
    """이 버전이 지금 tk 를 사면 안 되는 이유 (사도 되면 None)
    open_rows: 지금 들고 있는 [{tk}], closed_today: 오늘 끝난 [{tk, ret(%), t_out}] (now 이전 것만)"""
    now = pd.Timestamp(now)
    closed = sorted((r for r in closed_today if pd.Timestamp(r["t_out"]) <= now), key=lambda r: pd.Timestamp(r["t_out"]))
    pnl = sum(r["ret"] / 100 * A["trade_usd"] for r in closed)
    if A.get("day_stop_pct") and pnl <= -A["capital"] * A["day_stop_pct"] / 100:
        return f"오늘 실현 손실 ${pnl:,.0f} (-{A['day_stop_pct']:g}% 도달) - 오늘 매매 끝"
    s, rest = 0, None
    for r in closed:
        if r["ret"] < 0:
            s += 1
            if A.get("loss_streak") and s >= A["loss_streak"]:
                rest, s = pd.Timestamp(r["t_out"]) + pd.Timedelta(minutes=A["rest_min"]), 0
        else:
            s = 0
    if rest is not None and now < rest:
        return f"{A['loss_streak']}연속 손실 - 뉴욕 {rest.tz_convert(FC.ET_S):%H:%M}까지 쉼"
    if any(p["tk"] == tk for p in open_rows):
        return "이미 보유 중"
    if len(open_rows) >= A["max_positions"]:
        return f"동시 {A['max_positions']}종목 보유 중"
    n = sum(r["tk"] == tk for r in closed_today) + sum(p["tk"] == tk for p in open_rows)
    if n >= A["max_entries_per_ticker"]:
        return f"같은 종목 하루 {A['max_entries_per_ticker']}번 다 씀"
    return None
