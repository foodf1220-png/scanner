# -*- coding: utf-8 -*-
"""연구판 모의(bf_research) 시험 (python test_research.py) - 가짜 시세·가짜 시각, 텔레그램 대신 목록에 저장
설정: bf_config.json research = 3버전 (① 전체 ② 과열 제외 ③ 시장 상승), 모두 전 가격대 $0.5~20, +3/-4, 재진입 포함"""
import json
import os
import shutil
import tempfile
import unittest

import pandas as pd

import bf_core as BC
import fl_core as FC
from bf_research import Research

CFG = BC.load_config()
D = "2026-11-30"
W = FC.day_windows(D, CFG)


def at(hhmm):
    return FC.at(D, hhmm)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sent = []
        self.px = {}
        self.R = self.make()
        self.R.start_day(D)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self):
        return Research(CFG, log=lambda m: None, state_file=os.path.join(self.tmp, "st.json"),
                        trades_file=os.path.join(self.tmp, "tr.jsonl"), signals_file=os.path.join(self.tmp, "sg.jsonl"),
                        sender=self.sent.append)

    def quote(self, tks, W):
        return {tk: (self.px[tk], "토스") for tk in tks if tk in self.px}

    def sig(self, tk, px, hhmm, strategy="BF", chg=20.0, qqq=0.3, dollar_m=1.5):
        rec = dict(tk=tk, px=px, t=FC.iso(at(hhmm)), px_src="토스", strategy=strategy, chg=chg, qqq=qqq, dollar_m=dollar_m,
                   rvol=5.0, pole_pct=8.0, retr=30.0, pb_bars=2, vwap_ext=3.0, mins=30.0)
        self.R.on_signal(rec, at(hhmm))

    def tick(self, hhmm):
        self.R.tick(at(hhmm), W, self.quote, force=True)

    def lines(self, name):
        p = os.path.join(self.tmp, name)
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def held(self, tk=None):
        return sorted(p["v"] for p in self.R.open if tk is None or p["tk"] == tk)


class Setup(unittest.TestCase):
    def test_config_three_variants_all_prices(self):
        v = CFG["research"]["variants"]
        self.assertEqual([(x["id"], x["name"], x["tp_pct"], x["sl_pct"]) for x in v],
                         [("①", "전체", 3.0, 4.0), ("②", "과열 제외", 3.0, 4.0), ("③", "시장 상승", 3.0, 4.0)])
        self.assertFalse(any((x.get("filter") or {}).get("price_ranges") for x in v))
        self.assertEqual(CFG["research"]["price_ranges"], [[0.5, 20.0]])


class Filters(Base):
    def test_all_variants_buy_good_signal(self):
        self.sig("KYNB", 2.00, "10:00", chg=20, qqq=0.3)
        self.assertEqual(self.held(), ["①", "②", "③"])

    def test_alert_shows_reasons_and_features(self):
        self.sig("MIDP", 5.00, "10:12", strategy="BF_RESEARCH", chg=55, qqq=-0.2, dollar_m=3.2)
        m = self.sent[-1]
        self.assertTrue(m.startswith("🧪 연구 신호 · MIDP $5.00 (토스) · 오늘 1번째 · 실전 범위 밖"))
        self.assertIn("상승률 +55% · 뉴욕 10:12 · QQQ -0.20% · 거래대금 $3.2M", m)
        self.assertIn("① 전체  매수 $5.00 → 익절 $5.16 / 손절 $4.80", m)   # $5~10 슬리피지 0.1% -> $5.005
        self.assertNotIn("가격대 밖", m)
        self.assertIn("② 과열 제외  - 상승률 +55% (15~40%만)", m)
        self.assertIn("③ 시장 상승  - QQQ -0.20% (하락)", m)
        self.assertTrue(m.splitlines()[-1].startswith("📊 전체 누적: 아직 끝난 거래 없음"))
        self.assertEqual(self.held(), ["①"])

    def test_time_filter(self):
        self.sig("LATE", 2.00, "13:00", chg=20, qqq=0.3)
        self.assertIn("② 과열 제외  - 시간 밖 (뉴욕 13:00, 09:30~12:30만)", self.sent[-1])
        self.assertEqual(self.held(), ["①", "③"])

    def test_qqq_unknown_skips_market_variant(self):
        self.sig("NOQ", 2.00, "10:00", qqq=None)
        self.assertIn("③ 시장 상승  - QQQ 확인 불가", self.sent[-1])
        self.assertNotIn("③", self.held())

    def test_chg_edges_inclusive(self):
        self.sig("E15", 2.00, "10:00", chg=15.0)
        self.sig("E40", 2.00, "10:01", chg=40.0)
        self.sig("E41", 2.00, "10:02", chg=40.5)
        self.assertIn("②", self.held("E15"))
        self.assertIn("②", self.held("E40"))
        self.assertNotIn("②", self.held("E41"))

    def test_signals_file_records_features_and_decisions(self):
        self.sig("MIDP", 5.00, "10:12", strategy="BF_RESEARCH", chg=55, qqq=-0.2)
        s = self.lines("sg.jsonl")[0]
        self.assertEqual((s["tk"], s["price"], s["chg"], s["qqq"], s["et"], s["live"], s["nth"]),
                         ("MIDP", 5.0, 55.0, -0.2, "10:12", False, 1))
        self.assertEqual(s["decide"]["①"], "매수")
        self.assertTrue(s["decide"]["②"].startswith("상승률 +55%"))


