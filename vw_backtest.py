# -*- coding: utf-8 -*-
"""
vw_backtest.py - VWAP 2.5σ 양봉 (VWAP 아래로 과하게 빠진 급등주의 첫 반등 양봉) 백테스트. 판단·청산은 vw_core (모의 봇과 같은 코드)

데이터: 야후 1분봉 (최근 30일만 받을 수 있음) - C:\\Users\\hyeonil\\scalp_data\\vwap (없으면 받음, --refresh 로 다시)
  후보 = 일봉 시가 / 전일 종가 >= 1.10 (갭 상승 +10%) 이고 하루 거래대금 $100만 이상인 보통주-날
체결: 신호 봉 다음 봉 시가 + 슬리피지 / 익절·손절은 봉 고가·저가로 (같은 봉에 둘 다면 손절 먼저, 시가가 밖이면 시가)
비용: 토스 수수료 편도 0.1% + 가격대별 슬리피지 (진입 위로, 청산 아래로)
계좌: 1만 달러, 거래당 1천 달러 (10%), 동시 3종목, 같은 종목 하루 3번·보유 중 추가 매수 없음,
      하루 실현 손실 -2% 면 그날 신규 매수 끝, 3연속 손실이면 30분 쉼
[실행] python vw_backtest.py            설정 버전 + 익절/손절·σ·시간 청산 비교표
       python vw_backtest.py --refresh  데이터 다시 받기
"""
import collections
import os
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

import fl_core as FC
import vw_core as VC

DATA = r"C:\Users\hyeonil\scalp_data\vwap"
START = date(2026, 11, 9)


def _windows(d0, d1, days=7):
    out, a = [], d0
    while a <= d1:
        b = min(a + timedelta(days=days), d1 + timedelta(days=1))
        out.append((a, b))
        a = b
    return out


def load_data(refresh=False):
    """(일봉 dict, 후보 {날짜: [종목]}, 1분봉 dict)"""
    from pullback import download
    from scanner import load_universe
    os.makedirs(DATA, exist_ok=True)
    p = os.path.join(DATA, "daily.pkl")
    if os.path.exists(p) and not refresh:
        daily = pd.read_pickle(p)
    else:
        print("[데이터] 전 종목 일봉 받는 중 (약 3분)")
        daily = download(sorted(load_universe()), chunk=100, period="3mo", interval="1d", quiet=False)
        pd.to_pickle(daily, p)
    cands = collections.defaultdict(list)
    last = START
    for tk, df in daily.items():
        df = df.dropna(subset=["Close", "Open"])
        pc = df["Close"].shift(1).to_numpy()
        for i in range(1, len(df)):
            d = pd.Timestamp(df.index[i]).date()
            if d < START or not FC.market_hours(d):
                continue
            o, c, v = float(df["Open"].iat[i]), float(df["Close"].iat[i]), float(df["Volume"].iat[i])
            if pc[i] > 0 and o / pc[i] >= 1.10 and o >= 0.5 and v * c >= 1e6:
                cands[str(d)].append(tk)
                last = max(last, d)
    p = os.path.join(DATA, "m1.pkl")
    if os.path.exists(p) and not refresh:
        m1 = pd.read_pickle(p)
    else:
        m1 = {}
        for a, b in _windows(START, last):
            tks = sorted({tk for d, xs in cands.items() if a <= date.fromisoformat(d) < b for tk in xs})
            if not tks:
                continue
            print(f"[데이터] 1분봉 {a} ~ {b - timedelta(days=1)} : {len(tks)}종목")
            got = download(tks, chunk=50, start=str(a), end=str(b), interval="1m", prepost=False, quiet=False)
            for tk, df in got.items():
                m1[tk] = pd.concat([m1[tk], df]) if tk in m1 else df
        m1 = {tk: df[~df.index.duplicated(keep="last")].sort_index() for tk, df in m1.items()}
        pd.to_pickle(m1, p)
    return daily, dict(cands), m1


def build(daily, cands, m1, cfg):
    """후보 종목-날 -> 1분봉 배열 (분할 의심 제외)"""
    out, drop = [], collections.Counter()
    for d in sorted(cands):
        W = FC.day_windows(date.fromisoformat(d), cfg)
        if W is None:
            continue
        for tk in cands[d]:
            bars = FC.regular_1m(m1.get(tk), W)
            if len(bars) < 30:
                drop["1분봉 30개 미만"] += 1
                continue
            dd = daily[tk].dropna(subset=["Close", "Open"])
            idx = [str(pd.Timestamp(x).date()) for x in dd.index]
            i = idx.index(d)
            pc, op, cl = float(dd["Close"].iat[i - 1]), float(dd["Open"].iat[i]), float(dd["Close"].iat[i])
            if abs(bars["Close"].iat[-1] / cl - 1) > 0.10 or abs(bars["Open"].iat[0] / op - 1) > 0.10:
                drop["일봉·분봉 10% 넘게 다름 (분할 의심)"] += 1
                continue
            out.append(dict(day=d, tk=tk, D=VC.day_arrays(bars), W=W, gap=(op / pc - 1) * 100))
    return out, drop


