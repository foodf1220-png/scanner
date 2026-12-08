# -*- coding: utf-8 -*-
"""test_vw.py - VWAP 2.5σ 양봉 (vw_core · vw_backtest · vw_live) 검증. 실행: python -m unittest test_vw -v"""
import json
import os
import shutil
import tempfile
import unittest

import numpy as np
import pandas as pd

import fl_core as FC
import vw_backtest as VB
import vw_core as VC
import vw_live as VL

CFG = VC.load_config()                         # 실제 설정 (12/08 사용자 지정: ③ σ 2% 이상만 하나)
P, A = CFG["pattern"], CFG["account"]
FOUR = [                                       # 처음 4버전 - 여러 버전 동시 매매·계좌 규칙 검증용
    {"id": "①", "name": "+6/-6", "tp_pct": 6.0, "sl_pct": 6.0, "hold_min": 60},
    {"id": "②", "name": "원안 +4/-7", "tp_pct": 4.0, "sl_pct": 7.0, "hold_min": 60},
    {"id": "③", "name": "σ 2% 이상만", "tp_pct": 6.0, "sl_pct": 6.0, "hold_min": 60, "filter": {"min_sigma_pct": 2.0}},
    {"id": "④", "name": "3σ", "tp_pct": 6.0, "sl_pct": 6.0, "hold_min": 60, "sigma_k": 3.0},
]
CFG4 = dict(CFG, research=dict(CFG["research"], variants=FOUR))
D0 = "2026-11-30"
W = FC.day_windows(pd.Timestamp(D0).date(), CFG)
V1 = dict(tp_pct=6.0, sl_pct=6.0, hold_min=60)


def t_of(hhmm):
    return FC.at(D0, hhmm)


def frame(rows, start="09:30"):
    """[(o,h,l,c,v)] -> 1분봉 DataFrame (뉴욕 시각)"""
    idx = pd.date_range(t_of(start), periods=len(rows), freq="1min")
    return pd.DataFrame(rows, index=idx, columns=["Open", "High", "Low", "Close", "Volume"]).astype(float)


def walk_day(seed, p0=3.0, drops=4):
    """무작위 1분봉 하루 (시가 = 직전 종가, 급락 구간 몇 번 + 반등 양봉) - 신호·익절·손절·시간 청산이 고루 나오게"""
    rng = np.random.default_rng(seed)
    n = 390
    r = rng.normal(0, 0.004, n)
    for s in rng.choice(np.arange(25, 330), drops, replace=False):
        r[s:s + 5] = -0.02 + rng.normal(0, 0.002, 5)
        r[s + 5] = 0.006
        r[s + 6:s + 30] += rng.choice([0.003, -0.003])
    rows, c = [], p0
    for i in range(n):
        o = c
        c = o * (1 + r[i])
        h = max(o, c) * (1 + abs(rng.normal(0, 0.003)))
        l = min(o, c) * (1 - abs(rng.normal(0, 0.003)))
        rows.append((round(o, 4), round(h, 4), round(l, 4), round(c, 4), float(rng.integers(40000, 90000))))
    return frame(rows)


def D_of(rows, start="09:30"):
    return VC.day_arrays(frame(rows, start))


