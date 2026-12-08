# -*- coding: utf-8 -*-
"""
go_backtest.py - "가는 차트" 10시 점수 백테스트 (go_core 판단 · vw_core 청산 · vw_backtest 계좌 규칙 = 모의 봇과 같은 코드)

데이터: 야후 1분봉 프리마켓 포함 (최근 30일만) - C:\\Users\\hyeonil\\scalp_data\\vwap\\m1_pre.pkl (없으면 받음, --refresh 로 다시)
  후보 = vw_backtest 와 같은 갭 +10% 종목-날 (일봉 시가 / 전일 종가 >= 1.10, 하루 거래대금 $100만 이상)
체결: 10:00 봉 시가 + 슬리피지 / 익절·손절은 봉 고가·저가 (같은 봉에 둘 다면 손절 먼저) / 뉴욕 15:58 정리
계좌: 1만 달러, 거래당 1천 달러, 동시 3종목 (10시에 여러 개면 거래대금 큰 순서), 하루 -2% · 3연패 쉼 (vw 와 같음)
[실행] python go_backtest.py            점수별 결과 + 설정 그대로 (+6/-6)
       python go_backtest.py --trades   거래 목록
"""
import collections
import os
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

import fl_core as FC
import go_core as GC
import vw_backtest as VB
import vw_core as VC

PRE = os.path.join(VB.DATA, "m1_pre.pkl")


def load_pre(cands, refresh=False):
    if os.path.exists(PRE) and not refresh:
        return pd.read_pickle(PRE)
    from pullback import download
    last = max(date.fromisoformat(d) for d in cands)
    m1 = {}
    for a, b in VB._windows(VB.START, last):
        tks = sorted({tk for d, xs in cands.items() if a <= date.fromisoformat(d) < b for tk in xs})
        if not tks:
            continue
        print(f"[데이터] 프리마켓 포함 1분봉 {a} ~ {b - timedelta(days=1)} : {len(tks)}종목")
        got = download(tks, chunk=50, start=str(a), end=str(b), interval="1m", prepost=True, quiet=False)
        for tk, df in got.items():
            m1[tk] = pd.concat([m1[tk], df]) if tk in m1 else df
    m1 = {tk: df[~df.index.duplicated(keep="last")].sort_index() for tk, df in m1.items()}
    pd.to_pickle(m1, PRE)
    return m1


def entry(day, tk, bars, pmh, gap, W, G):
    """종목-날 하나 -> 10시 점수 + 10:00 봉 진입 정보 (vw_backtest.run 이 받는 모양). 10:00 봉이 없으면 None"""
    D = VC.day_arrays(bars)
    chk = VC._hm(G["check_et"])
    k = next((j for j in range(D["n"]) if D["hm"][j] >= chk), None)
    if k is None or k == 0 or D["t"][k] >= W["flat"]:
        return None
    s = GC.score(bars, pmh, G, W)
    went = None
    if s:
        went = bool(D["c"][-1] >= D["o"][0] * 1.10 and D["c"][-1] >= D["h"].max() * 0.9)   # 시가 +10% 이상 · 고가 근처 (10% 안) 마감
    return dict(day=day, tk=tk, D=D, W=W, k_in=k, te=D["t"][k], t=D["t"][k - 1], gap=gap, sc=s, went=went,
                to_close=(float(D["c"][-1]) / float(D["o"][k]) - 1) * 100, pm=pmh is not None,
                dist_sigma=0.0, sigma_pct=0.0, dollar_m=s["dollar_m"] if s else 0.0, rank=-(s["dollar_m"] if s else 0.0))


def signals(X, G):
    """설정 점수 이상 + 갭·가격·거래대금 (모의 봇 GoPaper 와 같은 go_core.passes)"""
    return [x for x in X if GC.passes(x["sc"], x["gap"], G) is None]


def build(daily, cands, m1, cfg, G):
    """후보 종목-날 -> 10시 점수 + 10:00 봉 진입 정보 (분할 의심 제외)"""
    out, drop = [], collections.Counter()
    for d in sorted(cands):
        W = FC.day_windows(date.fromisoformat(d), cfg)
        if W is None:
            continue
        for tk in cands[d]:
            raw = m1.get(tk)
            if raw is None:
                drop["1분봉 없음"] += 1
                continue
            t = (raw.index if raw.index.tz is not None else raw.index.tz_localize("UTC")).tz_convert(FC.ET_S)
            bars, pmh = GC.split_pre(raw[t.date == W["open"].date()], W)
            if len(bars) < 60:
                drop["1분봉 60개 미만"] += 1
                continue
            dd = daily[tk].dropna(subset=["Close", "Open"])
            idx = [str(pd.Timestamp(x).date()) for x in dd.index]
            i = idx.index(d)
            pc, op, cl = float(dd["Close"].iat[i - 1]), float(dd["Open"].iat[i]), float(dd["Close"].iat[i])
            if abs(bars["Close"].iat[-1] / cl - 1) > 0.10 or abs(bars["Open"].iat[0] / op - 1) > 0.10:
                drop["일봉·분봉 10% 넘게 다름 (분할 의심)"] += 1
                continue
            x = entry(d, tk, bars, pmh, (op / pc - 1) * 100, W, G)
            if x is None:
                drop["10시 봉 없음"] += 1
                continue
            out.append(x)
    return out, drop


