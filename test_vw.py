# -*- coding: utf-8 -*-
"""test_vw.py - VWAP 2.5σ 양봉 (vw_core · vw_backtest · vw_live) 검증. 실행: python -m unittest test_vw -v"""
import collections
import json
import os
import shutil
import tempfile
import unittest

import numpy as np
import pandas as pd

import fl_core as FC
import go_backtest as GB
import go_core as GC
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
CFG4 = dict(CFG, research=dict(CFG["research"], variants=FOUR),
            live=dict(CFG["live"], enabled=True))   # 실전 A 흐름 시험은 켜고 (12/12~ 실제 설정은 꺼짐 - RealConfig.test_live_config)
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
        self.assertIsNone(VC.signal_at(D_of(rows, "08:50"), 33, P, 2.5))  # 09:23 봉 (09:31 전 - 12/09 부터 개장 직후부터)
        self.assertIsNotNone(VC.signal_at(D_of(rows, "09:00"), 33, P, 2.5))  # 09:33 봉 (12/08 까지는 09:51 전이라 안 됐음)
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
                          for x in v], [("③", "+3", 3, 6, 60, 2.5, 2.0),            # 12/09 사용자: 익절 +3
                                        ("+4", "+4", 4, 6, 60, 2.5, 2.0)])           # 12/12 사용자: 전 실전 😊 반등 +4 를 모의로
        self.assertEqual(CFG["title"], "😊 반등")
        g = CFG["go"]
        self.assertEqual((g["enabled"], g["title"], g["variants"]),
                         (True, "🚀 급등 +3", [{"id": "B", "name": "10시 5점 만점", "tp_pct": 3.0, "sl_pct": 6.0, "hold_min": 0}]))
        G = GC.go_cfg(CFG)
        self.assertEqual((G["check_et"], G["score_min"], G["hi_after_min"], G["above_vwap_pct"], G["range_pos_min"], G["gap_min_pct"],
                          G["min_price"], G["min_dollar_vol"]), ("10:00", 5, 10, 70.0, 0.6, 10.0, 1.0, 1e6))
        self.assertEqual((P["gap_min_pct"], P["min_price"], P["min_dollar_vol"]), (10.0, 1.0, 1e6))
        self.assertEqual((FC.clk(W["buy_start"]), FC.clk(W["buy_end"]), FC.clk(W["flat"])),
                         ("09:30ET(23:30KST)", "15:00ET(05:00KST)", "15:58ET(05:58KST)"))     # 12/09 사용자: 한국 22:30~05:00
        self.assertEqual((P["sig_start_et"], P["sig_end_et"], CFG["buy_start_kst"], CFG["buy_end_kst"]), ("09:31", "15:59", "22:30", "05:00"))
        Ws = FC.day_windows(pd.Timestamp("2027-06-01").date(), CFG)                 # 서머타임: 22:30 = 개장, 05:00 = 마감 -> 마감 2분 전
        self.assertEqual((FC.clk(Ws["buy_start"]), FC.clk(Ws["buy_end"])), ("09:30ET(22:30KST)", "15:58ET(04:58KST)"))
        We = FC.day_windows(pd.Timestamp("2026-11-27").date(), CFG)                  # 조기 폐장 13:00
        self.assertEqual((FC.clk(We["buy_end"]), FC.clk(We["flat"])), ("12:58ET(02:58KST)", "12:58ET(02:58KST)"))
        self.assertEqual((A["capital"], A["trade_usd"], A["max_positions"], A["max_entries_per_ticker"], A["day_stop_pct"],
                          A["loss_streak"], A["rest_min"]), (10000, 1000, 3, 3, 2.0, 3, 30))

    def test_live_config(self):
        """12/11 사용자: 실전 = A, 익절 +4 (bot.env ACCEPT_STRATEGY=VW · TP_PCT=4 · SL_PCT=6 · MAX_HOLD_MIN=60).
        12/12 사용자 '전에 Bull Flag 로' -> enabled false (실전 신호 안 냄, 모의 A 는 그대로). 다시 켜면 bot.env 도 VW 값으로"""
        L = CFG["live"]
        self.assertEqual((L["enabled"], L["strategy"], L["name"], L["tp_pct"], L["sl_pct"], L["hold_min"], VC.sigma_of(L, P),
                          L["filter"]), (False, "VW", "😊 반등 +4", 4.0, 6.0, 60, 2.5, {"min_sigma_pct": 2.0}))
        self.assertEqual(VL.QUEUE, os.path.join(FC.STATE_DIR, "fl_signal_queue.jsonl"))

    def test_name_shows_tp(self):
        """12/11 사용자 이름 (한눈에): 이모지 + 두 글자 + 익절 %. 익절을 바꾸면 이름 숫자도 같이 바꿔야 함
        (실전 봇 이름은 bot.env TP_PCT 로 자동 - toss/bot.py strat_name)"""
        import bf_core as BC
        bf = BC.load_config()["research"]
        for title, vs in [(CFG["title"], CFG["research"]["variants"]), (CFG["go"]["title"], CFG["go"]["variants"]),
                          (bf["title"], bf["variants"])]:
            if len(vs) == 1:                                           # 버전 하나: 제목 끝 숫자 = 익절 %
                self.assertTrue(title.endswith(f" +{vs[0]['tp_pct']:g}"), (title, vs))
            else:                                                      # 버전 여럿 (12/12~ 😊 반등): 제목엔 숫자 없고 버전 이름 = 익절 %
                self.assertFalse(title[-1].isdigit(), title)
                self.assertEqual([v["name"] for v in vs], [f"+{v['tp_pct']:g}" for v in vs])
        self.assertTrue(CFG["live"]["name"].endswith(f" +{CFG['live']['tp_pct']:g}"))
        self.assertEqual([CFG["title"], CFG["live"]["name"], CFG["go"]["title"], bf["title"]],
                         ["😊 반등", "😊 반등 +4", "🚀 급등 +3", "🚩 깃발 +5"])
        self.assertEqual([v["name"] for v in CFG["research"]["variants"]], ["+3", "+4"])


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
        self.assertEqual(self.sent[-1], "🧪 😊 반등 · AAA 매수 $2.00\n"          # 12/11 가독성: 제목 + 버전마다 한 줄
                                        "+6/-6: 익절 $2.12 (+6%) · 손절 $1.88 (-6%) · 최대 60분\n"
                                        "원안 +4/-7: 익절 $2.08 (+4%) · 손절 $1.86 (-7%) · 최대 60분\n"
                                        "σ 2% 이상만: 익절 $2.12 (+6%) · 손절 $1.88 (-6%) · 최대 60분")
        self.assertEqual(self.lines("sg.jsonl")[-1]["decide"]["④"], "VWAP -2.6σ (3σ 이상만)")   # 안 산 이유는 기록에
        self.sig("LOW", 3.00, "10:31", dist=3.4, sigma_pct=1.2)
        self.assertEqual(self.held("LOW"), ["①", "②", "④"])
        self.assertEqual(self.lines("sg.jsonl")[-1]["decide"]["③"], "σ 1.2% (2% 이상만)")

    def test_account_rules_per_variant(self):
        for tk, hh in (("A1", "10:30"), ("A2", "10:31"), ("A3", "10:32")):
            self.sig(tk, 2.0, hh)
        self.sig("A4", 2.0, "10:33", dist=3.5)                                     # 3종목 꽉 참 (④ 는 3σ 라 비어 있음)
        self.assertEqual(self.held("A4"), ["④"])
        self.assertEqual(self.lines("sg.jsonl")[-1]["decide"]["①"], "동시 3종목 보유 중")
        q = lambda tks, W: {tk: (1.88, "토스") for tk in tks}                       # ①③④ 손절가 $1.88 (② 는 $1.86 이라 그대로)
        self.R.tick(t_of("10:40"), W, q, force=True)
        self.assertIn("⏸ +6/-6 3연속 손실 - 뉴욕 11:10까지 쉼", self.sent[-1])        # 3 x -$66 = -$197 (아직 -2% 아님)
        self.assertIn("🧪 😊 반등 · A1 손절 🔴 -6.6% (+6/-6)", self.sent[-1])
        self.assertIn("+6/-6 누적 익절 0 · 손절 3 · 승률 0% · 합계 -19.7%", self.sent[-1])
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
        rows = [r for r in self.lines("tr.jsonl") if r["v"] == "①"]
        u = sum(r["ret"] for r in rows)
        r4 = [r for r in self.lines("tr.jsonl") if r["v"] == "④"][0]["ret"]
        self.assertTrue(s.startswith("🧪 😊 반등 · 11/30 결과\n신호 2건 (2종목) · 매수 2건\n"))
        self.assertIn(f"[+6/-6]\n오늘 익절 0 · 손절 0 · 시간 청산 1 · 마감 정리 1 · 승률 100% · 합계 {u:+.1f}%\n"
                      f"누적 익절 0 · 손절 0 · 시간 청산 1 · 마감 정리 1 · 승률 100% · 합계 {u:+.1f}% (11/30부터)", s)
        self.assertIn(f"[3σ]\n오늘 익절 0 · 손절 0 · 마감 정리 1 · 승률 100% · 합계 {r4:+.1f}%", s)
        self.assertEqual(self.R.open, [])

    def test_restart_restores_positions_and_keys(self):
        self.sig("AAA", 2.00, "10:30")
        R2 = self.make()
        R2.start_day(D0)
        self.assertEqual(len(R2.open), 3)
        self.assertEqual(R2.fired(), {"AAA|10:30"})


