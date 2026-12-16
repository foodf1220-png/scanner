# -*- coding: utf-8 -*-
"""
czv1_backtest.py - C자리 V1.0 백테스트 (판단은 czv1_core 와 같은 함수). 3분봉 = 야후 1분봉을 묶음 (1분봉은 최근 30일만)
  python czv1_backtest.py 2026-11-13 2026-12-11 [--send]
  python czv1_backtest.py 2026-10-15 2026-12-11 --5m        5분봉 40일 (진입 조건 확인용)

[데이터] 거래일 T 마다: 전 거래일 D 에 종가 +30% · $min_price (12/12 밤~ 0 = 전체 가격대) · 거래대금 $5M 인 보통주 -> D·T 정규장 1분봉 (scalp_data/czv1 에 저장)
[진입] czv1_core.entry_check 를 T 의 끝난 3분봉마다 -> 다음 봉 시가 (+ 가격대별 슬리피지), 종목당 하루 1번
[청산] 봉 j 마다: 시가가 손절 아래면 시가 · 봉 안 손절 (같은 봉이면 손절 먼저) · +10% 닿으면 (tp 는 그 값에 익절)
       그 뒤 끝난 봉이 하락 전환이면 다음 봉 시가 (trail 은 봉 안 최고가 -5%) · 15:58 정리. 수수료 편도 0.1%
[비교] 스펙 5번: A/B/C 거래량 1.2/1.5/2배 · D 매집/급등 시간 비율 · E 3분봉 하락 전환 방식 +
       '거래량만 튀고 가격 안 오른 봉' vs '매수세 들어온 봉' (pa)
"""
import itertools
import os
import sys

import numpy as np
import pandas as pd

import czv1_core as CV
import fl_core as FC
import vw_core as VC

CACHE = r"C:\Users\hyeonil\scalp_data\czv1"


def trade_days(a, b, cfg):
    return [d.date() for d in pd.bdate_range(a, b) if FC.market_hours(d.date(), cfg)]


def prev_day(d, cfg):
    x = pd.Timestamp(d) - pd.Timedelta(days=1)
    while not FC.market_hours(x.date(), cfg):
        x -= pd.Timedelta(days=1)
    return x.date()


def load(days, cfg, P, interval="1m"):
    """{T: dict(D, cands {종목: dict(pc, close, dollar)}, m1 {종목: D~T 분봉}, minp, minsurge)}. interval 5m = 60일까지 (3분봉 대신 5분봉으로 확인용).
    저장본이 더 높은 가격 기준 (minp, 없으면 $1 = 12/12 처음 받은 것) 이나 더 높은 급등 기준 (minsurge, 없으면 +30%) 이면
    후보를 다시 고르고 없는 종목 분봉만 더 받음 (야후 1분봉은 최근 30일, 5분봉은 60일까지라 오래된 날 새 종목은 못 받을 수 있음)"""
    import pullback as pb
    from scanner import load_universe
    os.makedirs(CACHE, exist_ok=True)
    fp = lambda T: os.path.join(CACHE, f"czv1_{T}.pkl" if interval == "1m" else f"czv1_{interval}_{T}.pkl")
    have = {T: pd.read_pickle(fp(T)) for T in days if os.path.exists(fp(T))}
    need = [T for T in days if T not in have or have[T].get("minp", 1.0) > P["min_price"]
            or have[T].get("minsurge", 30.0) > P["surge_min_pct"]]
    if need:
        uni = sorted(load_universe())
        d0 = prev_day(prev_day(min(need), cfg), cfg)
        print(f"일봉 받는 중 ({len(uni)}종목, {d0}~{max(need)})", flush=True)
        daily = pb.download(uni, chunk=100, start=str(pd.Timestamp(d0) - pd.Timedelta(days=5))[:10],
                            end=str(pd.Timestamp(max(need)) + pd.Timedelta(days=1))[:10], interval="1d", quiet=True)
        for T in need:
            D = prev_day(T, cfg)
            cands = {}
            for tk, df in daily.items():
                df = df.dropna(subset=["Close"])
                dates = [pd.Timestamp(x).date() for x in df.index]
                if D not in dates or dates.index(D) == 0:
                    continue
                i = dates.index(D)
                c, pc = float(df["Close"].iat[i]), float(df["Close"].iat[i - 1])
                dol = c * float(df["Volume"].iat[i] or 0)
                if CV.is_surge(c, pc, dol, P):
                    cands[tk] = dict(pc=pc, close=c, dollar=dol)
            m1 = dict((have.get(T) or {}).get("m1") or {})
            new = sorted(set(cands) - set(m1))
            print(f"{T}: 전날 ({D}) +{P['surge_min_pct']:g}% 급등 {len(cands)}종목 · {interval} 봉 새로 받음 {len(new)}종목", flush=True)
            if new:
                m1.update(pb.download(new, chunk=50, start=str(D), end=str(pd.Timestamp(T) + pd.Timedelta(days=1))[:10],
                                      interval=interval, prepost=False, quiet=True))
            pd.to_pickle(dict(D=D, cands=cands, m1=m1, minp=P["min_price"], minsurge=P["surge_min_pct"]), fp(T))
    out = {T: pd.read_pickle(fp(T)) for T in days}
    for x in out.values():                                           # 더 낮은 기준으로 받은 저장본이면 지금 기준으로 거름
        x["cands"] = {tk: c for tk, c in x["cands"].items()
                      if c["close"] >= P["min_price"] and c["close"] >= c["pc"] * (1 + P["surge_min_pct"] / 100)}
    return out