class Core(unittest.TestCase):
    def test_vwap_sigma_formula(self):
        D = D_of([(2, 2.2, 1.9, 2.1, 100), (2.1, 2.3, 2.0, 2.2, 300), (2.2, 2.2, 1.6, 1.7, 200)])
        tp = np.array([(2.2 + 1.9 + 2.1) / 3, (2.3 + 2.0 + 2.2) / 3, (2.2 + 1.6 + 1.7) / 3])
        v = np.array([100, 300, 200.0])
        vw = (tp * v).sum() / v.sum()
        sd = np.sqrt((tp * tp * v).sum() / v.sum() - vw ** 2)
        self.assertAlmostEqual(D["vw"][2], vw, places=10)
        self.assertAlmostEqual(D["sd"][2], sd, places=10)
        self.assertAlmostEqual(D["vw"][0], tp[0], places=10)
        self.assertAlmostEqual(D["dollar"][2], (tp * v).sum(), places=6)

    def test_no_lookahead_signal_uses_bars_up_to_i(self):
        df = walk_day(3)
        full = VC.day_arrays(df)
        n_sig = 0
        for i in range(full["n"]):
            a = VC.signal_at(full, i, P, 2.5)
            b = VC.signal_at(VC.day_arrays(df.iloc[:i + 1]), i, P, 2.5)
            self.assertEqual(a is None, b is None)
            if a:
                n_sig += 1
                self.assertAlmostEqual(a["lower"], b["lower"], places=9)
        self.assertGreater(n_sig, 0)

    def base_rows(self):
        """09:30~09:59 $2.00/$2.04 왕복 (σ 작음) + 10:00 부터 급락 3봉 + 양봉"""
        rows = [(2.0, 2.05, 1.99, 2.04 if i % 2 else 2.0, 1e5) for i in range(30)]
        rows += [(2.0, 2.0, 1.9, 1.9, 1e5), (1.9, 1.9, 1.8, 1.8, 1e5), (1.8, 1.8, 1.7, 1.7, 1e5), (1.7, 1.76, 1.69, 1.75, 1e5)]
        return rows

    def test_signal_conditions(self):
        rows = self.base_rows()
        D = D_of(rows)
        s = VC.signal_at(D, 33, P, 2.5)                                    # 10:03 양봉, 하단선 아래
        self.assertIsNotNone(s)
        self.assertEqual(s["t"], t_of("10:03"))
        self.assertTrue(s["bar_close"] <= s["lower"] and s["dist_sigma"] >= 2.5)
        self.assertIsNone(VC.signal_at(D, 32, P, 2.5))                     # 음봉
        red = rows[:33] + [(1.76, 1.76, 1.69, 1.75, 1e5)]
        self.assertIsNone(VC.signal_at(D_of(red), 33, P, 2.5))             # 종가 < 시가
        self.assertIsNone(VC.signal_at(D_of(rows, "09:00"), 33, P, 2.5))  # 09:33 봉 (09:51 전)
        cheap = [(o / 2, h / 2, l / 2, c / 2, v * 2) for o, h, l, c, v in rows]
        self.assertIsNone(VC.signal_at(D_of(cheap), 33, P, 2.5))           # 종가 $0.875 < $1
        thin = [(o, h, l, c, 1e3) for o, h, l, c, v in rows]
        self.assertIsNone(VC.signal_at(D_of(thin), 33, P, 2.5))            # 거래대금 $100만 미만
        self.assertIsNone(VC.signal_at(D, 33, P, 50.0))                    # σ 배수 너무 큼

    def test_sim_exit_cases(self):
        def run(after, v=V1):
            rows = [(2.0, 2.0, 2.0, 2.0, 1e5)] * 2 + after
            return VC.sim_exit(D_of(rows), 2, v, CFG, W["flat"])
        E = 2.0 * 1.002
        TP, SL = VC.levels(E, V1)
        r, tx, why, tin, e, X = run([(2.0, 2.10, 1.99, 2.05, 1e5), (2.05, TP + 0.01, 2.0, 2.1, 1e5)])
        self.assertEqual((why, X, tx, tin), ("tp", TP, t_of("09:34"), t_of("09:32")))
        self.assertAlmostEqual(r, ((TP * 0.998 * 0.999) / (E * 1.001) - 1) * 100)
        self.assertEqual(run([(2.0, TP + 0.1, SL - 0.01, 2.0, 1e5)])[2], "sl")         # 같은 봉 둘 다 -> 손절 먼저
        r, tx, why, *_ = run([(2.0, 2.01, 1.99, 1.80, 1e5), (1.70, 1.75, 1.6, 1.7, 1e5)])
        self.assertEqual((why, _[-1], tx), ("sl", 1.70, t_of("09:33")))              # 다음 봉 시가가 손절 아래 -> 시가
        flat = [(2.0, 2.01, 1.99, 2.0, 1e5)] * 80
        r, tx, why, tin, e, X = run(flat)
        self.assertEqual((why, tx), ("time", t_of("10:32")))                          # 09:32 진입 + 60분 봉 시가
        r, tx, why, *_ = run(flat, dict(V1, hold_min=0))
        self.assertEqual(why, "flat")                                                 # 시간 청산 없음 -> 끝까지

    def test_account_block(self):
        now = t_of("11:00")
        tr = lambda tk, ret, hhmm: dict(tk=tk, ret=ret, t_out=t_of(hhmm))
        self.assertIsNone(VC.account_block(A, now, "AAA", [], []))
        three = [dict(tk=x) for x in ("B", "C", "D")]
        self.assertEqual(VC.account_block(A, now, "AAA", three, []), "동시 3종목 보유 중")
        self.assertEqual(VC.account_block(A, now, "B", three[:1], []), "이미 보유 중")
        self.assertEqual(VC.account_block(A, now, "AAA", [dict(tk="AAA")], []), "이미 보유 중")
        self.assertEqual(VC.account_block(A, now, "AAA", [], [tr("AAA", 5, "10:00"), tr("AAA", 5, "10:10"), tr("AAA", 5, "10:20")]),
                         "같은 종목 하루 3번 다 씀")
        losses = [tr("X", -6.5, "10:00"), tr("Y", -6.5, "10:10"), tr("Z", -6.5, "10:20")]
        self.assertEqual(VC.account_block(A, t_of("10:49"), "AAA", [], losses), "3연속 손실 - 뉴욕 10:50까지 쉼")
        self.assertIsNone(VC.account_block(A, t_of("10:50"), "AAA", [], losses))
        self.assertIsNone(VC.account_block(A, t_of("10:30"), "AAA", [], [losses[0], tr("W", 1, "10:05")] + losses[1:]))
        big = losses + [tr("Q", -6.5, "10:55")]                                       # 합계 -$260 <= -$200
        self.assertTrue(VC.account_block(A, t_of("14:00"), "AAA", [], big).startswith("오늘 실현 손실 $-260 (-2% 도달)"))

    def test_config(self):
        v = CFG["research"]["variants"]
        self.assertEqual([(x["id"], x["name"], x["tp_pct"], x["sl_pct"], x["hold_min"], VC.sigma_of(x, P), x["filter"]["min_sigma_pct"])
                          for x in v], [("③", "σ 2% 이상만", 6, 6, 60, 2.5, 2.0)])
        self.assertEqual((P["gap_min_pct"], P["min_price"], P["min_dollar_vol"]), (10.0, 1.0, 1e6))
        self.assertEqual((FC.clk(W["buy_start"]), FC.clk(W["buy_end"]), FC.clk(W["flat"])),
                         ("09:51ET(23:51KST)", "15:00ET(05:00KST)", "15:58ET(05:58KST)"))
        We = FC.day_windows(pd.Timestamp("2026-11-27").date(), CFG)                  # 조기 폐장 13:00
        self.assertEqual((FC.clk(We["buy_end"]), FC.clk(We["flat"])), ("12:58ET(02:58KST)", "12:58ET(02:58KST)"))
        self.assertEqual((A["capital"], A["trade_usd"], A["max_positions"], A["max_entries_per_ticker"], A["day_stop_pct"],
                          A["loss_streak"], A["rest_min"]), (10000, 1000, 3, 3, 2.0, 3, 30))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sent = []
        self.R = self.make()
        self.R.start_day(D0)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    cfg = CFG4

    def make(self):
        return VL.VWPaper(self.cfg, log=lambda m: None, state_file=os.path.join(self.tmp, "st.json"),
                          trades_file=os.path.join(self.tmp, "tr.jsonl"), signals_file=os.path.join(self.tmp, "sg.jsonl"),
                          sender=self.sent.append)

    def sig(self, tk, px, hhmm="10:30", dist=2.6, sigma_pct=2.5, key=None):
        s = dict(tk=tk, px=px, t=t_of(hhmm) - FC.MIN, gap=25.0, vwap=px * 1.07, sigma=px * sigma_pct / 100, sigma_pct=sigma_pct,
                 lower=px * 1.005, dist_sigma=dist, dollar_m=12.3, bar_open=px * 0.99, bar_close=px, key=key or f"{tk}|{hhmm}")
        self.R.on_signal(s, t_of(hhmm) + pd.Timedelta(seconds=6), "토스")

    def held(self, tk=None):
        return sorted(p["v"] for p in self.R.open if tk is None or p["tk"] == tk)

    def lines(self, name):
        p = os.path.join(self.tmp, name)
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(x) for x in f]