def signals(X, cfg, k):
    """σ 배수 k 의 모든 신호 (다음 봉이 있고 전량 청산 전인 것만)"""
    P, out = cfg["pattern"], []
    for x in X:
        if x["gap"] < P["gap_min_pct"]:
            continue
        D, W = x["D"], x["W"]
        for s in VC.scan_day(D, P, k):
            i = s["i"]
            if s["t"] > W["buy_end"] or i + 1 >= D["n"] or D["t"][i + 1] >= W["flat"]:
                continue
            out.append(dict(s, tk=x["tk"], day=x["day"], D=D, W=W, k_in=i + 1, te=D["t"][i + 1], gap=x["gap"]))
    return out


def pick(S, v, P):
    """버전의 σ 배수·조건 (σ 하한·시각) 에 맞는 신호 (모의 봇 VWPaper.reject 와 같은 vw_core.filter_reason)"""
    return [s for s in S[VC.sigma_of(v, P)]
            if not VC.filter_reason(v, P, dict(sigma_pct=s["sigma_pct"], bar=VC.bar_et(s["t"])))]


def run(sigs, v, cfg, fee=None):
    """버전 하나 계좌 규칙대로 (날마다 진입 시각 순)"""
    A, rows = cfg["account"], []
    byday = collections.defaultdict(list)
    for s in sigs:
        byday[s["day"]].append(s)
    for d in sorted(byday):
        open_, closed = [], []
        for s in sorted(byday[d], key=lambda s: (s["te"], s.get("rank", 0), s["tk"])):   # rank: 같은 시각이면 작은 것 먼저 (가는 차트 = -거래대금)
            for p in sorted([p for p in open_ if p["t_out"] <= s["te"]], key=lambda p: p["t_out"]):
                open_.remove(p)
                closed.append(p)
            if VC.account_block(A, s["te"], s["tk"], open_, closed):
                continue
            ret, tx, why, t_in, E, X = VC.sim_exit(s["D"], s["k_in"], v, cfg, s["W"]["flat"], fee)
            p = dict(day=d, tk=s["tk"], t_in=t_in, t_out=tx, ret=ret, why=why, E=E, X=X, gap=s["gap"],
                     sig=s["t"], dist=s["dist_sigma"], sigma_pct=s["sigma_pct"], dollar_m=s["dollar_m"])
            open_.append(p)
            rows.append(p)
    return rows


def stats(rows, days, A, split):
    if not rows:
        return None
    r = np.array([x["ret"] for x in rows])
    usd = r / 100 * A["trade_usd"]
    per = collections.defaultdict(float)
    for x, u in zip(rows, usd):
        per[x["day"]] += u
    dv = np.array([per.get(d, 0.0) for d in days])
    cum = np.cumsum(usd)
    top5 = np.sort(usd)[::-1][:5].sum()
    return dict(n=len(r), wr=(r > 0).mean() * 100, avg=r.mean(), usd=usd.sum(), pct=usd.sum() / A["capital"] * 100,
                pos=int((dv > 0).sum()), neg=int((dv < 0).sum()), worst=dv.min(), best=dv.max(),
                mdd=(cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:]).min(),
                no5=usd.sum() - top5,
                a=sum(u for x, u in zip(rows, usd) if x["day"] < split), b=sum(u for x, u in zip(rows, usd) if x["day"] >= split),
                na=sum(x["day"] < split for x in rows), nb=sum(x["day"] >= split for x in rows),
                tp=sum(x["why"] == "tp" for x in rows), sl=sum(x["why"] == "sl" for x in rows),
                tm=sum(x["why"] in ("time", "flat") for x in rows))


def line(name, st):
    if not st:
        return f"  {name:24s} 0건"
    return (f"  {name:24s} {st['n']:3d}건 승률 {st['wr']:3.0f}% 거래당 {st['avg']:+5.2f}% 합계 ${st['usd']:+7,.0f} ({st['pct']:+5.1f}%) "
            f"| 플러스 날 {st['pos']}/{st['pos'] + st['neg']} 최악 ${st['worst']:+,.0f} MDD ${st['mdd']:+,.0f} "
            f"| 상위5 빼면 ${st['no5']:+,.0f} | 앞 ${st['a']:+,.0f} ({st['na']}) 뒤 ${st['b']:+,.0f} ({st['nb']}) "
            f"| 익절 {st['tp']} 손절 {st['sl']} 시간 {st['tm']}")


SPLIT = "2026-11-27"