def prepare(T, x, cfg, P):
    """종목마다 (info, 고점 뒤 3분봉 numpy, T 첫 봉 위치, W_T) - 청산 규칙과 상관없는 준비"""
    W_t, W_d = FC.day_windows(T, cfg), FC.day_windows(x["D"], cfg)
    out = {}
    for tk, cd in x["cands"].items():
        raw = x["m1"].get(tk)
        d1, t1 = FC.regular_1m(raw, W_d), FC.regular_1m(raw, W_t)
        if d1.empty or t1.empty:
            continue
        if abs(float(d1["Close"].iat[-1]) / cd["close"] - 1) > 0.10:      # 분할 보정 어긋남
            continue
        info = CV.surge_info(d1, cd["pc"], W_d)
        if info is None:
            continue
        bd, bt = CV.to_bars(d1, P["bar_min"]), CV.to_bars(t1, P["bar_min"])
        post = pd.concat([bd[bd.index > info["tH"].floor(f"{P['bar_min']}min")], bt])
        B = {k: post[c].to_numpy(float) for k, c in (("o", "Open"), ("h", "High"), ("l", "Low"), ("c", "Close"), ("v", "Volume"))}
        B["t"] = post.index
        k0 = int(np.searchsorted(post.index, W_t["open"]))
        out[tk] = (info, B, k0, W_t)
    return out


def signals(prep, P):
    """종목마다 첫 매수 신호 [(tk, k, why_none)] + 가격 조건만 빼고 맞은 '거래량만 튄' 봉 (비교용)"""
    sig, fake = [], []
    bm = pd.Timedelta(minutes=P["bar_min"])
    for tk, (info, B, k0, W_t) in prep.items():
        z = CV.Zone(info, P)
        B["L_prev"] = [None] * len(B["t"])
        cum, got, got_fake = 0.0, 0, False
        for k in range(len(B["t"])):
            B["L_prev"][k] = z.push(B["t"][k], B["o"][k], B["h"][k], B["l"][k], B["c"][k])
            if k < k0:
                continue
            cum += B["c"][k] * B["v"][k]
            t_end = B["t"][k] + bm
            if B["t"][k] < W_t["buy_start"] or t_end > W_t["buy_end"] or k + 1 >= len(B["t"]):
                continue
            why = CV.entry_check(z, k, B, t_end, W_t, cum, P)
            if why is None and got < P["max_entries_per_ticker"]:
                sig.append((tk, k))
                got += 1
            elif why == "거래량만 튀고 가격 안 오름" and not got_fake and not got:
                fake.append((tk, k))
                got_fake = True
    return sig, fake


def exit_sim(B, k1, E, SL, P, kind, ema):
    """봉 k1 시가 E 매수 -> (청산가, 이유, 청산 시각).
    arm_within_min (0 = 끔, 12/12 밤 시험): 진입 뒤 그 분이 지나도록 +arm_within_pct (없으면 arm_pct) 에 한 번도 못 닿았으면
    그 시각 뒤 첫 봉 시가에 정리 ('time')"""
    o, h, l, c, t = B["o"], B["h"], B["l"], B["c"], B["t"]
    n = len(t)
    arm = E * (1 + P["arm_pct"] / 100)
    tr = P["trail_pct"] / 100
    lim = float(P.get("arm_within_min") or 0)
    need = E * (1 + float(P.get("arm_within_pct") or P["arm_pct"]) / 100)
    armed, peak, reached = False, E, False
    nxt = lambda j: (o[j + 1], t[j + 1]) if j + 1 < n else (c[j], t[j] + pd.Timedelta(minutes=P["bar_min"]))
    for j in range(k1, n):
        if lim and not reached and j > k1 and (t[j] - t[k1]).total_seconds() / 60 >= lim:
            return o[j], "time", t[j]
        if j > k1 and o[j] <= SL:
            return o[j], "sl", t[j]
        if armed and kind == "trail" and o[j] <= peak * (1 - tr):
            return o[j], "rev", t[j]
        if l[j] <= SL and not (armed and kind == "trail" and peak * (1 - tr) >= SL):
            return SL, "sl", t[j]
        if h[j] >= need:
            reached = True
        if not armed:
            if h[j] >= arm:
                if kind == "tp":
                    return arm, "tp", t[j]
                armed, peak = True, max(peak, h[j])
                if kind != "trail" and CV.reversal(kind, j, B, ema):
                    X, tx = nxt(j)
                    return X, "rev", tx
            continue
        if kind == "trail":
            if l[j] <= peak * (1 - tr):
                return peak * (1 - tr), "rev", t[j]
            peak = max(peak, h[j])
        elif CV.reversal(kind, j, B, ema):
            X, tx = nxt(j)
            return X, "rev", tx
    return c[-1], "flat", t[-1]