class Paper(Base):
    def test_signal_variants_levels_and_message(self):
        self.sig("AAA", 2.00)
        self.assertEqual(self.held(), ["①", "②", "③"])                          # ④ 3σ 는 -2.6σ 라 안 삼
        p1, p2 = self.R.open[:2]
        self.assertAlmostEqual(p1["E"], 2.004)
        self.assertEqual((p1["TP"], p1["SL"], p1["hold"]), (2.12, 1.88, 60))
        self.assertEqual((p2["TP"], p2["SL"]), (2.08, 1.86))
        m = self.sent[-1]
        self.assertTrue(m.startswith("🧪 VWAP 2.5σ 양봉 · AAA $2.00 (토스) · 오늘 1번째"))
        self.assertIn("갭 +25% · VWAP $2.14 · σ 2.5% · 하단선 $2.01", m)
        self.assertIn("신호 봉 뉴욕 10:29 $1.98 → $2.00 (VWAP -2.6σ) · 거래대금 $12.3M", m)
        self.assertIn("① +6/-6  매수 $2.00 → 익절 $2.12 (+6%) / 손절 $1.88 (-6%) · 11:30 시간 청산", m)
        self.assertIn("② 원안 +4/-7  매수 $2.00 → 익절 $2.08 (+4%) / 손절 $1.86 (-7%)", m)
        self.assertIn("④ 3σ  - VWAP -2.6σ (3σ 이상만)", m)
        self.assertTrue(m.splitlines()[-1].startswith("📊 전체 누적: 아직 끝난 거래 없음"))
        self.sig("LOW", 3.00, "10:31", dist=3.4, sigma_pct=1.2)
        self.assertEqual(self.held("LOW"), ["①", "②", "④"])
        self.assertEqual(self.lines("sg.jsonl")[-1]["decide"]["③"], "σ 1.2% (2% 이상만)")

    def test_account_rules_per_variant(self):
        for tk, hh in (("A1", "10:30"), ("A2", "10:31"), ("A3", "10:32")):
            self.sig(tk, 2.0, hh)
        self.sig("A4", 2.0, "10:33", dist=3.5)                                     # 3종목 꽉 참 (④ 는 3σ 라 비어 있음)
        self.assertEqual(self.held("A4"), ["④"])
        self.assertIn("① +6/-6  - 동시 3종목 보유 중", self.sent[-1])
        q = lambda tks, W: {tk: (1.88, "토스") for tk in tks}                       # ①③④ 손절가 $1.88 (② 는 $1.86 이라 그대로)
        self.R.tick(t_of("10:40"), W, q, force=True)
        self.assertIn("⏸ ① +6/-6 3연속 손실 - 뉴욕 11:10까지 쉼", self.sent[-1])     # 3 x -$66 = -$197 (아직 -2% 아님)
        self.assertIn("🧪 🔴 ① +6/-6 손절 · A1  -6.56% ($-66)", self.sent[-1])
        self.assertEqual(self.held(), ["②", "②", "②"])
        self.sig("B1", 2.0, "10:50")
        self.assertEqual(self.held("B1"), [])
        dec = self.lines("sg.jsonl")[-1]["decide"]
        self.assertEqual((dec["①"], dec["②"]), ("3연속 손실 - 뉴욕 11:10까지 쉼", "동시 3종목 보유 중"))
        self.sig("B2", 2.0, "11:11")
        self.assertEqual(self.held("B2"), ["①", "③"])
        losses4 = [dict(tk="X", ret=-6.56, t_out=t_of("10:40"))] * 4
        self.assertTrue(VC.account_block(A, t_of("12:00"), "Z", [], losses4).endswith("오늘 매매 끝"))

    def test_bar_check_sl_first_entry_minute_and_deadline(self):
        self.sig("AAA", 2.00, "10:30")                                              # 진입 10:30:06
        p = self.R.open[0]
        idx = pd.date_range(t_of("10:29"), periods=3, freq="1min")
        bars = pd.DataFrame([(2.0, 2.0, 1.5, 2.0, 1e5), (2.0, 2.05, 1.99, 2.0, 1e5), (2.0, 2.2, 1.8, 2.0, 1e5)], index=idx,
                            columns=["Open", "High", "Low", "Close", "Volume"])
        self.R.bar_check(t_of("10:32") + pd.Timedelta(seconds=6), {"AAA": bars.iloc[:2]})
        self.assertEqual(len(self.R.open), 3)                                       # 10:29 봉 (진입 전) 은 안 봄
        self.R.bar_check(t_of("10:32") + pd.Timedelta(seconds=6), {"AAA": bars})
        rows = self.lines("tr.jsonl")
        self.assertEqual({(r["v"], r["why"]) for r in rows}, {("①", "sl"), ("②", "sl"), ("③", "sl")})   # 같은 봉 둘 다 -> 손절
        self.assertAlmostEqual(rows[0]["X"], p["SL"] * 0.998, places=6)
        self.sig("BBB", 2.00, "10:40")
        late = pd.DataFrame([(2.0, 2.5, 1.99, 2.0, 1e5)], index=[t_of("11:40")], columns=["Open", "High", "Low", "Close", "Volume"])
        self.R.bar_check(t_of("11:41"), {"BBB": late})                              # 시간 청산 시각(11:40) 뒤 봉은 안 봄
        self.assertEqual(len(self.R.open), 3)

    def test_tick_time_exit_and_day_end(self):
        self.sig("AAA", 2.00, "10:30")
        q = lambda tks, W: {tk: (2.03, "토스") for tk in tks}
        self.R.tick(t_of("11:30"), W, q, force=True)                                # 59분 54초 -> 아직
        self.assertEqual(len(self.R.open), 3)
        self.R.tick(t_of("11:30") + pd.Timedelta(seconds=6), W, q, force=True)
        self.assertEqual({r["why"] for r in self.lines("tr.jsonl")}, {"time"})
        self.sig("BBB", 3.00, "15:00", dist=3.2)
        self.R.day_end(W["flat"], W, lambda tks, W: {"BBB": (3.10, "토스")})
        s = self.sent[-1]
        self.assertTrue(s.startswith("🧪 VWAP 2.5σ 양봉 모의 결과 · 2026-11-30"))
        self.assertIn("신호 2건 (2종목) · 가상 매수한 신호 2건", s)
        self.assertIn("① +6/-6 (+6/-6 60분)\n   오늘 2건 2승 0패 (승률 100%)", s)
        self.assertIn("④ 3σ (+6/-6 60분 · 3σ)\n   오늘 1건 1승 0패", s)
        self.assertIn("시간 청산 1 장 마감 청산 1", s)
        self.assertIn("계좌 $+", s)
        self.assertEqual(self.R.open, [])

    def test_restart_restores_positions_and_keys(self):
        self.sig("AAA", 2.00, "10:30")
        R2 = self.make()
        R2.start_day(D0)
        self.assertEqual(len(R2.open), 3)
        self.assertEqual(R2.fired(), {"AAA|10:30"})