def main():
    cfg = VC.load_config()
    A, P = cfg["account"], cfg["pattern"]
    daily, cands, m1 = load_data(refresh="--refresh" in sys.argv)
    X, drop = build(daily, cands, m1, cfg)
    days = sorted({x["day"] for x in X})
    print(f"[데이터] {days[0]} ~ {days[-1]} ({len(days)}거래일) · 갭 +10% 후보 {sum(len(v) for v in cands.values())}건 -> "
          f"분석 {len(X)}건 · 제외 {dict(drop)}")
    print(f"[비용] 토스 수수료 편도 {cfg['fee_pct']:g}% + 슬리피지 {cfg['slippage_tiers']} · 계좌 ${A['capital']:,.0f} 거래당 "
          f"${A['trade_usd']:,.0f} · 동시 {A['max_positions']} · 종목당 {A['max_entries_per_ticker']}번 · 하루 -{A['day_stop_pct']:g}% · "
          f"{A['loss_streak']}연패 {A['rest_min']}분 쉼 · 앞/뒤 나눔 {SPLIT}")
    S = {k: signals(X, cfg, k) for k in (1.5, 2.0, 2.5, 3.0)}
    print("[신호 수] " + " · ".join(f"{k}σ {len(v)}건" for k, v in S.items()))

    print("\n[설정 버전 그대로 (vw_config.json)]")
    no23 = [d for d in days if d != "2026-11-23"]
    for v in cfg["research"]["variants"]:
        rows = run(pick(S, v, P), v, cfg)
        print(line(f"{v['id']} {v['name']}", stats(rows, days, A, SPLIT)))
        print(line("  └ 11/23 빼면", stats([r for r in rows if r["day"] != "2026-11-23"], no23, A, SPLIT)))

    base = dict(tp_pct=6, sl_pct=6, hold_min=60)
    print("\n[σ 배수별] 익절 +6 / 손절 -6 / 60분 · 원안 +4 / -7 / 60분")
    for k in S:
        for name, v in ((f"{k}σ +6/-6", base), (f"{k}σ +4/-7", dict(tp_pct=4, sl_pct=7, hold_min=60))):
            print(line(name, stats(run(S[k], v, cfg), days, A, SPLIT)))

    print("\n[시간 청산별] 2.5σ")
    for hold in (15, 30, 60, 120, 0):
        for tp, sl in ((6, 6), (4, 7)):
            print(line(f"+{tp}/-{sl} {hold or '없음'}분", stats(run(S[2.5], dict(tp_pct=tp, sl_pct=sl, hold_min=hold), cfg), days, A, SPLIT)))

    TPS, SLS = (2, 3, 4, 5, 6, 8, 10), (3, 4, 5, 6, 7, 8, 10)
    print("\n[익절/손절 표] 2.5σ · 60분 · 칸 = 계좌 합계 $ / 승률 / 앞·뒤 둘 다 플러스면 ✓")
    print("  손절\\익절" + "".join(f"{'+' + str(tp):>20s}" for tp in TPS))
    for sl in SLS:
        cells = []
        for tp in TPS:
            st = stats(run(S[2.5], dict(tp_pct=tp, sl_pct=sl, hold_min=60), cfg), days, A, SPLIT)
            cells.append(f"{st['usd']:+6,.0f} {st['wr']:3.0f}% {'✓' if st['a'] > 0 and st['b'] > 0 else ' '}" if st else "-")
        print(f"  -{sl:<3d}    " + "".join(f"{c:>20s}" for c in cells))

    print("\n[비용 비교] 2.5σ 60분 · 원문 백테스트처럼 왕복 0.35% (수수료 편도 0.175%, 슬리피지 0)")
    c35 = dict(cfg, slippage_tiers=[[None, 0.0]])
    for tp, sl in ((6, 6), (4, 7)):
        print(line(f"+{tp}/-{sl} 왕복 0.35%", stats(run(S[2.5], dict(tp_pct=tp, sl_pct=sl, hold_min=60), c35, fee=0.00175),
                                                    days, A, SPLIT)))

    print("\n[가격대별] 2.5σ +6/-6 60분")
    rows = run(S[2.5], base, cfg)
    for lo, hi in ((1, 2), (2, 5), (5, 10), (10, 1e9)):
        print(line(f"${lo}~{hi if hi < 1e9 else ''}", stats([r for r in rows if lo <= r["E"] < hi], days, A, SPLIT)))
    if "--trades" in sys.argv:
        print("\n[거래 목록] 2.5σ +6/-6 60분")
        for r in rows:
            print(f"  {r['day']} {r['sig']:%H:%M} {r['tk']:6s} 갭 +{r['gap']:.0f}% 진입 {FC.money(r['E'])} -> {FC.money(r['X'])} "
                  f"{r['ret']:+6.2f}% {r['why']:4s} {(r['t_out'] - r['t_in']).total_seconds() / 60:4.0f}분 "
                  f"(VWAP-{r['dist']:.1f}σ, σ {r['sigma_pct']:.1f}%, ${r['dollar_m']:.1f}M)")


if __name__ == "__main__" and "--data-only" in sys.argv:
    dl, cd, m = load_data(refresh="--refresh" in sys.argv)
    print(f"후보 {sum(len(x) for x in cd.values())}건 / {len(cd)}일 · 1분봉 {len(m)}종목")
    for d in sorted(cd):
        print(d, len(cd[d]))
elif __name__ == "__main__":
    sys.exit(main())