class RealConfig(Base):
    """실제 설정 A (12/12~ +3 · +4 두 버전, 둘 다 σ 2% 이상만): σ 2% 미만 신호는 알림 없이 기록만, 넘으면 매수 알림.
    +4 = 12/11 하루 실전이던 😊 반등 +4 (사용자 12/12 '전에 실전매매 반등으로 넣어줘')"""
    cfg = CFG

    def test_two_versions_plus3_plus4(self):
        self.sig("LOW", 2.00, "10:30", sigma_pct=1.5)
        self.assertEqual((self.R.open, self.sent), ([], []))
        self.assertEqual(self.lines("sg.jsonl")[-1]["decide"], {"③": "σ 1.5% (2% 이상만)", "+4": "σ 1.5% (2% 이상만)"})
        self.sig("HIGH", 2.00, "10:31", sigma_pct=3.0)
        self.assertEqual(self.held(), ["+4", "③"])                                 # 정렬 순서
        self.assertEqual(self.sent[-1], "🧪 😊 반등 · HIGH 매수 $2.00\n"
                                        "+3: 익절 $2.06 (+3%) · 손절 $1.88 (-6%) · 최대 60분\n"
                                        "+4: 익절 $2.08 (+4%) · 손절 $1.88 (-6%) · 최대 60분")
        self.assertEqual(self.R.describe(), "③ +3/-6 60분 · σ 2%↑, +4 +4/-6 60분 · σ 2%↑")
        self.R.tick(t_of("10:40"), W, lambda tks, W: {"HIGH": (2.07, "토스")}, force=True)     # +3 익절, +4 는 보유
        self.assertEqual(self.held(), ["+4"])
        r3 = self.lines("tr.jsonl")[0]["ret"]
        self.assertEqual(self.sent[-1], f"🧪 😊 반등 · HIGH 익절 🟢 {r3:+.1f}% (+3)\n"
                                        f"+3 누적 익절 1 · 손절 0 · 승률 100% · 합계 {r3:+.1f}%")
        self.R.day_end(W["flat"], W, lambda tks, W: {"HIGH": (2.05, "토스")})
        r4 = self.lines("tr.jsonl")[1]["ret"]
        self.assertEqual(self.sent[-1], "🧪 😊 반등 · 11/30 결과\n신호 2건 (2종목) · 매수 1건\n"
                                        "[+3]\n"
                                        f"오늘 익절 1 · 손절 0 · 승률 100% · 합계 {r3:+.1f}%\n"
                                        f"누적 익절 1 · 손절 0 · 승률 100% · 합계 {r3:+.1f}% (11/30부터)\n"
                                        "[+4]\n"
                                        f"오늘 익절 0 · 손절 0 · 마감 정리 1 · 승률 100% · 합계 {r4:+.1f}%\n"
                                        f"누적 익절 0 · 손절 0 · 마감 정리 1 · 승률 100% · 합계 {r4:+.1f}% (11/30부터)")

    def test_time_filter_rule_shared(self):
        """filter.before_et (지금 설정엔 없음): 모의 reject 와 백테스트 pick 이 같은 vw_core.filter_reason"""
        v5 = dict(CFG["research"]["variants"][0], id="⑤", filter={"min_sigma_pct": 2.0, "before_et": "12:00"})
        S = {2.5: [dict(sigma_pct=2.5, t=t_of(h)) for h in ("10:00", "11:59", "12:00", "14:30")] + [dict(sigma_pct=1.9, t=t_of("10:00"))]}
        self.assertEqual([f"{s['t']:%H:%M}" for s in VB.pick(S, v5, P)], ["10:00", "11:59"])
        self.assertEqual(self.R.reject(v5, dict(sigma_pct=2.5, bar="12:00")), "신호 봉 뉴욕 12:00 (12:00 전만)")
        self.assertIsNone(self.R.reject(v5, dict(sigma_pct=2.5, bar="11:59")))