class Flow(Base):
    def test_entry_price_and_levels(self):
        self.sig("KYNB", 2.00, "10:00")
        p = next(p for p in self.R.open if p["v"] == "①")
        self.assertAlmostEqual(p["E"], 2.00 * 1.002)
        self.assertAlmostEqual(p["TP"], FC.round_near(2.004 * 1.03))
        self.assertAlmostEqual(p["SL"], FC.round_near(2.004 * 0.96))

    def test_tp_hit_closes_all_variants_with_fee_math_and_feat(self):
        self.sig("KYNB", 2.00, "10:00")
        self.px["KYNB"] = 2.07
        self.tick("10:05")
        t = self.lines("tr.jsonl")
        self.assertEqual(sorted((x["v"], x["why"]) for x in t), [("①", "tp"), ("②", "tp"), ("③", "tp")])
        X = 2.06 * (1 - 0.002)
        self.assertAlmostEqual(t[0]["ret"], round(((X * 0.999) / (2.004 * 1.001) - 1) * 100, 3), places=3)
        self.assertEqual(t[0]["feat"]["chg"], 20.0)
        self.assertIn("🟢 ① 전체 익절 · KYNB", self.sent[-1])

    def test_reentry_after_exit_and_not_while_holding(self):
        self.sig("KYNB", 2.00, "10:00")
        n = len(self.sent)
        self.sig("KYNB", 2.02, "10:03")                                # 3버전 모두 보유 중 -> 안 삼, 알림 없음
        self.assertEqual(len(self.sent), n)
        self.px["KYNB"] = 2.07
        self.tick("10:05")
        self.sig("KYNB", 2.10, "10:20")
        m = self.sent[-1]
        self.assertIn("오늘 3번째 (재진입)", m)
        self.assertEqual(self.held(), ["①", "②", "③"])
        r = [x for x in self.lines("tr.jsonl") if x["v"] == "①"][0]["ret"]
        self.assertIn(f"① 전체  수익률 {r:+.2f}% · 승률 100% (1승 0패)", m)
        self.assertTrue(m.splitlines()[-1].startswith("③ 시장 상승  수익률"))

    def test_no_time_exit_when_max_hold_off(self):
        self.assertEqual(CFG["max_hold_min"], 0)                       # 실전·모의 모두 시간 청산 없음 (12/03~)
        self.sig("BBB", 12.0, "11:00")
        self.px["BBB"] = 12.05
        self.tick("13:30")                                             # 2시간 반 지나도 그대로 보유
        self.assertEqual(len(self.R.open), 3)
        self.assertEqual(self.lines("tr.jsonl"), [])

    def test_stop_and_time_exit(self):
        self.R = Research(dict(CFG, max_hold_min=60), log=lambda m: None, state_file=os.path.join(self.tmp, "st2.json"),
                          trades_file=os.path.join(self.tmp, "tr.jsonl"), signals_file=os.path.join(self.tmp, "sg.jsonl"),
                          sender=self.sent.append)
        self.R.start_day(D)
        self.sig("AAA", 3.00, "10:00")
        self.px["AAA"] = 2.87
        self.tick("10:10")
        self.assertEqual({x["why"] for x in self.lines("tr.jsonl")}, {"sl"})
        self.sig("BBB", 12.0, "11:00")
        self.px["BBB"] = 12.05
        self.tick("11:30")
        self.assertEqual(len(self.R.open), 3)
        self.tick("12:00")
        self.assertEqual(sum(x["why"] == "time" for x in self.lines("tr.jsonl")), 3)

    def test_day_end_summary(self):
        self.sig("KYNB", 2.00, "10:00")
        self.sig("CHEAP", 0.80, "10:01", strategy="BF_RESEARCH")
        self.sig("MID", 6.00, "10:02", strategy="BF_RESEARCH", chg=60)
        self.px.update(KYNB=2.07, CHEAP=0.70, MID=6.01)
        self.tick("10:05")
        self.R.day_end(W["flat"], W, self.quote)
        s = self.sent[-1]
        self.assertTrue(s.startswith("🧪 연구판 모의 결과 · 2026-11-30"))
        self.assertIn("신호 3건 (실전 범위 1 · 범위 밖 2)", s)
        self.assertIn("① 전체 (+3/-4)\n   오늘 3건 1승 2패", s)
        self.assertIn("② 과열 제외 (+3/-4)\n   오늘 2건 1승 1패", s)
        self.assertNotIn("가격대별", s)

    def test_restart_restores_open_positions(self):
        self.sig("KYNB", 2.00, "10:00")
        R2 = self.make()
        R2.start_day(D)
        self.assertEqual(len(R2.open), 3)
        self.assertEqual(R2.open[0]["feat"]["chg"], 20.0)
        R3 = self.make()
        R3.start_day("2026-12-01")
        self.assertEqual(R3.open, [])

    def test_missing_price_keeps_position(self):
        self.sig("KYNB", 2.00, "10:00")
        self.tick("10:05")
        self.assertEqual(len(self.R.open), 3)