def main():
    cfg = VC.load_config()
    G = GC.go_cfg(cfg)
    A = cfg["account"]
    daily, cands, m1 = VB.load_data()
    pre = load_pre(cands, refresh="--refresh" in sys.argv)
    X, drop = build(daily, cands, pre, cfg, G)
    days = sorted({x["day"] for x in X})
    print(f"[데이터] {days[0]} ~ {days[-1]} ({len(days)}거래일) · 갭 +10% 종목-날 {len(X)}건 (프리마켓 있음 {sum(x['pm'] for x in X)}) · "
          f"제외 {dict(drop)}")
    print(f"[기준] 10시 체크: 고점 {G['hi_after_min']}분 이후 · VWAP 위 {G['above_vwap_pct']:g}% 이상 · 범위 상단 {G['range_pos_min']:g} 이상 · "
          f"10분 저점 상승 · 프리마켓 고가 돌파 | 갭 +{G['gap_min_pct']:g}% · ${G['min_price']:g} · 거래대금 ${G['min_dollar_vol'] / 1e6:g}M")
    base = [x for x in X if x["sc"] and GC.passes(dict(x["sc"], score=9), x["gap"], G) is None]
    print(f"\n[점수별] (갭·가격·거래대금 맞는 {len(base)}건) 끝까지 간 비율 = 마감이 시가 +10% 이상이고 고가의 90% 이상 · "
          f"10시 매수 → 마감 중간값")
    for sc in range(6):
        g = [x for x in base if x["sc"]["score"] == sc]
        if g:
            print(f"  {sc}점 {len(g):4d}건 · 끝까지 감 {np.mean([x['went'] for x in g]) * 100:4.1f}% · 10시→마감 중간값 "
                  f"{np.median([x['to_close'] for x in g]):+5.1f}% 평균 {np.mean([x['to_close'] for x in g]):+5.1f}%")
    print("\n[항목별] 맞은 비율 · 맞은 종목 중 끝까지 간 비율 (못 맞춘 종목)")
    for j, name in enumerate(GC.CHECK_KO):
        y = [x for x in base if x["sc"]["checks"][j]]
        n = [x for x in base if not x["sc"]["checks"][j]]
        print(f"  {name:12s} {len(y) / len(base) * 100:4.0f}% · 끝까지 감 {np.mean([x['went'] for x in y]) * 100 if y else 0:4.1f}% "
              f"({np.mean([x['went'] for x in n]) * 100 if n else 0:4.1f}%)")
    print("\n[계좌 규칙 적용 · 익절 +6 / 손절 -6 · 시간 청산 없음 · 15:58 정리]")
    for lo in (5, 4, 3, 0):
        v = dict(tp_pct=6, sl_pct=6, hold_min=0)
        sigs = [x for x in base if x["sc"]["score"] >= lo]
        rows = VB.run(sigs, v, cfg)
        print(VB.line(f"{lo}점 이상" if lo else "10시 무조건 매수", VB.stats(rows, days, A, VB.SPLIT)))
    v = (cfg.get("go") or {}).get("variants", [dict(tp_pct=6, sl_pct=6, hold_min=0)])[0]
    rows = VB.run(signals(X, G), v, cfg)
    print("\n[익절/손절 비교] 5점 만점")
    for tp, sl in ((6, 6), (4, 4), (8, 4), (10, 5), (15, 6), (20, 8)):
        r2 = VB.run([x for x in base if x["sc"]["score"] >= G["score_min"]], dict(tp_pct=tp, sl_pct=sl, hold_min=0), cfg)
        print(VB.line(f"+{tp}/-{sl}", VB.stats(r2, days, A, VB.SPLIT)))
    if "--trades" in sys.argv:
        print(f"\n[거래 목록] 설정 그대로 ({G['score_min']}점 이상 · +{v['tp_pct']:g}/-{v['sl_pct']:g})")
        for r in rows:
            print(f"  {r['day']} {r['tk']:6s} 갭 +{r['gap']:.0f}% 진입 {FC.money(r['E'])} -> {FC.money(r['X'])} {r['ret']:+6.2f}% "
                  f"{r['why']:4s} {(r['t_out'] - r['t_in']).total_seconds() / 60:4.0f}분 (${r['dollar_m']:.1f}M)")


if __name__ == "__main__":
    sys.exit(main())