def go_day(seed, going=True, p0=2.0, pm_hi=2.1, vol=60000.0):
    """프리마켓 (08:00~09:29) + 정규장 하루. going: 시가 직후 눌림 -> 저점 높이며 VWAP 위로 상승, 09:59 가 30분 고점·프리마켓 고가 위
    (5점) / 아니면 시가가 고점이고 계속 하락 (0점). 10:00 부터는 무작위 (익절·손절 둘 다 나오게)"""
    rng = np.random.default_rng(seed)
    pre_idx = pd.date_range(t_of("08:00"), t_of("09:29"), freq="1min")
    pre = [(p0 * 0.98, (pm_hi if i == 30 else p0 * 0.99), p0 * 0.97, p0 * 0.98, 3000.0) for i in range(len(pre_idx))]
    path = (list(np.linspace(p0, p0 * 0.97, 4)) + list(np.linspace(p0 * 0.975, p0 * 1.15, 26))) if going \
        else list(np.linspace(p0 * 0.995, p0 * 0.85, 30))
    rows, c = [], p0
    for x in path:
        o, c = c, x
        rows.append((o, max(o, c) * 1.002, min(o, c) * 0.998, c, vol))
    drift = 0.003 if seed % 2 else -0.003
    for _ in range(360):
        o = c
        c = o * (1 + drift + rng.normal(0, 0.004))
        rows.append((o, max(o, c) * 1.002, min(o, c) * 0.998, c, vol))
    reg = frame([tuple(round(v, 4) if j < 4 else v for j, v in enumerate(r)) for r in rows])
    return pd.concat([pd.DataFrame(pre, index=pre_idx, columns=reg.columns), reg])


