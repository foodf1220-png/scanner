# -*- coding: utf-8 -*-
"""
czv1_pre_backtest.py - C자리: 전날 급등 (지금 실전) vs 오늘 프리장 급등 (12/13 사용자 '프리장에서 급등하고 내려오는 얘들도 감시')
  python czv1_pre_backtest.py        3분봉 20일 (2026-11-13~12-11) + 5분봉 41일 (10-15~12-11), 급등 +30% / +20%, 4버전
같은 C자리 규칙 ($1 이상 · 손절 지지 -3% · +10% 뒤 3분봉 첫 음봉). 프리장 급등 판단은 czv1_core.pre_surge_info · pre_post_bars ·
entry_check (실전 vw_live 와 같은 함수 - 거래량 평균은 정규장 봉으로만).
후보 고르기 (일봉): 오늘 시가 >= 전날 종가 +3% 또는 오늘 고가 >= +15% -> 그 종목만 프리장 포함 분봉 (scalp_data/czv1/czpre_*)
  (시가 +3% 아래로 다 빠진 종목은 빠질 수 있음)
12/13 결과 (실전 버전 기본 3시간, +30%): 프리장 급등 3분봉 19건 승률 58% 거래당 -0.92% · 5분봉 31건 45% -1.74% -> 실전 매수 꺼둠 (cz.pre.live false)
"""
import os
import sys
import numpy as np
import pandas as pd
import czv1_backtest as CB, czv1_core as CV, vw_core as VC, fl_core as FC
import pullback as pb
from scanner import load_universe

cfg = VC.load_config()
CACHE = CB.CACHE
RANGES = (("1m", "2026-11-13", "2026-12-11"), ("5m", "2026-10-15", "2026-12-11"))


def load_pre(days, interval, daily):
    fp = lambda T: os.path.join(CACHE, f"czpre_{interval}_{T}.pkl")
    for T in days:
        if os.path.exists(fp(T)):
            continue
        cands = {}
        for tk, df in daily.items():
            df = df.dropna(subset=["Close"])
            dates = [pd.Timestamp(x).date() for x in df.index]
            if T not in dates or dates.index(T) == 0:
                continue
            i = dates.index(T)
            pc, o, h = float(df["Close"].iat[i - 1]), float(df["Open"].iat[i]), float(df["High"].iat[i])
            if pc > 0 and (o >= pc * 1.03 or h >= pc * 1.15) and h >= 1.0:
                cands[tk] = dict(pc=pc, open=o)
        m1 = pb.download(sorted(cands), chunk=50, start=str(T), end=str(pd.Timestamp(T) + pd.Timedelta(days=1))[:10],
                         interval=interval, prepost=True, quiet=True) if cands else {}
        print(f"{T}: 일봉 선별 {len(cands)}종목 · {interval} 프리장 포함 분봉 {len(m1)}종목", flush=True)
        pd.to_pickle(dict(cands=cands, m1=m1), fp(T))
    return {T: pd.read_pickle(fp(T)) for T in days}


def prepare_pre(T, x, P, surge):
    """종목마다 (info, 고점 뒤 프리장 3분봉 + 오늘 정규장 3분봉 numpy, 정규장 첫 봉 위치, W_T) - 판단은 czv1_core (실전과 같은 함수)"""
    W_t = FC.day_windows(T, cfg)
    out = {}
    for tk, cd in x["cands"].items():
        raw = x["m1"].get(tk)
        pre, t1 = CV.premarket_1m(raw, W_t), FC.regular_1m(raw, W_t)
        if pre.empty or t1.empty:
            continue
        if abs(float(t1["Open"].iat[0]) / cd["open"] - 1) > 0.10:            # 분할 보정 어긋남
            continue
        info = CV.pre_surge_info(pre, cd["pc"], W_t, surge)
        if info is None:
            continue
        post = pd.concat([CV.pre_post_bars(pre, info, P), CV.to_bars(t1, P["bar_min"])])
        B = {k: post[c].to_numpy(float) for k, c in (("o", "Open"), ("h", "High"), ("l", "Low"), ("c", "Close"), ("v", "Volume"))}
        B["t"] = post.index
        k0 = int(np.searchsorted(post.index, W_t["open"]))
        out[tk] = (info, B, k0, W_t)
    return out