def trade(tk, k, prep, P, kind, cfg):
    info, B, k0, W_t = prep[tk]
    fee = float(cfg["research"].get("fee_pct", 0.1)) / 100
    slip = lambda x: FC.slip_pct(x, cfg) / 100
    o = B["o"][k + 1]
    E = o * (1 + slip(o))
    L = B["L_prev"][k] if B["L_prev"][k] is not None else B["l"][k]
    L = min(L, B["l"][k])
    SL = CV.stop_of(E, L, P)
    ema = CV.ema_of(B["c"], int(P["ema_len"])) if kind == "ema" else None
    if SL >= E:                                  # 12/16: 다음 봉 시가가 손절선 아래로 갭 -> 실전 (monitor) 처럼 바로 그 값에 매도
        X, why, tx = E, "sl", B["t"][k + 1]       #   (전엔 손절가에 판 걸로 쳐서 +수익이 됐음)
    else:
        X, why, tx = exit_sim(B, k + 1, E, SL, P, kind, ema)
    ret = (X * (1 - slip(X)) * (1 - fee)) / (E * (1 + fee)) - 1
    return dict(tk=tk, t_sig=B["t"][k + 1], E=E, SL=SL, risk=(1 - SL / E) * 100, X=X, why=why, ret=ret * 100, t_out=tx,
                hold=(tx - B["t"][k + 1]).total_seconds() / 60, peak=float(np.max(B["h"][k + 1:])) / E * 100 - 100)


def stats(rows, days):
    if not rows:
        return dict(n=0)
    r = np.array([x["ret"] for x in rows])
    w, ls = r[r > 0], r[r <= 0]
    cum = np.cumsum(r[np.argsort([x["t_sig"] for x in rows])])
    mdd = float(np.min(cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:])) if len(cum) else 0.0
    half = set(days[: len(days) // 2])
    a = [x["ret"] for x in rows if x["t_sig"].date() in half]
    b = [x["ret"] for x in rows if x["t_sig"].date() not in half]
    return dict(n=len(r), win=(r > 0).mean() * 100, avg=r.mean(), payoff=(w.mean() / -ls.mean()) if len(w) and len(ls) and ls.mean() < 0 else np.nan,
                total=r.sum(), mdd=mdd, first=np.mean(a) if a else np.nan, second=np.mean(b) if b else np.nan,
                n1=len(a), n2=len(b))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    cfg = VC.load_config()
    P0 = CV.cv_cfg(cfg)
    interval = "5m" if "--5m" in sys.argv else "1m"
    if interval == "5m":                                             # 5분봉 확인: 3분봉 대신 5분봉, 거래량 평균 6봉 (= 30분)
        P0 = dict(P0, bar_min=5, vol_avg_bars=6)
    days = trade_days(args[0], args[1], cfg) if len(args) >= 2 else trade_days("2026-11-13", "2026-12-11", cfg)
    data = load(days, cfg, P0, interval)
    prep = {T: prepare(T, data[T], cfg, P0) for T in days}
    print(f"기간 {days[0]}~{days[-1]} ({len(days)}일) · 전날 +{P0['surge_min_pct']:g}% 급등 종목·날 "
          f"{sum(len(x['cands']) for x in data.values())} (1분봉 있는 것 {sum(len(p) for p in prep.values())})")
    rows = []
    for vm, tr, pa in itertools.product((1.2, 1.5, 2.0), (0.0, 0.5, 1.0, 1.5), ("stop", "buy")):
        P = dict(P0, vol_mult=vm, time_ratio_min=tr, pa=pa)
        sig = {T: signals(prep[T], P) for T in days}
        for kind in CV.EXITS:
            tl = [trade(tk, k, prep[T], P, kind, cfg) for T in days for tk, k in sig[T][0]]
            rows.append(dict(vol=vm, ratio=tr, pa=pa, exit=kind, **stats(tl, days)))
        if pa == "stop":
            ft = [trade(tk, k, prep[T], P, "prev_low", cfg) for T in days for tk, k in sig[T][1]]
            rows.append(dict(vol=vm, ratio=tr, pa="가격안오름", exit="prev_low", **stats(ft, days)))
    G = pd.DataFrame(rows)
    out = os.path.join(CACHE, f"czv1_grid_{interval}_p{P0['min_price']:g}.csv")
    G.to_csv(out, index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 400)
    cols = ["vol", "ratio", "pa", "exit", "n", "win", "avg", "payoff", "total", "mdd", "first", "second"]
    print(G[cols].round(2).to_string(index=False))
    print("저장:", out)


if __name__ == "__main__":
    main()
