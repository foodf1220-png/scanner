# -*- coding: utf-8 -*-
"""
cz_backtest.py - C자리 모의 버전별 · 익절/손절별 백테스트 (cz_core 와 같은 판단, 5분봉 근사)

데이터: 야후 5분봉 60일 (C:\\Users\\hyeonil\\scalp_data\\c_zone, 없으면 받음) - 하루 고가/저가 1.3배 이상 + 거래량 50만 주 종목-날
체결: 터치 = 봉 안에서 min(시가, 224선), 그 봉은 손절만 확인 (고가가 터치 전인지 알 수 없어 익절은 다음 봉부터)
      지지 확인 = 다음 봉 시가. 이후 봉: 시가가 손절·익절 밖이면 시가, 아니면 같은 봉에 둘 다면 손절 먼저
      손절·익절가 = 슬리피지 포함 진입가 기준 % (모의 봇 bf_research 와 같음), 청산가에서 슬리피지 빼고 수수료 0.1% x 2
      같은 버전에서 그 종목을 아직 들고 있으면 새 신호 안 삼 (모의 봇과 같음). 한국 05:30 전량 청산
누적 = 거래별 수익률 합 (모의 봇 텔레그램 '누적'과 같은 방식)
[실행] python cz_backtest.py
"""
import collections
import os
import sys
from datetime import date

import numpy as np
import pandas as pd

import cz_core as CZ
import fl_core as FC

DATA = r"C:\Users\hyeonil\scalp_data\c_zone"
START = date(2026, 10, 9)


def load_data():
    from pullback import download
    from scanner import load_universe
    os.makedirs(DATA, exist_ok=True)
    p = os.path.join(DATA, "daily.pkl")
    if os.path.exists(p):
        daily = pd.read_pickle(p)
    else:
        daily = download(sorted(load_universe()), chunk=100, period="3mo", interval="1d", quiet=False)
        pd.to_pickle(daily, p)
    cands = collections.defaultdict(list)
    for tk, df in daily.items():
        df = df.dropna(subset=["Close"])
        pc = df["Close"].shift(1).to_numpy()
        for i in range(1, len(df)):
            d = pd.Timestamp(df.index[i]).date()
            if d < START or not FC.market_hours(d):
                continue
            h, l, v = float(df["High"].iat[i]), float(df["Low"].iat[i]), float(df["Volume"].iat[i])
            if v >= 5e5 and l > 0 and (h / l >= 1.30 or h / pc[i] >= 1.30):
                cands[tk].append(d)
    p = os.path.join(DATA, "m5.pkl")
    if os.path.exists(p):
        m5 = pd.read_pickle(p)
    else:
        m5 = download(sorted(cands), chunk=50, period="60d", interval="5m", prepost=False, quiet=False)
        pd.to_pickle(m5, p)
    return cands, m5


def signals(cands, m5, cfg):
    """모든 종목-날의 C자리 신호 + 그날 배열"""
    out = []
    for tk, ds in cands.items():
        df5 = CZ.regular_5m(m5.get(tk))
        if len(df5) < 300:
            continue
        for d in ds:
            D = CZ.day_arrays(df5, d, cfg["pattern"])
            W = FC.day_windows(d, cfg)
            if D is None or W is None:
                continue
            for s in CZ.scan_day(D, cfg["pattern"], buy_end=W["buy_end"]):
                out.append(dict(s, tk=tk, day=str(d), D=D, W=W))
    return out


def sim_exit(s, tp, sl, cfg, fee, entry_tp=False):
    """entry_tp=True 는 비교용만: 터치 봉 안 고가로 익절 인정 (고가가 터치 전일 수 있어 미래 데이터)"""
    D, W, k = s["D"], s["W"], s["k"]
    o, h, l, c, t = D["o"], D["h"], D["l"], D["c"], D["t"]
    slip = lambda x: FC.slip_pct(x, cfg) / 100
    E = s["E_raw"] * (1 + slip(s["E_raw"]))
    SL = E * (1 - sl / 100)
    TP = (np.inf if tp is None else max(s["H"], E * 1.02) if tp == "high" else E + (s["H"] - E) / 2 if tp == "half"
          else E * (1 + tp / 100))
    intrabar = s["kind"] in ("touch", "reclaim") and not entry_tp
    X, why, j = None, "flat", D["n"] - 1
    for j in range(k, D["n"]):
        if t[j] >= W["flat"]:
            X = o[j]
            break
        if j > k and o[j] <= SL:
            X, why = o[j], "sl"
            break
        if j > k and o[j] >= TP:
            X, why = o[j], "tp"
            break
        if l[j] <= SL:
            X, why = SL, "sl"
            break
        if (j > k or not intrabar) and h[j] >= TP:
            X, why = TP, "tp"
            break
    if X is None:
        X = c[-1]
    ret = (X * (1 - slip(X)) * (1 - fee)) / (E * (1 + fee)) - 1
    return ret * 100, j, why


VARIANTS = [
    ("① 224 터치", dict(kind="touch", lo=10, hi=35, vol=True)),
    ("② 224 지지 확인", dict(kind="confirm", lo=10, hi=35, vol=True)),
    ("③ 터치 20~35%", dict(kind="touch", lo=20, hi=35, vol=True)),
    ("④ 터치 거래량 무관", dict(kind="touch", lo=10, hi=35, vol=False)),
    ("⑤ 224 회복", dict(kind="reclaim", lo=10, hi=35, vol=True)),
    ("⑥ 회복 거래량 무관", dict(kind="reclaim", lo=10, hi=35, vol=False)),
    ("⑦ 지지 확인 거래량 무관", dict(kind="confirm", lo=10, hi=35, vol=False)),
]
TPS = [5, 7, 10, 15, 20, "half", "high", None]
SLS = [5, 7, 10, 15]
TP_KO = {"half": "절반 회복", "high": "전고점", None: "없음"}


