# -*- coding: utf-8 -*-
"""
czv1_base_backtest.py - C자리 '매집' 진입 비교 (12/16 사용자: 전날 급등 + 오늘 프리장 급등하고 내려온 종목, 지지하고 한번 더 치기 전에
매집 구간에서 사고 기다림). 거래량 튀는 봉을 안 기다리고: 반값 아래 · 지지 저점 L 이 hold 분 넘게 안 깨짐 · 종가가 L 위 near% 안 · (양봉)
-> 다음 봉 시가. 손절 L -3% (최대 -10%) · +10% 뒤 3분봉 첫 음봉 · 3시간 / 시간 제한 없음. 지금 규칙 (거래량 1.2배 양봉) 과 나란히.
  python czv1_base_backtest.py      3분봉 11/13~12/15 + 5분봉 10/15~12/15, 전날 급등 / 프리장 급등 (전날 아닌 것)
판단 함수는 이 파일의 base_check (= czv1_core.base_check 와 같은 순서). 12/16 결과: 64개 조합 중 네 칸 (3분/5분 x 전날/프리장) 모두
플러스인 것 없음, 전날 급등은 지금 규칙 (3분봉 +1.78% · 5분봉 +1.42%/거래) 이 매집보다 좋음 -> 매집은 모의만
"""
import os, itertools
import numpy as np
import pandas as pd
import czv1_backtest as CB, czv1_core as CV, vw_core as VC
import czv1_pre_backtest as PB
import pullback as pb
from scanner import load_universe

cfg = VC.load_config()
RANGES = (("1m", "2026-11-13", "2026-12-15", "3분봉"), ("5m", "2026-10-15", "2026-12-15", "5분봉"))


def base_check(z, k, B, t_end, W_t, cum, P, near, hold, green):
    """실전·모의와 같은 판단 (czv1_core.entry_check 의 매집 진입)"""
    return CV.entry_check(z, k, B, t_end, W_t, cum, dict(P, entry="base", base_hold_min=hold, base_near_pct=near, base_green=green))


def signals(prep, P, near, hold, green):
    sig = []
    bm = pd.Timedelta(minutes=P["bar_min"])
    for tk, (info, B, k0, W_t) in prep.items():
        z = CV.Zone(info, P)
        B["L_prev"] = [None] * len(B["t"])
        cum = 0.0
        for k in range(len(B["t"])):
            B["L_prev"][k] = z.push(B["t"][k], B["o"][k], B["h"][k], B["l"][k], B["c"][k])
            if k < k0:
                continue
            cum += B["c"][k] * B["v"][k]
            t_end = B["t"][k] + bm
            if B["t"][k] < W_t["buy_start"] or t_end > W_t["buy_end"] or k + 1 >= len(B["t"]):
                continue
            if base_check(z, k, B, t_end, W_t, cum, P, near, hold, green) is None:
                sig.append((tk, k))
                break
    return sig


def stat(rows, days):
    if not rows:
        return dict(n=0, win=np.nan, avg=np.nan, total=0, mdd=0, first=np.nan, second=np.nan)
    return CB.stats(rows, days)


def fmt(s):
    if not s["n"]:
        return "  0건"
    return f"{s['n']:3d}건 {s['win']:3.0f}% {s['avg']:+5.2f}% 합 {s['total']:+6.1f} MDD {s['mdd']:6.1f} 앞/뒤 {s['first']:+5.2f}/{s['second']:+5.2f}"


def main():
    uni = sorted(load_universe())
    days_all = sorted({d for _, a, b, _ in RANGES for d in CB.trade_days(a, b, cfg)})
    need = [T for iv, a, b, _ in RANGES for T in CB.trade_days(a, b, cfg) if not os.path.exists(os.path.join(CB.CACHE, f"czpre_{iv}_{T}.pkl"))]
    daily = {}
    if need:
        print(f"프리장 후보용 일봉 ({min(need)}~{max(need)})", flush=True)
        daily = pb.download(uni, chunk=100, start=str(pd.Timestamp(min(need)) - pd.Timedelta(days=7))[:10],
                            end=str(pd.Timestamp(max(need)) + pd.Timedelta(days=1))[:10], interval="1d", quiet=True)
    out = {}
    for interval, a, b, head in RANGES:
        P0 = CV.cv_cfg(cfg)
        if interval == "5m":
            P0 = dict(P0, bar_min=5, vol_avg_bars=6)
        days = CB.trade_days(a, b, cfg)
        old = CB.load(days, cfg, P0, interval)
        pre = PB.load_pre(days, interval, daily)
        prep_d = {T: CB.prepare(T, old[T], cfg, P0) for T in days}
        prep_p = {T: PB.prepare_pre(T, pre[T], P0, P0["surge_min_pct"]) for T in days}
        only_p = {T: {tk: v for tk, v in prep_p[T].items() if tk not in prep_d[T]} for T in days}
        # 지금 실전 규칙 (비교)
        live = next(v for v in cfg["cz"]["variants"] if v["id"] == cfg["cz"]["live"]["variant"])
        PL = dict(P0, pa=live["pa"], arm_within_min=live.get("arm_within_min", 0))
        cur_d = [CB.trade(tk, k, prep_d[T], PL, "red1", cfg) for T in days for tk, k in CB.signals(prep_d[T], PL)[0]]
        cur_p = [CB.trade(tk, k, only_p[T], PL, "red1", cfg) for T in days for tk, k in CB.signals(only_p[T], PL)[0]]
        print(f"\n===== {head} {days[0]}~{days[-1]} ({len(days)}일) · 감시 전날 {sum(map(len, prep_d.values()))} · 프리장(전날 아닌 것) {sum(map(len, only_p.values()))}")
        print(f"  지금 실전 규칙   전날 {fmt(stat(cur_d, days))} | 프리장 {fmt(stat(cur_p, days))} | 합 {fmt(stat(cur_d + cur_p, days))}")
        res = []
        for near, hold, green, tmin in itertools.product((3, 5, 8, None), (15, 30, 60, 90), (True, False), (180, 0)):
            P = dict(P0, arm_within_min=tmin)
            rd = [dict(CB.trade(tk, k, prep_d[T], P, "red1", cfg), T=T, src="d") for T in days for tk, k in signals(prep_d[T], P, near, hold, green)]
            rp = [dict(CB.trade(tk, k, only_p[T], P, "red1", cfg), T=T, src="p") for T in days for tk, k in signals(only_p[T], P, near, hold, green)]
            sd, sp, sa = stat(rd, days), stat(rp, days), stat(rd + rp, days)
            res.append(dict(near=near, hold=hold, green=green, tmin=tmin, d=sd, p=sp, a=sa, rows=rd + rp))
            print(f"  near {str(near):4s} hold {hold:3d} {'양봉' if green else '아무봉'} {'3h' if tmin else '무제한'} | 전날 {fmt(sd)} | 프리장 {fmt(sp)} | 합 {fmt(sa)}", flush=True)
        out[head] = dict(res=res, cur_d=cur_d, cur_p=cur_p, days=days)
    pd.to_pickle(out, os.path.join(CB.CACHE, "cz_base_grid.pkl"))


if __name__ == "__main__":
    main()
