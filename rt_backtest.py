# -*- coding: utf-8 -*-
"""
rt_backtest.py - ⚡ 실시간돌파매매 1분봉 백테스트 (하루 단위, 판단은 rt_core 와 같은 함수)
  python rt_backtest.py 2026-12-11            결과 출력
  python rt_backtest.py 2026-12-11 --send     + 🧪 모의매매 텔레그램으로 요약

[후보] 보통주 중 그날 고가가 전일 종가 +chg_min_pct 이상 · 고가 $min_price 이상 (일봉) -> 그날 정규장 1분봉
[돌파] 봉 i 시작 때 끝난 봉 (0..i-1) 로 rt_core.arm_level (당일 고가 + base_bars 봉 쉼) -> 봉 i 고가가 기준가를 넘으면 돌파
       신호가 = max(봉 i 시가, 기준가) (2초 현재가로 처음 본 가격 근사). 신호가 +max_chase_pct 넘으면 추격 안 함,
       전일 대비 +chg_min_pct 미만 · 그때까지 거래대금 $min_dollar_vol 미만이면 안 삼. 기준가마다 한 번
[체결 딜레이] 1분봉으로는 8초 뒤 가격을 모름 -> 신호가 +delay% 로 체결 가정 (0 / 0.5 / 1.0% 세 가지) + 가격대별 슬리피지
[청산] 봉 i+1 부터 (진입한 분의 봉은 진입 전 가격이 섞여 안 봄): 시가가 손절·익절 밖이면 시가, 같은 봉에 둘 다면 손절 먼저.
       봉 i+5 시가에 (= 진입 약 5분) 그때까지 끝난 봉 i+1..i+4 고가가 체결가 +early_need_pct 에 못 갔으면 시간 청산. 15:58 정리
[계좌] 모의와 같은 규칙 (vw_core.account_block: 동시 3 · 종목당 3번 · -2% 정지 · 3연패 30분 쉼), 거래당 $1,000, 수수료 편도 0.1%
"""
import json
import os
import sys
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

import fl_core as FC
import rt_core as RC
import vw_core as VC

CACHE = r"C:\Users\hyeonil\scalp_data\rt"
DELAYS = (0.0, 0.5, 1.0)
MAIN_DELAY = 0.5                     # 기본 가정: 실전 돌파 매수 체결이 기준가보다 평균 +0.4% (11/25~12/02 실전 기록)


def load_day(day, R):
    """(후보 {종목: 전일 종가}, 1분봉 {종목: df}) - scalp_data/rt 에 저장해 두고 다시 씀"""
    import pullback as pb
    from scanner import load_universe
    os.makedirs(CACHE, exist_ok=True)
    fp = os.path.join(CACHE, f"rt_{day}.pkl")
    if os.path.exists(fp):
        return pd.read_pickle(fp)
    d = pd.Timestamp(day)
    uni = sorted(load_universe())
    print(f"일봉 받는 중 ({len(uni)}종목)", flush=True)
    daily = pb.download(uni, chunk=100, start=str((d - pd.Timedelta(days=7)).date()), end=str((d + pd.Timedelta(days=1)).date()),
                        interval="1d", quiet=True)
    cands = {}
    for tk, df in daily.items():
        df = df.dropna(subset=["Close", "High"])
        dates = [pd.Timestamp(x).date() for x in df.index]
        if d.date() not in dates:
            continue
        i = dates.index(d.date())
        if i == 0:
            continue
        pc, hi = float(df["Close"].iat[i - 1]), float(df["High"].iat[i])
        if pc > 0 and hi / pc >= 1 + R["chg_min_pct"] / 100 and hi >= R["min_price"]:
            cands[tk] = pc
    print(f"그날 고가 +{R['chg_min_pct']:g}% 이상 {len(cands)}종목 1분봉 받는 중", flush=True)
    m1 = pb.download(sorted(cands), chunk=50, start=str(d.date()), end=str((d + pd.Timedelta(days=1)).date()),
                     interval="1m", prepost=False, quiet=True)
    out = (cands, m1)
    pd.to_pickle(out, fp)
    return out