def pick(S, f):
    return [s for s in S if s["kind"] == f["kind"] and f["lo"] <= s["depth"] < f["hi"]
            and (not f["vol"] or (s["vol_boom"] and s["vol_dry"]))]


def run(sigs, tp, sl, cfg, fee, entry_tp=False):
    """버전 하나의 거래 (같은 종목 보유 중이면 건너뜀)"""
    rows, busy = [], {}
    for s in sorted(sigs, key=lambda x: (x["t"], x["tk"])):
        key = (s["tk"], s["day"])
        if key in busy and s["k"] <= busy[key]:
            continue
        r, j, why = sim_exit(s, tp, sl, cfg, fee, entry_tp)
        busy[key] = j
        rows.append(dict(day=s["day"], t=s["t"], tk=s["tk"], ret=r, why=why, price=s["E_raw"], depth=s["depth"]))
    return rows


def stats(rows, half):
    if not rows:
        return None
    r = np.array([x["ret"] for x in rows])
    cum = np.cumsum(r)
    a = np.array([x["ret"] for x in rows if x["day"] in half])
    b = np.array([x["ret"] for x in rows if x["day"] not in half])
    return dict(n=len(r), wr=(r > 0).mean() * 100, avg=r.mean(), sum=r.sum(),
                mdd=(cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:]).min(),
                a=a.sum() if len(a) else 0.0, b=b.sum() if len(b) else 0.0, na=len(a), nb=len(b),
                tp=sum(x["why"] == "tp" for x in rows), sl=sum(x["why"] == "sl" for x in rows))


def tp_name(tp):
    return TP_KO.get(tp, f"+{tp}") if not isinstance(tp, (int, float)) else f"+{tp}"


def main():
    cfg = CZ.load_config()
    fee = cfg["research"]["fee_pct"] / 100
    cands, m5 = load_data()
    S = signals(cands, m5, cfg)
    days = sorted({s["day"] for s in S})
    half = set(days[:len(days) // 2])
    print(f"신호 있는 날 {days[0]} ~ {days[-1]} ({len(days)}일) · 신호 {len(S)}건 ("
          + " / ".join(f"{CZ.KIND_KO[k]} {sum(s['kind'] == k for s in S)}" for k in CZ.KINDS) + ") · 조정폭 10~50% 전부")
    print(f"224선 = {cfg['pattern']['ma_type'].upper()} {cfg['pattern']['ma_len']} · 수수료 {fee * 100:g}% x 2 + 슬리피지 · "
          f"앞 절반 {days[0]}~{max(half)}")
    best = []
    for name, f in VARIANTS:
        sg = pick(S, f)
        print(f"\n[{name}] 신호 {len(sg)}건 · 칸 = 누적(합) / 거래당 / 승률")
        print("  손절\\익절 " + "".join(f"{tp_name(tp):>22s}" for tp in TPS))
        for sl in SLS:
            cells = []
            for tp in TPS:
                st = stats(run(sg, tp, sl, cfg, fee), half)
                cells.append(f"{st['sum']:+7.1f} {st['avg']:+5.2f} {st['wr']:3.0f}%" if st else f"{'-':>21s}")
                if st:
                    best.append((name, tp, sl, st))
            print(f"  -{sl:<2d}       " + "".join(f"{c:>22s}" for c in cells))
    print("\n[버전별 누적 상위 5 (앞·뒤 절반 모두 플러스만 ✓)]")
    for name, _ in VARIANTS:
        xs = sorted([b for b in best if b[0] == name], key=lambda b: -b[3]["sum"])[:5]
        base = next(b for b in best if b[0] == name and b[1] == 5 and b[2] == 5)[3]
        print(f"  {name}  (기준 ±5: 누적 {base['sum']:+.1f}% · {base['n']}건 {base['wr']:.0f}% · MDD {base['mdd']:+.1f}%)")
        for _, tp, sl, st in xs:
            ok = "✓" if st["a"] > 0 and st["b"] > 0 else " "
            print(f"   {ok} 익절 {tp_name(tp):>6s} / 손절 -{sl:<2d}  {st['n']:3d}건 승률 {st['wr']:3.0f}% 거래당 {st['avg']:+5.2f}% "
                  f"누적 {st['sum']:+6.1f}% MDD {st['mdd']:+6.1f}% | 앞 {st['a']:+6.1f}% ({st['na']}) → 뒤 {st['b']:+6.1f}% ({st['nb']}) "
                  f"| 익절 {st['tp']} 손절 {st['sl']}")
    print("\n[cz_config.json 모의 버전 그대로]")
    for v in cfg["research"]["variants"]:
        flt = v.get("filter") or {}
        f = dict(kind=flt["kind"], lo=flt.get("depth_min", 0), hi=flt.get("depth_max", 100), vol=bool(flt.get("vol")))
        tp = "high" if v.get("tp_mode") == "high" else v["tp_pct"]
        for lab, ff in (("", f), ("  └ 거래량 조건 맞은 것만", dict(f, vol=True))):
            st = stats(run(pick(S, ff), tp, v["sl_pct"], cfg, fee), half)
            name = lab or f"{v['id']} {v['name']} (익절 {tp_name(tp)} / 손절 -{v['sl_pct']:g})"
            print(f"  {name:34s} " + (f"{st['n']:3d}건 승률 {st['wr']:3.0f}% 거래당 {st['avg']:+5.2f}% 누적 {st['sum']:+6.1f}% "
                                       f"MDD {st['mdd']:+6.1f}% | 앞 {st['a']:+6.1f}% → 뒤 {st['b']:+6.1f}%" if st else "0건"))


if __name__ == "__main__":
    sys.exit(main())