def line(name, rows, days):
    if not rows:
        return f"   {name:22s} 거래 없음"
    r = np.array([x["ret"] for x in rows]); s = CB.stats(rows, days)
    return (f"   {name:22s} {len(r):2d}건 승률 {s['win']:3.0f}% 평균 {s['avg']:+5.2f}% 손익비 {s['payoff']:4.2f} "
            f"합계 {s['total']:+6.1f}% MDD {s['mdd']:6.1f}%p 앞/뒤 {s['first']:+5.2f}/{s['second']:+5.2f}")


def main():
    uni = sorted(load_universe())
    all_days = sorted({d for _, a, b in RANGES for d in CB.trade_days(a, b, cfg)})
    need_daily = any(not os.path.exists(os.path.join(CACHE, f"czpre_{iv}_{T}.pkl")) for iv, a, b in RANGES for T in CB.trade_days(a, b, cfg))
    daily = {}
    if need_daily:
        print(f"일봉 받는 중 ({len(uni)}종목)", flush=True)
        daily = pb.download(uni, chunk=100, start=str(pd.Timestamp(all_days[0]) - pd.Timedelta(days=7))[:10],
                            end=str(pd.Timestamp(all_days[-1]) + pd.Timedelta(days=1))[:10], interval="1d", quiet=True)

    live = next(v for v in cfg["cz"]["variants"] if v["id"] == cfg["cz"]["live"]["variant"])
    for interval, a, b in RANGES:
        P0 = CV.cv_cfg(cfg)
        if interval == "5m":
            P0 = dict(P0, bar_min=5, vol_avg_bars=6)
        days = CB.trade_days(a, b, cfg)
        old = CB.load(days, cfg, dict(P0, surge_min_pct=20.0), interval)
        pre = load_pre(days, interval, daily)
        head = '3분봉 20일' if interval == '1m' else '5분봉 41일'
        for surge in (30.0, 20.0):
            P1 = dict(P0, surge_min_pct=surge)
            sub = {T: dict(x, cands={tk: c for tk, c in x["cands"].items() if c["close"] >= c["pc"] * (1 + surge / 100)}) for T, x in old.items()}
            prep_d = {T: CB.prepare(T, sub[T], cfg, P1) for T in days}
            prep_p = {T: prepare_pre(T, pre[T], P1, surge) for T in days}
            only_p = {T: {tk: v for tk, v in prep_p[T].items() if tk not in prep_d[T]} for T in days}
            nd, npp, no = (sum(len(p) for p in x.values()) for x in (prep_d, prep_p, only_p))
            print(f"\n=== {head} ({days[0]}~{days[-1]}) · 급등 +{surge:g}% · 감시 종목·날: 전날 급등 {nd} (하루 {nd/len(days):.1f}) / "
                  f"프리장 급등 {npp} (그중 전날 급등 아닌 것 {no}, 하루 {no/len(days):.1f})", flush=True)
            for v in cfg["cz"]["variants"]:
                P = dict(P1, pa=v["pa"], arm_within_min=v.get("arm_within_min", 0))
                rd = [CB.trade(tk, k, prep_d[T], P, "red1", cfg) for T in days for tk, k in CB.signals(prep_d[T], P)[0]]
                rp = [dict(CB.trade(tk, k, only_p[T], P, "red1", cfg), T=str(T)) for T in days for tk, k in CB.signals(only_p[T], P)[0]]
                print(f" [{v['name']}]{' ← 실전' if v is live else ''}")
                print(line("전날 급등 (지금)", rd, days))
                print(line("프리장 급등 (새로)", rp, days))
                print(line("합치면", rd + rp, days))
                if v is live and rp:
                    print("     프리장 거래: " + ", ".join(f"{x['T'][5:]} {x['tk']} {x['ret']:+.1f}%({x['why']})" for x in sorted(rp, key=lambda x: x["t_sig"])))


if __name__ == "__main__":
    main()