def sim_ticker(tk, bars, pc, W, R, v, cfg, delay_pct):
    """한 종목 하루 -> (거래 목록, 추격 안 함 수, 돌파 수)"""
    fee = float(cfg["research"].get("fee_pct", 0.1)) / 100
    slip = lambda x: FC.slip_pct(x, cfg) / 100
    o, h, l, c = (bars[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    dol = np.nancumsum(bars["Close"].to_numpy(float) * bars["Volume"].to_numpy(float))
    t = bars.index
    n, fired, out, chased, brk = len(bars), set(), [], 0, 0
    for i in range(R["base_bars"] + 1, n):
        if t[i] < W["buy_start"] or t[i] > W["buy_end"]:
            continue
        lv = RC.arm_level(bars.iloc[:i], R)
        if not lv or lv["t_hod"] in fired or h[i] <= lv["level"]:
            continue
        fired.add(lv["t_hod"])
        level = lv["level"]
        sig = max(o[i], level)
        if dol[i - 1] < R["min_dollar_vol"] or (sig / pc - 1) * 100 < R["chg_min_pct"]:
            continue
        brk += 1
        if RC.breakout(sig, level, R) == "chase" or sig > level * (1 + R["max_chase_pct"] / 100):
            chased += 1
            continue
        fill = sig * (1 + delay_pct / 100)
        E = fill * (1 + slip(fill))
        TP, SL = VC.levels(E, v)
        need = E * (1 + R["early_need_pct"] / 100)
        k_early = i + int(R["early_min"])
        peak, X, why, tx = E, None, None, None
        for j in range(i + 1, n):
            if t[j] >= W["flat"]:
                X, why, tx = o[j], "flat", t[j]
                break
            if o[j] <= SL:
                X, why, tx = o[j], "sl", t[j]
                break
            if o[j] >= TP:
                X, why, tx = o[j], "tp", t[j]
                break
            if j >= k_early and peak < need:
                X, why, tx = o[j], "time", t[j]
                break
            if l[j] <= SL:
                X, why, tx = SL, "sl", t[j] + FC.MIN
                break
            if h[j] >= TP:
                X, why, tx = TP, "tp", t[j] + FC.MIN
                break
            if j < k_early:
                peak = max(peak, h[j])
        if X is None:
            X, why, tx = c[-1], "flat", t[-1] + FC.MIN
        ret = (X * (1 - slip(X)) * (1 - fee)) / (E * (1 + fee)) - 1
        out.append(dict(tk=tk, t_sig=t[i], level=level, sig=sig, E=E, X=X, why=why, ret=ret * 100, t_out=tx,
                        hold=(tx - t[i]).total_seconds() / 60))
    return out, chased, brk


def run(day, delay_pct, cfg=None):
    cfg = cfg or VC.load_config()
    R, v, A = RC.rt_cfg(cfg), cfg["rt"]["variants"][0], cfg["account"]
    W = FC.day_windows(pd.Timestamp(day).date(), cfg)
    cands, m1 = load_day(day, R)
    allt, chased, brk, watched = [], 0, 0, 0
    for tk, pc in cands.items():
        bars = FC.regular_1m(m1.get(tk), W)
        if bars is None or bars.empty:
            continue
        watched += 1
        tr, ch, b = sim_ticker(tk, bars, pc, W, R, v, cfg, delay_pct)
        allt += tr
        chased += ch
        brk += b
    allt.sort(key=lambda r: r["t_sig"])
    taken, skipped = [], 0
    for r in allt:                                                   # 모의와 같은 계좌 규칙 (시각 순서)
        open_rows = [x for x in taken if x["t_out"] > r["t_sig"]]
        closed = [dict(tk=x["tk"], ret=x["ret"], t_out=x["t_out"]) for x in taken if x["t_out"] <= r["t_sig"]]
        if VC.account_block(A, r["t_sig"], r["tk"], open_rows, closed):
            skipped += 1
            continue
        taken.append(r)
    return dict(day=day, delay=delay_pct, watched=watched, cands=len(cands), brk=brk, chased=chased, skipped=skipped, trades=taken,
                trade_usd=A["trade_usd"])


def tally(res):
    t = res["trades"]
    if not t:
        return "매매 없음"
    n = {k: sum(r["why"] == k for r in t) for k in ("tp", "sl", "time", "flat")}
    w = sum(r["ret"] > 0 for r in t)
    tot = sum(r["ret"] for r in t)
    return (f"{len(t)}건 · 익절 {n['tp']} · 손절 {n['sl']}" + (f" · 시간 청산 {n['time']}" if n["time"] else "")
            + (f" · 마감 정리 {n['flat']}" if n["flat"] else "")
            + f" · 승률 {w / len(t) * 100:.0f}% · 합계 {tot:+.1f}% (${tot / 100 * res['trade_usd']:+,.0f})")


def report(day, results, title):
    main = next(r for r in results if r["delay"] == MAIN_DELAY)
    WHY = {"tp": "익절", "sl": "손절", "time": "시간 청산", "flat": "마감 정리"}
    lines = [f"🧪 {title} · {pd.Timestamp(day):%m/%d} 백테스트 (1분봉)",
             f"그날 +10% 넘은 종목 {main['watched']}개 · 돌파 {main['brk']}건 · 너무 뛰어 추격 안 함 {main['chased']}건"
             + (f" · 계좌 규칙으로 안 삼 {main['skipped']}건" if main["skipped"] else ""),
             "",
             f"체결 딜레이 가정 신호가 +{MAIN_DELAY:g}%: {tally(main)}"]
    for r in results:
        if r["delay"] != MAIN_DELAY:
            lines.append(f"  딜레이 +{r['delay']:g}% 면: {tally(r)}")
    if main["trades"]:
        lines += ["", "거래 (뉴욕 시각 / 한국 시각)"]
        for r in main["trades"]:
            lines.append(f"{r['t_sig']:%H:%M} ({r['t_sig'].tz_convert(FC.KST_S):%H:%M}) {r['tk']} {FC.money(r['E'])} → "
                         f"{WHY[r['why']]} {r['ret']:+.1f}% · {r['hold']:.0f}분")
    lines += ["", "※ 1분봉 근사: 2초 현재가 · 8초 딜레이를 그대로 재현 못 해서 신호가 +0.5% 로 체결 가정,",
              "  진입한 분의 봉은 청산 판단에서 뺌 (실제 모의는 토스 현재가로 딜레이를 재서 기록)"]
    return "\n".join(lines)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    day = args[0] if args else str((pd.Timestamp.now(tz=FC.ET_S) - pd.Timedelta(days=1)).date())
    cfg = VC.load_config()
    results = [run(day, dl, cfg) for dl in DELAYS]
    text = report(day, results, cfg["rt"].get("title", "실시간돌파매매"))
    print(text)
    if "--send" in sys.argv:
        from bf_research import send_paper
        send_paper(text)


if __name__ == "__main__":
    main()