class RealConfig(Base):
    """실제 설정 (③ σ 2% 이상만 하나): σ 2% 미만 신호는 알림 없이 기록만, 넘으면 매수 알림"""
    cfg = CFG

    def test_only_variant3(self):
        self.sig("LOW", 2.00, "10:30", sigma_pct=1.5)
        self.assertEqual((self.R.open, self.sent), ([], []))
        self.assertEqual(self.lines("sg.jsonl")[-1]["decide"], {"③": "σ 1.5% (2% 이상만)"})
        self.sig("HIGH", 2.00, "10:31", sigma_pct=3.0)
        self.assertEqual(self.held(), ["③"])
        m = self.sent[-1]
        self.assertIn("③ σ 2% 이상만  매수 $2.00 → 익절 $2.12 (+6%) / 손절 $1.88 (-6%) · 11:31 시간 청산", m)
        self.assertEqual(len([x for x in m.splitlines() if "매수 $" in x]), 1)
        self.assertEqual(self.R.describe(), "③ +6/-6 60분 · σ 2%↑")
        self.R.day_end(W["flat"], W, lambda tks, W: {"HIGH": (2.05, "토스")})
        self.assertIn("신호 2건 (2종목) · 가상 매수한 신호 1건", self.sent[-1])
        self.assertIn("③ σ 2% 이상만 (+6/-6 60분 · σ 2%↑)\n   오늘 1건 1승 0패", self.sent[-1])