class FakeToss:
    def __init__(self, prices):
        self.prices, self.enabled, self.calls = prices, True, []

    def available(self):
        return True

    def price(self, tk):
        self.calls.append(tk)
        return self.prices[tk]


class LiveHook(unittest.TestCase):
    def setUp(self):
        import bf_live as BL
        self.BL = BL
        self.tmp = tempfile.mkdtemp()
        BL.QUEUE = os.path.join(self.tmp, "q.jsonl")
        self.bot = BL.BFLive(CFG)
        self.bot.c = dict(self.bot.c, entry_mode="touch")             # 이 시험들은 '넘는 순간 매수' 기준 (종가 확인은 test_bf_live.py)
        self.sent, self.got = [], []
        self.bot.research = Research(CFG, log=lambda m: None, state_file=os.path.join(self.tmp, "st.json"),
                                     trades_file=os.path.join(self.tmp, "tr.jsonl"),
                                     signals_file=os.path.join(self.tmp, "sg.jsonl"), sender=self.sent.append)
        self.bot.research.start_day(D)
        orig = self.bot.research.on_signal
        self.bot.research.on_signal = lambda rec, now: (self.got.append(rec), orig(rec, now))
        self.bot.qqq_ret = lambda now, W: 0.5

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def queue(self):
        with open(self.BL.QUEUE, encoding="utf-8") as f:
            return {x["tk"]: x for x in map(json.loads, f)}

    @staticmethod
    def R(T, k, chg=20.0):
        return dict(trigger=T, ema=T * 0.99, vwap=T * 0.97, key=k, pb_low=T * 0.95, start=T * 0.9, high=T * 1.02,
                    retr=30.0, pb=[1, 2], chg=chg, rvol=5.0, dollar=2.5e6)

    def test_hot_routes_live_and_research_only(self):
        bot = self.bot
        bot.toss = FakeToss({"LIVE": 2.005, "OUT": 5.01, "TEN": 12.03, "CHASE": 0.81})
        bot.ready = {"LIVE": self.R(2.0, "a"), "OUT": self.R(5.0, "b"), "TEN": self.R(12.0, "c"), "CHASE": self.R(0.80, "d")}
        bot.loop_n = 1
        bot.hot(at("10:00:30"), W)
        q = self.queue()
        self.assertEqual((q["LIVE"]["strategy"], q["TEN"]["strategy"], q["OUT"]["strategy"]), ("BF", "BF", "BF_RESEARCH"))
        self.assertNotIn("CHASE", q)
        held = lambda tk: sorted(p["v"] for p in bot.research.open if p["tk"] == tk)
        self.assertEqual(held("LIVE"), ["①", "②", "③"])
        self.assertEqual(held("OUT"), ["①", "②", "③"])                # 가격으로 나누지 않음 ($5 도 삼)

    def test_features_passed_to_research_not_to_live_queue(self):
        self.bot.emit("KYNB", self.R(2.0, "k"), 2.005, at("10:00:30"), src="토스", W=W)
        r = self.got[-1]
        self.assertEqual((r["qqq"], r["dollar_m"], r["mins"]), (0.5, 2.5, 30.5))
        self.assertAlmostEqual(r["vwap_ext"], round((2.005 / 1.94 - 1) * 100, 2))
        self.assertNotIn("qqq", self.queue()["KYNB"])                  # 실전 신호 파일에는 연구용 값 없음 (지연 없음)

    def test_research_only_quoted_every_other_loop(self):
        bot = self.bot
        bot.toss = FakeToss({"LIVE": 1.99, "OUT": 4.99})
        bot.ready = {"LIVE": self.R(2.0, "a"), "OUT": self.R(5.0, "b")}
        bot.loop_n = 0
        bot.hot(at("10:00:30"), W)
        self.assertEqual(bot.toss.calls, ["LIVE"])
        bot.hot(at("10:00:32"), W)
        self.assertEqual(bot.toss.calls, ["LIVE", "LIVE", "OUT"])

    def test_paper_signal_not_researched(self):
        self.bot.emit("PPR", self.R(12.0, "p"), 12.0, at("10:01"), paper=True, src="토스")
        self.assertEqual(self.bot.research.open, [])