class Go(unittest.TestCase):
    G = GC.go_cfg(CFG)

    def test_score_going_vs_dying(self):
        bars, pmh = GC.split_pre(go_day(1), W)
        self.assertAlmostEqual(pmh, 2.1)
        s = GC.score(bars, pmh, self.G, W)
        self.assertEqual((s["score"], s["checks"]), (5, [True] * 5))
        self.assertGreaterEqual(s["hi_min"], 10)
        self.assertGreaterEqual(s["above_pct"], 70)
        self.assertEqual(f"{s['t_last']:%H:%M}", "09:59")                          # 10:00 봉은 안 봄 (미래 데이터 없음)
        d = GC.score(*GC.split_pre(go_day(2, going=False), W), self.G, W)
        self.assertEqual((d["score"], d["hi_min"]), (0, 0.0))
        self.assertEqual(GC.passes(d, 20.0, self.G), "0점 (5점 이상만)")
        self.assertIsNone(GC.passes(s, 20.0, self.G))
        self.assertEqual(GC.passes(s, 8.0, self.G), "갭 +8% (10% 이상만)")
        self.assertEqual(GC.passes(None, 20.0, self.G), "10시 전 1분봉 부족")
        nopm = GC.score(GC.split_pre(go_day(1), W)[0], None, self.G, W)          # 프리마켓 없으면 5번 체크 실패
        self.assertEqual((nopm["score"], nopm["checks"][4]), (4, False))
        txt = GC.check_text(s)
        self.assertEqual(len(txt), 5)
        self.assertTrue(txt[0].startswith("✅ 시가 뒤 고점 (29분째)"))
        self.assertIn("✅ 프리마켓 고가 돌파 (+", txt[4])

    def test_score_ignores_bars_after_check(self):
        full = go_day(1)
        bars, pmh = GC.split_pre(full, W)
        a = GC.score(bars, pmh, self.G, W)
        b = GC.score(bars[bars.index < t_of("10:00")], pmh, self.G, W)
        self.assertEqual({k: a[k] for k in ("score", "hi_min", "above_pct", "range_pos")},
                         {k: b[k] for k in ("score", "hi_min", "above_pct", "range_pos")})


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

    def live(self, pb, go=None, cfg=CFG4):
        VL._pb = lambda: pb
        L = VL.VWLive(cfg)
        L.toss, L.paper, L.go, L.log = NoToss(), self.R, go, (lambda m: None)    # go: B (없으면 끔 - 실제 state 파일 안 건드림)
        L.queue = os.path.join(self.tmp, "q.jsonl")                              # 실전 신호 파일 대신 (실제 파일 안 건드림)
        self.R.tick_sec = 0
        if go:
            go.tick_sec = 0
        return L

    def replay(self, L, pb, until=None, start=None):
        m = start or W["open"] + FC.MIN
        end = until or W["flat"]
        while m <= end:
            now = m + pd.Timedelta(seconds=6)
            pb.now = now
            if now >= W["flat"]:
                for x in L.papers():
                    x.day_end(now, W, L.quote)
                break
            L.minute(now, W)
            for x in L.papers():
                x.tick(now, W, L.quote, force=True)
            m += FC.MIN

    def replay_vs_backtest(self, variants, trades="tr.jsonl"):
        """무작위 8종목 하루를 실시간처럼 돌린 모의 거래 = 백테스트 거래 (버전마다). 버전별 백테스트 거래 반환"""
        full = {f"T{s}": walk_day(s, p0=2.0 + s % 5) for s in range(1, 9)}
        pb = ReplayPB(full)
        L = self.live(pb)
        L.cands = {tk: dict(gap=20.0, pc=1.0) for tk in full}
        self.replay(L, pb)
        X = [dict(day=D0, tk=tk, D=VC.day_arrays(FC.regular_1m(df, W)), W=W, gap=20.0) for tk, df in full.items()]
        S = {k: VB.signals(X, CFG, k) for k in (2.5, 3.0)}
        live, out = self.lines(trades), {}
        for v in variants:
            bt = VB.run(VB.pick(S, v, P), v, CFG)
            lv = sorted((r for r in live if r["v"] == v["id"]), key=lambda r: (r["t_in"], r["tk"]))
            self.assertEqual([(r["tk"], f"{r['t_in']:%H:%M}", r["why"]) for r in bt],
                             [(r["tk"], f"{pd.Timestamp(r['t_in']).tz_convert(FC.ET_S):%H:%M}", r["why"]) for r in lv], v["id"])
            for a, b in zip(bt, lv):
                self.assertAlmostEqual(a["ret"], b["ret"], places=2)
            out[v["id"]] = bt
        return out

    def make_go(self):
        g = VL.GoPaper(CFG, log=lambda m: None, state_file=os.path.join(self.tmp, "gst.json"),
                       trades_file=os.path.join(self.tmp, "gtr.jsonl"), signals_file=os.path.join(self.tmp, "gsg.jsonl"),
                       sender=self.sent.append)
        g.start_day(D0)
        return g

    def test_go_replay_matches_backtest(self):
        """B: 가는 차트 5종목 (5점) + 죽는 차트 2종목 하루를 실시간처럼 -> 10:00 에 거래대금 큰 3종목만 가상 매수 (동시 3),
        청산까지 백테스트 (go_backtest.entry + vw_backtest.run) 와 같음"""
        full = {f"G{s}": go_day(s, vol=60000.0 + s * 1000) for s in range(1, 6)}
        full.update({f"D{s}": go_day(s, going=False) for s in (1, 2)})
        pb = ReplayPB(full)
        go = self.make_go()
        L = self.live(pb, go)
        L.cands = {tk: dict(gap=20.0, pc=1.0) for tk in full}
        self.replay(L, pb)
        G, v = go.G, CFG["go"]["variants"][0]
        X = [GB.entry(D0, tk, *GC.split_pre(df, W), 20.0, W, G) for tk, df in full.items()]
        self.assertEqual(sorted(x["tk"] for x in GB.signals(X, G)), ["G1", "G2", "G3", "G4", "G5"])
        bt = VB.run(GB.signals(X, G), v, CFG)
        self.assertEqual([r["tk"] for r in bt], ["G5", "G4", "G3"])               # 거래대금 큰 순서 3개 (동시 3종목)
        lv = sorted(self.lines("gtr.jsonl"), key=lambda r: (r["t_in"], r["t_out"]))
        key = lambda r: (r["tk"], f"{pd.Timestamp(r['t_in']).tz_convert(FC.ET_S):%H:%M}", r["why"])
        self.assertEqual(sorted(map(key, bt)), sorted(map(key, lv)))
        for a in bt:
            b = next(r for r in lv if r["tk"] == a["tk"])
            self.assertAlmostEqual(a["ret"], b["ret"], places=2)
        self.assertTrue({"tp", "sl"} <= {r["why"] for r in bt}, [r["why"] for r in bt])
        dec = {r["tk"]: r["decide"]["B"] for r in self.lines("gsg.jsonl")}
        self.assertEqual(dec, {"G5": "매수", "G4": "매수", "G3": "매수", "G2": "동시 3종목 보유 중", "G1": "동시 3종목 보유 중"})
        buy = next(m for m in self.sent if m.startswith("🧪 🚀 급등 +3 · G5 매수 $"))
        g5 = next(r for r in lv if r["tk"] == "G5")
        tp, sl = VC.levels(g5["E"], v)
        self.assertEqual(buy.splitlines()[1], f"익절 {VL.money(tp)} (+3%) · 손절 {VL.money(sl)} (-6%)")
        self.assertEqual(len(buy.splitlines()), 2)                                   # 12/11 가독성: 두 줄 (5개 체크는 로그에)
        self.assertTrue(any(m.startswith("🧪 🚀 급등 +3 · ") and " 익절 🟢 +" in m for m in self.sent))
        end = next(m for m in self.sent if m.startswith("🧪 🚀 급등 +3 · 11/30 결과"))
        n = collections.Counter(r["why"] for r in lv)
        w = sum(r["ret"] > 0 for r in lv)
        tail = (f"익절 {n['tp']} · 손절 {n['sl']}" + (f" · 마감 정리 {n['flat']}" if n["flat"] else "")
                + f" · 승률 {w / 3 * 100:.0f}% · 합계 {sum(r['ret'] for r in lv):+.1f}%")
        self.assertEqual(end, "🧪 🚀 급등 +3 · 11/30 결과\n10시 점검: 감시 7종목 · 5점 5 0점 2 · 매수 조건 맞음 5\n"
                              f"오늘 {tail}\n누적 {tail} (11/30부터)")
        self.assertTrue(any(m.startswith("🧪 😊 반등 · 11/30 결과") for m in self.sent))   # A 요약도 따로

    def test_ticker_without_data_does_not_stop_minute(self):
        """12/08 09:50~09:59 재현: 감시 종목 중 1분봉이 아직 없는 종목 (빈 표) 이 있어도 A 신호·B 10시 점검이 그대로 돎"""
        full = {"T3": walk_day(3)}
        first = VB.signals([dict(day=D0, tk="T3", D=VC.day_arrays(full["T3"]), W=W, gap=20.0)], CFG, 2.5)[0]["t"]
        pb = ReplayPB(full)
        go = self.make_go()
        L = self.live(pb, go)
        L.cands = {"T3": dict(gap=20.0, pc=1.0), "NONE": dict(gap=20.0, pc=1.0)}
        self.replay(L, pb, until=max(first, t_of("10:00")) + pd.Timedelta(minutes=2))
        self.assertTrue(any(p["tk"] == "T3" for p in self.R.open) or self.lines("tr.jsonl"))
        self.assertTrue(go.note.startswith("10시 점검: 감시 2종목"), go.note)

    def test_go_late_start_skips(self):
        """10:01:30 넘어 시작 (재시작 등) 이면 그날 B 는 안 삼"""
        full = {"G1": go_day(1)}
        pb = ReplayPB(full)
        go = self.make_go()
        L = self.live(pb, go)
        L.cands = {"G1": dict(gap=20.0, pc=1.0)}
        self.replay(L, pb, start=t_of("10:02"), until=t_of("10:05"))
        self.assertEqual(go.open, [])
        self.assertTrue(go.note.startswith("10시 점검 못 함 (뉴욕 10:02"))

    def test_replay_matches_backtest_all_variants(self):
        bt = self.replay_vs_backtest(FOUR)
        live = self.lines("tr.jsonl")
        whys = {r["why"] for rows in bt.values() for r in rows}
        self.assertGreaterEqual(len([r for r in live if r["v"] == "①"]), 8)
        self.assertTrue({"tp", "sl", "time"} <= whys, whys)
        blocked = [d for r in self.lines("sg.jsonl") for d in r["decide"].values() if d != "매수"]
        self.assertTrue(any("보유 중" in d or "쉼" in d or "다 씀" in d for d in blocked), blocked)

    def test_live_queue_matches_backtest_signals(self):
        """실전 A (12/11~): 하루를 실시간처럼 -> 실전 신호 파일 = 백테스트 신호 (2.5σ · σ 2% 이상) 전부, 신호 봉 끝나고 6초.
        모의 계좌 규칙 (동시 3·종목당 3번·연패 쉼) 과 무관 (실전 계좌 규칙은 bot.py·monitor.py)"""
        full = {f"T{s}": walk_day(s, p0=2.0 + s % 5) for s in range(1, 9)}
        pb = ReplayPB(full)
        L = self.live(pb)
        L.cands = {tk: dict(gap=20.0, pc=1.6) for tk in full}
        self.replay(L, pb)
        X = [dict(day=D0, tk=tk, D=VC.day_arrays(FC.regular_1m(df, W)), W=W, gap=20.0) for tk, df in full.items()]
        bt = VB.pick({2.5: VB.signals(X, CFG, 2.5)}, CFG["live"], P)
        q = self.lines("q.jsonl")
        self.assertGreaterEqual(len(bt), 5)
        self.assertEqual(sorted((s["tk"], VC.bar_et(s["t"])) for s in bt), sorted((r["tk"], r["bar"]) for r in q))
        for r in q:
            px = r["px"]
            self.assertEqual((r["strategy"], r["tp_pct"], r["sl_pct"], r["hold_min"], r["block"]), ("VW", 4.0, 6.0, 60.0, None))
            self.assertEqual((r["TP"], r["SL"], r["chg"]), (FC.round_near(px * 1.04), FC.round_near(px * 0.94), round((px / 1.6 - 1) * 100, 2)))
            self.assertGreaterEqual(r["sigma_pct"], 2.0)
            self.assertGreaterEqual(r["dist_sigma"], 2.5)
            bar_end = FC.at(D0, r["bar"]) + FC.MIN
            self.assertEqual(pd.Timestamp(r["t_detect"]) - bar_end, pd.Timedelta(seconds=6))
        dec = [x for x in self.lines("sg.jsonl") if x["decide"].get("③") not in ("매수", None) and "σ" not in x["decide"]["③"]]
        self.assertTrue(dec, "모의 ③ 이 계좌 규칙으로 안 산 신호가 있어야 (실전은 그래도 나감)")
        self.assertTrue({(x["tk"], x["bar"]) for x in dec} <= {(r["tk"], r["bar"]) for r in q})

    def test_live_signal_filter_check_and_off(self):
        pb = ReplayPB({})
        L = self.live(pb)
        L.cands = {"AAA": dict(gap=25.0, pc=1.6)}
        s = lambda sp, dist=2.6: dict(tk="AAA", px=2.0, t=t_of("10:29"), key="AAA|10:29", gap=25.0, vwap=2.14, sigma=2.0 * sp / 100,
                                      sigma_pct=sp, lower=2.01, dist_sigma=dist, dollar_m=12.3, bar_open=1.98, bar_close=2.0)
        now = t_of("10:30") + pd.Timedelta(seconds=6)
        self.assertIsNone(L.live_signal(s(1.5), now, "토스"))                     # σ 2% 미만
        self.assertIsNone(L.live_signal(s(2.5, dist=2.4), now, "토스"))           # 2.5σ 안 됨
        self.assertEqual(self.lines("q.jsonl"), [])
        r = L.live_signal(s(2.5), now, "토스")
        self.assertEqual((r["strategy"], r["tk"], r["px"], r["TP"], r["SL"], r["tp_pct"], r["sl_pct"], r["hold_min"], r["chg"], r["bar"],
                          r["t_detect"], r["block"]), ("VW", "AAA", 2.0, 2.08, 1.88, 4.0, 6.0, 60.0, 25.0, "10:29", FC.iso(now), None))
        self.assertEqual(self.lines("q.jsonl"), [r])
        L.check = True                                                             # --check: 신호 파일에 안 씀
        self.assertIsNotNone(L.live_signal(s(3.0), now, "토스"))
        self.assertEqual(len(self.lines("q.jsonl")), 1)
        off = self.live(pb, cfg=dict(CFG4, live=dict(CFG["live"], enabled=False)))
        self.assertIsNone(off.live)
        self.assertIsNone(off.live_signal(s(3.0), now, "토스"))
        self.assertEqual(len(self.lines("q.jsonl")), 1)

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