class ReplayPB:
    """정해진 1분봉을 실시간처럼: now 까지 끝난 봉 + 진행 중인 봉 (시가만)"""

    def __init__(self, full, quotes=None):
        self.full, self.now, self.calls = full, None, []
        self.quotes = quotes or []

    def download(self, tks, chunk=50, period="1d", interval="1m", prepost=False, **kw):
        self.calls.append(tuple(tks))
        cur = self.now.floor("min")
        out = {}
        for tk in tks:
            df = self.full.get(tk)
            if df is None:
                continue
            done = df[df.index < cur]
            if cur in df.index:
                o = df.at[cur, "Open"]
                done = pd.concat([done, pd.DataFrame([(o, o, o, o, 0.0)], index=[cur], columns=df.columns)])
            out[tk] = done
        return out

    def screen_all(self):
        return self.quotes, len(self.quotes)

    @staticmethod
    def epoch_date(x):
        return pd.Timestamp(int(x), unit="s", tz="UTC").tz_convert(FC.ET_S).date() if x else None


class NoToss:
    enabled = False

    def available(self):
        return False


class Live(Base):
    def setUp(self):
        super().setUp()
        self._orig = VL._pb

    def tearDown(self):
        VL._pb = self._orig
        super().tearDown()

    def live(self, pb):
        VL._pb = lambda: pb
        L = VL.VWLive(CFG4)
        L.toss, L.paper, L.log = NoToss(), self.R, (lambda m: None)
        self.R.tick_sec = 0
        return L

    def replay(self, L, pb, until=None):
        m = W["open"] + FC.MIN
        end = until or W["flat"]
        while m <= end:
            now = m + pd.Timedelta(seconds=6)
            pb.now = now
            if now >= W["flat"]:
                self.R.day_end(now, W, L.quote)
                break
            L.minute(now, W)
            self.R.tick(now, W, L.quote, force=True)
            m += FC.MIN

    def test_replay_matches_backtest_all_variants(self):
        full = {f"T{s}": walk_day(s, p0=2.0 + s % 5) for s in range(1, 9)}
        pb = ReplayPB(full)
        L = self.live(pb)
        L.cands = {tk: dict(gap=20.0, pc=1.0) for tk in full}
        self.replay(L, pb)
        X = [dict(day=D0, tk=tk, D=VC.day_arrays(FC.regular_1m(df, W)), W=W, gap=20.0) for tk, df in full.items()]
        S = {k: VB.signals(X, CFG, k) for k in (2.5, 3.0)}
        live = self.lines("tr.jsonl")
        whys = set()
        for v in FOUR:
            bt = VB.run(VB.pick(S, v, P), v, CFG)
            lv = sorted((r for r in live if r["v"] == v["id"]), key=lambda r: (r["t_in"], r["tk"]))
            self.assertEqual([(r["tk"], f"{r['t_in']:%H:%M}", r["why"]) for r in bt],
                             [(r["tk"], f"{pd.Timestamp(r['t_in']).tz_convert(FC.ET_S):%H:%M}", r["why"]) for r in lv], v["id"])
            for a, b in zip(bt, lv):
                self.assertAlmostEqual(a["ret"], b["ret"], places=2)
            whys |= {r["why"] for r in bt}
        self.assertGreaterEqual(len([r for r in live if r["v"] == "①"]), 8)
        self.assertTrue({"tp", "sl", "time"} <= whys, whys)
        blocked = [d for r in self.lines("sg.jsonl") for d in r["decide"].values() if d != "매수"]
        self.assertTrue(any("보유 중" in d or "쉼" in d or "다 씀" in d for d in blocked), blocked)

    def test_late_candidate_past_signals_not_bought(self):
        full = {"T3": walk_day(3)}
        X = [dict(day=D0, tk="T3", D=VC.day_arrays(full["T3"]), W=W, gap=20.0)]
        first = VB.signals(X, CFG, 2.5)[0]["t"]
        pb = ReplayPB(full)
        L = self.live(pb)
        self.replay(L, pb, until=first + pd.Timedelta(minutes=5))                  # 감시 목록에 없던 동안 지나감
        L.cands = {"T3": dict(gap=20.0, pc=1.0)}
        pb.now = first + pd.Timedelta(minutes=6, seconds=6)
        L.minute(pb.now, W)
        self.assertFalse(any(p["feat"]["bar"] == f"{first:%H:%M}" for p in self.R.open))
        self.assertIn(f"T3|{first:%H:%M}", L.fired)

    def test_scan_gap_filter(self):
        ep = int(t_of("09:45").timestamp())
        q = lambda s, o, pc, px, t=ep: dict(symbol=s, regularMarketOpen=o, regularMarketPreviousClose=pc, regularMarketPrice=px,
                                            regularMarketTime=t)
        pb = ReplayPB({}, [q("GAP", 2.2, 2.0, 2.1), q("SMALL", 2.1, 2.0, 2.1), q("CHEAP", 0.7, 0.6, 0.7), q("ETF", 3, 2, 3),
                           q("OLD", 2.5, 2.0, 2.4, ep - 86400 * 3), q("EDGE", 1.1, 1.0, 1.05)])
        L = self.live(pb)
        L.uni = {s: "" for s in ("GAP", "SMALL", "CHEAP", "OLD", "EDGE")}
        self.assertEqual(L.scan(t_of("09:45"), W), ["GAP", "EDGE"])
        self.assertAlmostEqual(L.cands["GAP"]["gap"], 10.0)


if __name__ == "__main__":
    unittest.main()