class QQQ(unittest.TestCase):
    def setUp(self):
        import bf_live as BL
        self.BL = BL
        self.bot = BL.BFLive(CFG)

    def fake(self, upto):
        idx = pd.date_range(W["open"], upto, freq="min")
        close = [100 + (1.0 if t < W["open"] + pd.Timedelta(minutes=30) else -1.0) for t in idx]
        close[0] = 100.2
        df = pd.DataFrame(dict(Open=[100.0] + close[:-1], High=close, Low=close, Close=close, Volume=[1000] * len(idx)), index=idx)

        class P:
            @staticmethod
            def download(tks, **kw):
                return {"QQQ": df}
        return P

    def test_before_10_uses_open_to_now(self):
        self.BL._pb = lambda: self.fake(at("09:45"))
        self.assertAlmostEqual(self.bot.qqq_ret(at("09:46"), W), 1.0)

    def test_after_10_uses_first_30_minutes(self):
        self.BL._pb = lambda: self.fake(at("10:30"))
        self.assertAlmostEqual(self.bot.qqq_ret(at("10:31"), W), 1.0)     # 09:59 종가 101 (지금 99 아님)

    def test_failure_returns_none(self):
        class Bad:
            @staticmethod
            def download(tks, **kw):
                raise RuntimeError("x")
        self.BL._pb = lambda: Bad
        self.bot.log = lambda m: None
        self.assertIsNone(self.bot.qqq_ret(at("10:31"), W))


if __name__ == "__main__":
    unittest.main(verbosity=1)
