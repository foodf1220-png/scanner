# -*- coding: utf-8 -*-
"""
rt_backtest.py - ⚡ 실시간돌파매매 1분봉 백테스트 (하루 단위, 판단은 rt_core 와 같은 함수)
  python rt_backtest.py 2026-12-11            결과 출력
  python rt_backtest.py 2026-12-11 --send     + 🧪 모의매매 텔레그램으로 요약
  python rt_backtest.py 2026-11-13 2026-12-11 [--send]   기간 (야후 1분봉은 최근 30일만)

[후보] 보통주 중 그날 고가가 전일 종가 +chg_min_pct 이상 · 고가 $min_price 이상 (일봉) -> 그날 정규장 1분봉
[돌파] 봉 i 시작 때 끝난 봉 (0..i-1) 로 rt_core.arm_level (당일 고가 + base_bars 봉 쉼) -> 봉 i 고가가 기준가를 넘으면 돌파
       신호가 = max(봉 i 시가, 기준가) (2초 현재가로 처음 본 가격 근사). 신호가 +max_chase_pct 넘으면 추격 안 함,
       전일 대비 +chg_min_pct 미만 · 그때까지 거래대금 $min_dollar_vol 미만이면 안 삼. 기준가마다 한 번
[체결 딜레이] 1분봉으로는 8초 뒤 가격을 모름 -> 신호가 +delay% 로 체결 가정 (0 / 0.5 / 1.0% 세 가지) + 가격대별 슬리피지
[청산] 봉 i+1 부터 (진입한 분의 봉은 진입 전 가격이 섞여 안 봄): 시가가 손절·익절 밖이면 시가, 같은 봉에 둘 다면 손절 먼저.
       봉 i+early_min 시가에 그때까지 끝난 봉 고가가 체결가 +early_need_pct 에 못 갔으면 초반 청산 (early_min 0 = 없음),
       봉 i+hold_min 시가에 시간 청산 (hold_min 0 = 없음). 15:58 정리. 일봉·1분봉 종가 ±10% 넘게 다르면 (분할 어긋남) 그 종목·날 뺌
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


def _fp(day):
    return os.path.join(CACHE, f"rt_{day}.pkl")


def _read(day):
    """캐시 -> dict(cands {종목: 전일 종가}, dclose {종목: 그날 일봉 종가}, m1 {종목: 1분봉}). 예전 모양 (cands, m1) 도 읽음"""
    x = pd.read_pickle(_fp(day))
    return x if isinstance(x, dict) else dict(cands=x[0], dclose={}, m1=x[1])


def load_days(days, R):
    """여러 날 한 번에 (일봉은 전체 기간 한 번, 1분봉은 날마다 - 야후 1분봉은 최근 30일만). scalp_data/rt 에 날마다 저장"""
    os.makedirs(CACHE, exist_ok=True)
    need = [d for d in days if not os.path.exists(_fp(d)) or not _read(d)["dclose"]]
    if need:
        import pullback as pb
        from scanner import load_universe
        uni = sorted(load_universe())
        d0, d1 = pd.Timestamp(min(need)), pd.Timestamp(max(need))
        print(f"일봉 받는 중 ({len(uni)}종목, {d0:%m/%d}~{d1:%m/%d})", flush=True)
        daily = pb.download(uni, chunk=100, start=str((d0 - pd.Timedelta(days=7)).date()), end=str((d1 + pd.Timedelta(days=1)).date()),
                            interval="1d", quiet=True)
        for day in need:
            d = pd.Timestamp(day).date()
            cands, dclose = {}, {}
            for tk, df in daily.items():
                df = df.dropna(subset=["Close", "High"])
                dates = [pd.Timestamp(x).date() for x in df.index]
                if d not in dates or dates.index(d) == 0:
                    continue
                i = dates.index(d)
                pc, hi = float(df["Close"].iat[i - 1]), float(df["High"].iat[i])
                if pc > 0 and hi / pc >= 1 + R["chg_min_pct"] / 100 and hi >= R["min_price"]:
                    cands[tk], dclose[tk] = pc, float(df["Close"].iat[i])
            print(f"{day}: 그날 고가 +{R['chg_min_pct']:g}% 이상 {len(cands)}종목 1분봉 받는 중", flush=True)
            m1 = pb.download(sorted(cands), chunk=50, start=str(d), end=str(d + pd.Timedelta(days=1)),
                             interval="1m", prepost=False, quiet=True)
            pd.to_pickle(dict(cands=cands, dclose=dclose, m1=m1), _fp(day))
    return {d: _read(d) for d in days}


def load_day(day, R):
    return load_days([day], R)[day]


def entries(tk, bars, pc, W, R):
    """한 종목 하루 돌파 매수 신호 -> ([dict(i, t_sig, level, sig)], 추격 안 함 수, 돌파 수). 청산 규칙과 상관없음"""
    o, h = bars["Open"].to_numpy(float), bars["High"].to_numpy(float)
    dol = np.nancumsum(bars["Close"].to_numpy(float) * bars["Volume"].to_numpy(float))
    t = bars.index
    fired, out, chased, brk = set(), [], 0, 0
    for i in range(R["base_bars"] + 1, len(bars)):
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
        if RC.breakout(sig, level, R) == "chase":
            chased += 1
            continue
        out.append(dict(i=i, t_sig=t[i], level=level, sig=sig))
    return out, chased, brk


def exit_sim(B, i, E, tp_pct, sl_pct, early_min, early_need_pct, hold_min, W):
    """봉 i 안에서 체결가 E 로 산 뒤 -> (청산가, 이유, 청산 시각). B = dict(o, h, l, c, t)
    봉 i+1 부터 (진입한 분의 봉은 진입 전 가격이 섞여 안 봄): 마감 정리 -> 시가가 손절·익절 밖이면 시가 ->
    5분 규칙 (봉 i+early_min 시가에, 그때까지 끝난 봉 i+1.. 고가가 E +need% 못 갔으면) -> 최대 보유 (봉 i+hold_min 시가) ->
    봉 안 손절 (같은 봉에 둘 다면 손절 먼저) -> 봉 안 익절. early_min 0 = 5분 규칙 없음, hold_min 0 = 시간 제한 없음"""
    o, h, l, c, t = B["o"], B["h"], B["l"], B["c"], B["t"]
    TP, SL = VC.levels(E, dict(tp_pct=tp_pct, sl_pct=sl_pct))
    need = E * (1 + early_need_pct / 100)
    k_early = i + int(early_min) if early_min else None
    k_hold = i + int(hold_min) if hold_min else None
    peak = E
    for j in range(i + 1, len(o)):
        if t[j] >= W["flat"]:
            return o[j], "flat", t[j]
        if o[j] <= SL:
            return o[j], "sl", t[j]
        if o[j] >= TP:
            return o[j], "tp", t[j]
        if k_early is not None and j >= k_early and peak < need:
            return o[j], "time", t[j]
        if k_hold is not None and j >= k_hold:
            return o[j], "hold", t[j]
        if l[j] <= SL:
            return SL, "sl", t[j] + FC.MIN
        if h[j] >= TP:
            return TP, "tp", t[j] + FC.MIN
        if k_early is not None and j < k_early:
            peak = max(peak, h[j])
    return c[-1], "flat", t[-1] + FC.MIN


def split_bad(bars, dclose_tk):
    """야후 분할 보정 어긋남 (일봉 종가 vs 1분봉 마지막 종가 ±10% 넘게 다름) -> True = 이 종목·날 뺌"""
    if not dclose_tk or bars is None or bars.empty:
        return False
    return abs(float(bars["Close"].iat[-1]) / dclose_tk - 1) > 0.10


def day_entries(day, data, cfg):
    """하루 -> (신호 [dict(tk, i, t_sig, level, sig, B)], 감시 종목 수, 돌파 수, 추격 안 함 수, 분할 어긋남 뺀 수)"""
    R = RC.rt_cfg(cfg)
    W = FC.day_windows(pd.Timestamp(day).date(), cfg)
    out, watched, brk, chased, bad = [], 0, 0, 0, 0
    for tk, pc in data["cands"].items():
        bars = FC.regular_1m(data["m1"].get(tk), W)
        if bars is None or bars.empty:
            continue
        if split_bad(bars, data["dclose"].get(tk)):
            bad += 1
            continue
        watched += 1
        es, ch, b = entries(tk, bars, pc, W, R)
        chased += ch
        brk += b
        if es:
            B = dict(o=bars["Open"].to_numpy(float), h=bars["High"].to_numpy(float), l=bars["Low"].to_numpy(float),
                     c=bars["Close"].to_numpy(float), t=bars.index)
            out += [dict(e, tk=tk, B=B) for e in es]
    out.sort(key=lambda r: r["t_sig"])
    return out, W, watched, brk, chased, bad


def trade(e, W, X, cfg, delay_pct):
    """신호 e 를 규칙 X = dict(tp_pct, sl_pct, early_min, early_need_pct, hold_min) 로 -> 거래 dict (ret %, 수수료·슬리피지 뺌)"""
    fee = float(cfg["research"].get("fee_pct", 0.1)) / 100
    slip = lambda x: FC.slip_pct(x, cfg) / 100
    fill = e["sig"] * (1 + delay_pct / 100)
    E = fill * (1 + slip(fill))
    Xp, why, tx = exit_sim(e["B"], e["i"], E, X["tp_pct"], X["sl_pct"], X["early_min"], X["early_need_pct"], X["hold_min"], W)
    ret = (Xp * (1 - slip(Xp)) * (1 - fee)) / (E * (1 + fee)) - 1
    return dict(tk=e["tk"], t_sig=e["t_sig"], level=e["level"], sig=e["sig"], E=E, X=Xp, why=why, ret=ret * 100, t_out=tx,
                hold=(tx - e["t_sig"]).total_seconds() / 60)


def account(trades, A):
    """모의와 같은 계좌 규칙 (시각 순서) -> (산 거래, 못 산 수)"""
    taken, skipped = [], 0
    for r in sorted(trades, key=lambda r: r["t_sig"]):
        open_rows = [x for x in taken if x["t_out"] > r["t_sig"]]
        closed = [dict(tk=x["tk"], ret=x["ret"], t_out=x["t_out"]) for x in taken if x["t_out"] <= r["t_sig"]]
        if VC.account_block(A, r["t_sig"], r["tk"], open_rows, closed):
            skipped += 1
            continue
        taken.append(r)
    return taken, skipped


def rule_of(cfg):
    R, v = RC.rt_cfg(cfg), cfg["rt"]["variants"][0]
    return dict(tp_pct=float(v["tp_pct"]), sl_pct=float(v["sl_pct"]), early_min=float(R["early_min"]),
                early_need_pct=float(R["early_need_pct"]), hold_min=float(v.get("hold_min") or 0))


def run(day, delay_pct, cfg=None, data=None, rule=None, pre=None):
    """하루 백테스트. pre = day_entries 결과 (규칙·딜레이만 바꿔 여러 번 돌릴 때 다시 안 셈)"""
    cfg = cfg or VC.load_config()
    R, A = RC.rt_cfg(cfg), cfg["account"]
    if pre is None:
        data = data or load_day(day, R)
        pre = day_entries(day, data, cfg)
    es, W, watched, brk, chased, bad = pre
    X = rule or rule_of(cfg)
    taken, skipped = account([trade(e, W, X, cfg, delay_pct) for e in es], A)
    return dict(day=day, delay=delay_pct, watched=watched, brk=brk, chased=chased, skipped=skipped,
                trades=taken, trade_usd=A["trade_usd"])


def tally(res):
    t = res["trades"]
    if not t:
        return "매매 없음"
    n = {k: sum(r["why"] == k for r in t) for k in ("tp", "sl", "time", "hold", "flat")}
    w = sum(r["ret"] > 0 for r in t)
    tot = sum(r["ret"] for r in t)
    return (f"{len(t)}건 · 익절 {n['tp']} · 손절 {n['sl']}" + (f" · 초반 청산 {n['time']}" if n["time"] else "")
            + (f" · 시간 청산 {n['hold']}" if n["hold"] else "") + (f" · 마감 정리 {n['flat']}" if n["flat"] else "")
            + f" · 승률 {w / len(t) * 100:.0f}% · 합계 {tot:+.1f}% (${tot / 100 * res['trade_usd']:+,.0f})")


def report(day, results, title):
    main = next(r for r in results if r["delay"] == MAIN_DELAY)
    WHY = {"tp": "익절", "sl": "손절", "time": "초반 청산", "hold": "시간 청산", "flat": "마감 정리"}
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


def report_days(days, by_delay, title):
    """여러 날: 딜레이 가정별 합계 + 날마다 한 줄 (기본 딜레이)"""
    def merged(rs):
        return dict(trades=[t for r in rs for t in r["trades"]], trade_usd=rs[0]["trade_usd"])
    main = by_delay[MAIN_DELAY]
    m = merged(main)
    per_day = [sum(t["ret"] for t in r["trades"]) for r in main]
    lines = [f"🧪 {title} · {pd.Timestamp(days[0]):%m/%d}~{pd.Timestamp(days[-1]):%m/%d} 백테스트 ({len(days)}거래일, 1분봉)",
             f"돌파 {sum(r['brk'] for r in main)}건 · 추격 안 함 {sum(r['chased'] for r in main)}건 · "
             f"계좌 규칙으로 안 삼 {sum(r['skipped'] for r in main)}건",
             "",
             f"체결 딜레이 가정 신호가 +{MAIN_DELAY:g}%: {tally(m)}",
             f"  하루 평균 {sum(per_day) / len(days):+.2f}% · 플러스인 날 {sum(x > 0 for x in per_day)}/{len(days)}일"]
    for dl, rs in by_delay.items():
        if dl != MAIN_DELAY:
            lines.append(f"  딜레이 +{dl:g}% 면: {tally(merged(rs))}")
    lines += ["", "날짜별 (딜레이 +0.5%)"]
    for r in main:
        lines.append(f"{pd.Timestamp(r['day']):%m/%d} {tally(r)}")
    lines += ["", "※ 1분봉 근사: 신호가 +0.5% 로 체결 가정, 진입한 분의 봉은 청산 판단에서 뺌"]
    return "\n".join(lines)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    day = args[0] if args else str((pd.Timestamp.now(tz=FC.ET_S) - pd.Timedelta(days=1)).date())
    cfg = VC.load_config()
    if len(args) >= 2:                                               # 기간: python rt_backtest.py 2026-11-13 2026-12-11
        days = [str(d.date()) for d in pd.bdate_range(args[0], args[1]) if FC.market_hours(d.date(), cfg)]
        data = load_days(days, RC.rt_cfg(cfg))
        pre = {d: day_entries(d, data[d], cfg) for d in days}
        by_delay = {dl: [run(d, dl, cfg, pre=pre[d]) for d in days] for dl in DELAYS}
        text = report_days(days, by_delay, cfg["rt"].get("title", "실시간돌파매매"))
        print(text)
        if "--send" in sys.argv:
            from bf_research import send_paper
            send_paper(text)
        return
    results = [run(day, dl, cfg) for dl in DELAYS]
    text = report(day, results, cfg["rt"].get("title", "실시간돌파매매"))
    print(text)
    if "--send" in sys.argv:
        from bf_research import send_paper
        send_paper(text)


if __name__ == "__main__":
    main()
