# -*- coding: utf-8 -*-
"""연구판 모의(bf_research) 시험 (python test_research.py) - 가짜 시세·가짜 시각, 텔레그램 대신 목록에 저장
Bull Flag 연구판은 2026-12-04 끔 (bf_config research.enabled false, 모의는 C자리 cz_live 로 교체).
Research 클래스는 C자리 모의(cz_live.CZPaper)가 가상 청산·기록·누적에 그대로 쓰고, bf_live 연결부도 코드에 남아 있어서
마지막 설정(OLD_RESEARCH: 4버전 ① 실전 기준 ② 깃대 12% 미만 ③ 02:30까지 ④ 깃대+시간, 모두 +5/-5, $0.5~20)을 직접 넣어 시험"""
import json
import os
import shutil
import tempfile
import unittest

import pandas as pd

import bf_core as BC
import fl_core as FC
from bf_research import Research

OLD_RESEARCH = {
    "enabled": True, "fee_pct": 0.1, "tick_sec": 4, "price_ranges": [[0.5, 20.0]],
    "variants": [
        {"id": "①", "name": "실전 기준", "tp_pct": 5.0, "sl_pct": 5.0, "filter": {}},
        {"id": "②", "name": "깃대 12% 미만", "tp_pct": 5.0, "sl_pct": 5.0, "filter": {"pole_max_pct": 12.0}},
        {"id": "③", "name": "02:30까지", "tp_pct": 5.0, "sl_pct": 5.0, "filter": {"et_start": "09:30", "et_end": "12:30"}},
        {"id": "④", "name": "깃대+시간", "tp_pct": 5.0, "sl_pct": 5.0,
         "filter": {"pole_max_pct": 12.0, "et_start": "09:30", "et_end": "12:30"}},
    ],
}
CFG = dict(BC.load_config(), research=OLD_RESEARCH)
D = "2026-11-30"
W = FC.day_windows(D, CFG)
ALL = ["①", "②", "③", "④"]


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

    def make(self, cfg=CFG, state="st.json"):
        return Research(cfg, log=lambda m: None, state_file=os.path.join(self.tmp, state),
                        trades_file=os.path.join(self.tmp, "tr.jsonl"), signals_file=os.path.join(self.tmp, "sg.jsonl"),
                        sender=self.sent.append)

    def quote(self, tks, W):
        return {tk: (self.px[tk], "토스") for tk in tks if tk in self.px}

    def sig(self, tk, px, hhmm, strategy="BF", chg=20.0, qqq=0.3, dollar_m=1.5, pole=8.0):
        rec = dict(tk=tk, px=px, t=FC.iso(at(hhmm)), px_src="토스", strategy=strategy, chg=chg, qqq=qqq, dollar_m=dollar_m,
                   rvol=5.0, pole_pct=pole, retr=30.0, pb_bars=2, vwap_ext=3.0, mins=30.0)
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
    def test_config_four_variants_same_as_live_exits(self):
        v = CFG["research"]["variants"]
        self.assertEqual([(x["id"], x["name"], x["tp_pct"], x["sl_pct"]) for x in v],
                         [("①", "실전 기준", 5.0, 5.0), ("②", "깃대 12% 미만", 5.0, 5.0), ("③", "02:30까지", 5.0, 5.0),
                          ("④", "깃대+시간", 5.0, 5.0)])
        self.assertEqual((v[1]["filter"], v[3]["filter"]["pole_max_pct"]), ({"pole_max_pct": 12.0}, 12.0))
        self.assertEqual((v[0]["tp_pct"], v[0]["sl_pct"]), (CFG["tp_pct"], CFG["sl_pct"]))      # 실전과 같은 익절·손절
        self.assertEqual(v[0]["filter"], {})
        self.assertFalse(any((x.get("filter") or {}).get("price_ranges") or (x.get("filter") or {}).get("qqq_up") for x in v))
        self.assertEqual(CFG["research"]["price_ranges"], [[0.5, 20.0]])
        self.assertEqual(CFG["max_hold_min"], 0)


class Filters(Base):
    def test_all_variants_buy_good_signal(self):
        self.sig("KYNB", 2.00, "10:00", chg=20)
        self.assertEqual(self.held(), ALL)

    def test_alert_shows_reasons_and_features(self):
        self.sig("MIDP", 5.00, "10:12", strategy="BF_RESEARCH", chg=55, qqq=-0.2, dollar_m=3.2, pole=15.0)
        m = self.sent[-1]
        self.assertTrue(m.startswith("🧪 연구 신호 · MIDP $5.00 (토스) · 오늘 1번째 · 실전 범위 밖"))
        self.assertIn("상승률 +55% · 뉴욕 10:12 · QQQ -0.20% · 거래대금 $3.2M", m)
        self.assertIn("① 실전 기준  매수 $5.00 → 익절 $5.26 / 손절 $4.75", m)   # $5~10 슬리피지 0.1% -> $5.005
        self.assertIn("② 깃대 12% 미만  - 깃대 +15% (12% 미만만)", m)
        self.assertIn("③ 02:30까지  매수", m)
        self.assertIn("④ 깃대+시간  - 깃대 +15% (12% 미만만)", m)
        self.assertNotIn("QQQ 확인", m)
        self.assertTrue(m.splitlines()[-1].startswith("📊 전체 누적: 아직 끝난 거래 없음"))
        self.assertEqual(self.held(), ["①", "③"])

    def test_time_filter(self):
        self.sig("LATE", 2.00, "13:00", chg=20)
        self.assertIn("③ 02:30까지  - 시간 밖 (뉴욕 13:00, 09:30~12:30만)", self.sent[-1])
        self.assertEqual(self.held(), ["①", "②"])

    def test_qqq_not_used(self):
        self.sig("NOQ", 2.00, "10:00", qqq=None)
        self.sig("DNQ", 2.10, "10:01", qqq=-1.0)
        self.assertEqual(self.held("NOQ"), ALL)
        self.assertEqual(self.held("DNQ"), ALL)

    def test_pole_edges(self):
        self.sig("P11", 2.00, "10:00", pole=11.9)
        self.sig("P12", 2.00, "10:01", pole=12.0)
        self.sig("PNA", 2.00, "10:02", pole=None)
        self.assertEqual(self.held("P11"), ALL)
        self.assertEqual(self.held("P12"), ["①", "③"])
        self.assertEqual(self.held("PNA"), ["①", "③"])
        self.assertIn("② 깃대 12% 미만  - 깃대 확인 불가", self.sent[-1])
        self.sig("HOT", 2.00, "10:03", chg=90.0)                        # 상승률은 이제 안 봄
        self.assertEqual(self.held("HOT"), ALL)

    def test_signals_file_records_features_and_decisions(self):
        self.sig("MIDP", 5.00, "10:12", strategy="BF_RESEARCH", chg=55, qqq=-0.2, pole=15.0)
        s = self.lines("sg.jsonl")[0]
        self.assertEqual((s["tk"], s["price"], s["chg"], s["qqq"], s["et"], s["live"], s["nth"]),
                         ("MIDP", 5.0, 55.0, -0.2, "10:12", False, 1))
        self.assertEqual((s["decide"]["①"], s["decide"]["③"]), ("매수", "매수"))
        self.assertTrue(s["decide"]["②"].startswith("깃대 +15%"))


class Flow(Base):
    def test_entry_price_and_levels(self):
        self.sig("KYNB", 2.00, "10:00")
        p = next(p for p in self.R.open if p["v"] == "①")
        self.assertAlmostEqual(p["E"], 2.00 * 1.002)
        self.assertAlmostEqual(p["TP"], FC.round_near(2.004 * 1.05))
        self.assertAlmostEqual(p["SL"], FC.round_near(2.004 * 0.95))

    def test_tp_hit_closes_all_variants_with_fee_math_and_feat(self):
        self.sig("KYNB", 2.00, "10:00")
        self.px["KYNB"] = 2.11                                         # 익절가 $2.10 위
        self.tick("10:05")
        t = self.lines("tr.jsonl")
        self.assertEqual(sorted((x["v"], x["why"]) for x in t), [(v, "tp") for v in ALL])
        X = 2.10 * (1 - 0.002)
        self.assertAlmostEqual(t[0]["ret"], round(((X * 0.999) / (2.004 * 1.001) - 1) * 100, 3), places=3)
        self.assertEqual(t[0]["feat"]["chg"], 20.0)
        self.assertIn("🟢 ① 실전 기준 익절 · KYNB", self.sent[-1])

    def test_no_tp_at_old_3pct(self):
        self.sig("KYNB", 2.00, "10:00")
        self.px["KYNB"] = 2.07                                         # 예전 +3% 익절가 - 이제는 그대로 보유
        self.tick("10:05")
        self.assertEqual(self.lines("tr.jsonl"), [])
        self.assertEqual(len(self.R.open), 4)

    def test_reentry_after_exit_and_not_while_holding(self):
        self.sig("KYNB", 2.00, "10:00")
        n = len(self.sent)
        self.sig("KYNB", 2.02, "10:03")                                # 4버전 모두 보유 중 -> 안 삼, 알림 없음
        self.assertEqual(len(self.sent), n)
        self.px["KYNB"] = 2.11
        self.tick("10:05")
        self.sig("KYNB", 2.10, "10:20")
        m = self.sent[-1]
        self.assertIn("오늘 3번째 (재진입)", m)
        self.assertEqual(self.held(), ALL)
        r = [x for x in self.lines("tr.jsonl") if x["v"] == "①"][0]["ret"]
        self.assertIn(f"① 실전 기준  수익률 {r:+.2f}% · 승률 100% (1승 0패)", m)
        self.assertTrue(m.splitlines()[-1].startswith("④ 깃대+시간  수익률"))

    def test_no_time_exit_when_max_hold_off(self):
        self.sig("BBB", 12.0, "11:00")
        self.px["BBB"] = 12.05
        self.tick("13:30")                                             # 2시간 반 지나도 그대로 보유
        self.assertEqual(len(self.R.open), 4)
        self.assertEqual(self.lines("tr.jsonl"), [])

    def test_stop_and_time_exit(self):
        self.R = self.make(dict(CFG, max_hold_min=60), state="st2.json")
        self.R.start_day(D)
        self.sig("AAA", 3.00, "10:00")
        self.px["AAA"] = 2.85                                          # 손절가 $2.86 아래
        self.tick("10:10")
        self.assertEqual({x["why"] for x in self.lines("tr.jsonl")}, {"sl"})
        self.sig("BBB", 12.0, "11:00")
        self.px["BBB"] = 12.05
        self.tick("11:30")
        self.assertEqual(len(self.R.open), 4)
        self.tick("12:00")
        self.assertEqual(sum(x["why"] == "time" for x in self.lines("tr.jsonl")), 4)

    def test_day_end_summary(self):
        self.sig("KYNB", 2.00, "10:00")
        self.sig("CHEAP", 0.80, "10:01", strategy="BF_RESEARCH")
        self.sig("MID", 6.00, "10:02", strategy="BF_RESEARCH", pole=20.0)
        self.px.update(KYNB=2.11, CHEAP=0.70, MID=6.01)
        self.tick("10:05")
        self.R.day_end(W["flat"], W, self.quote)
        s = self.sent[-1]
        self.assertTrue(s.startswith("🧪 연구판 모의 결과 · 2026-11-30"))
        self.assertIn("신호 3건 (실전 범위 1 · 범위 밖 2)", s)
        self.assertIn("① 실전 기준 (+5/-5)\n   오늘 3건 1승 2패", s)
        self.assertIn("② 깃대 12% 미만 (+5/-5)\n   오늘 2건 1승 1패", s)
        self.assertNotIn("가격대별", s)

    def test_restart_restores_open_positions(self):
        self.sig("KYNB", 2.00, "10:00")
        R2 = self.make()
        R2.start_day(D)
        self.assertEqual(len(R2.open), 4)
        self.assertEqual(R2.open[0]["feat"]["chg"], 20.0)
        R3 = self.make()
        R3.start_day("2026-12-01")
        self.assertEqual(R3.open, [])

    def test_missing_price_keeps_position(self):
        self.sig("KYNB", 2.00, "10:00")
        self.tick("10:05")
        self.assertEqual(len(self.R.open), 4)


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
        BL.QUEUE = BL.BF_SIGNALS = os.path.join(self.tmp, "q.jsonl")    # 실전·Bull Flag 신호 파일 대신 (실제 파일 안 건드림)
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
        return dict(trigger=T, ema=T * 0.99, vwap=T * 0.97, key=k, pb_low=T * 0.95, start=T * 0.95, high=T * 1.02,
                    retr=30.0, pb=[1, 2], chg=chg, rvol=5.0, dollar=2.5e6)          # 깃대 +7.4% (12% 미만)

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
        self.assertEqual(held("LIVE"), ALL)
        self.assertEqual(held("OUT"), ALL)                             # 가격으로 나누지 않음 ($5 도 삼)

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


LIVE_CFG = BC.load_config()                                            # bf_config 그대로 (2026-12-11~ 🚩 깃발 +5 모의)
MULTI_CFG = json.loads(json.dumps(LIVE_CFG))                           # 버전 2개일 때 알림 모양 (12/11 오전 기본 + 공격형 그대로)
MULTI_CFG["research"]["variants"].append({"id": "공격", "name": "공격형", "tp_pct": 15.0, "sl_pct": 4.0, "filter": {}})


class BullFlagPaper(Base):
    """2026-12-11 사용자: '실전은 A형으로만, Bull Flag 는 모의 매매로' + 텔레그램 가독성.
    🚩 깃발 +5 모의 = 기본 +5/-5 (12/10 까지 실전 설정) 하나. 공격형 +15/-4 는 12/11 오후 '모의 매매에서 빼줘' 로 뺌.
    알림: 매수 = 제목 + 익절·손절 한 줄 / 청산 = 결과·수익률 한 줄 + 누적 / 장 마감 = 오늘·누적 (익절·손절·승률·합계)"""

    def make(self, cfg=LIVE_CFG, state="st.json"):
        return super().make(cfg, state)

    def rows(self, v=None):
        return [r for r in self.lines("tr.jsonl") if v is None or r["v"] == v]

    def test_config(self):
        r = LIVE_CFG["research"]
        self.assertEqual((r["enabled"], r["title"], r["brief"], r["price_ranges"], r["fee_pct"]), (False, "🚩 깃발 +5", True, [], 0.1))
        # 12/12 사용자 '모의 매매 똑같은거 지우고': 실전이 다시 Bull Flag +5/-5 라 꺼둠 (다시 켜면 아래 설정 그대로)
        self.assertEqual([(v["id"], v["name"], v["tp_pct"], v["sl_pct"], v["filter"]) for v in r["variants"]],
                         [("기본", "기본", 5.0, 5.0, {})])
        self.assertEqual((LIVE_CFG["tp_pct"], LIVE_CFG["sl_pct"], LIVE_CFG["entry_mode"], LIVE_CFG["live_orders"]),
                         (5.0, 5.0, "close", False))        # 12/12~12/22 실전 (종가 확인) -> 12/23 실전 중단

    def test_buy_message(self):
        self.sig("KYNB", 2.00, "10:00")
        (b,) = self.R.open
        self.assertEqual(b["v"], "기본")
        self.assertAlmostEqual(b["E"], 2.004)
        self.assertEqual((b["TP"], b["SL"]), (FC.round_near(2.004 * 1.05), FC.round_near(2.004 * 0.95)))
        m = FC.money
        self.assertEqual(self.sent[-1], f"🧪 🚩 깃발 +5 · KYNB 매수 $2.00\n"
                                        f"익절 {m(b['TP'])} (+5%) · 손절 {m(b['SL'])} (-5%)")

    def test_exit_message(self):
        self.sig("KYNB", 2.00, "10:00")
        self.px["KYNB"] = 2.12                                          # +6%: 익절
        self.tick("10:05")
        self.assertEqual(self.held(), [])
        r = self.rows("기본")[0]["ret"]
        self.assertEqual(self.sent[-1], f"🧪 🚩 깃발 +5 · KYNB 익절 🟢 {r:+.1f}%\n"
                                        f"누적 익절 1 · 손절 0 · 승률 100% · 합계 {r:+.1f}%")

    def test_old_aggressive_rows_not_counted(self):
        """12/10 공격형 기록이 파일에 남아 있어도 누적에 안 섞임 (서버는 보관 파일로 옮김)"""
        with open(os.path.join(self.tmp, "tr.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(dict(day="2026-11-29", v="공격", tk="OLD", ret=14.0, why="tp")) + "\n")
        self.sig("AAA", 2.00, "10:00")
        self.px["AAA"] = 1.89
        self.tick("10:05")
        r = self.rows("기본")[0]["ret"]
        self.assertEqual(self.sent[-1], f"🧪 🚩 깃발 +5 · AAA 손절 🔴 {r:+.1f}%\n"
                                        f"누적 익절 0 · 손절 1 · 승률 0% · 합계 {r:+.1f}%")

    def test_day_end(self):
        self.sig("WIN", 2.00, "10:00")
        self.sig("HOLD", 12.0, "10:02")
        self.px.update(WIN=2.11, HOLD=12.3)
        self.tick("11:00")
        self.R.day_end(W["flat"], W, self.quote)                       # 남은 것은 05:30 그 가격으로 정리
        self.assertEqual(sorted(r["why"] for r in self.rows()), ["flat", "tp"])
        tot = sum(r["ret"] for r in self.rows())
        self.assertEqual(self.sent[-1], "🧪 🚩 깃발 +5 · 11/30 결과\n"
                                        f"오늘 익절 1 · 손절 0 · 마감 정리 1 · 승률 100% · 합계 {tot:+.1f}%\n"
                                        f"누적 익절 1 · 손절 0 · 마감 정리 1 · 승률 100% · 합계 {tot:+.1f}% (11/30부터)")

    def test_day_end_no_trades(self):
        self.R.day_end(W["flat"], W, self.quote)
        self.assertEqual(self.sent[-1], "🧪 🚩 깃발 +5 · 11/30 결과\n오늘 신호 없음\n오늘 매매 없음\n누적 매매 없음")

    def test_live_signals_only(self):
        """진입가 범위 밖 신호(BF_RESEARCH)는 안 생김: price_ranges [] -> bf_live 가 연구 전용 범위를 안 봄.
        12/12~ 실제 설정은 꺼짐 (bf_live 가 모의 안 만듦) -> 켰을 때 모양만 확인"""
        import bf_live as BL
        self.assertIsNone(BL.BFLive(LIVE_CFG).research)
        bot = BL.BFLive(dict(LIVE_CFG, research=dict(LIVE_CFG["research"], enabled=True)))
        self.assertIsNotNone(bot.research)
        self.assertEqual(bot.rsch, [])
        self.assertEqual(bot.research.describe(), "기본 +5/-5")


class MultiVariantBrief(Base):
    """버전이 2개 이상이면 버전 이름을 붙임 (12/11 오전 기본 + 공격형 모양 - 다시 버전을 늘릴 때 대비)"""

    def make(self, cfg=MULTI_CFG, state="st.json"):
        return super().make(cfg, state)

    def rows(self, v=None):
        return [r for r in self.lines("tr.jsonl") if v is None or r["v"] == v]

    def test_buy_message(self):
        self.sig("KYNB", 2.00, "10:00")
        b, a = self.R.open
        self.assertEqual((b["v"], a["v"]), ("기본", "공격"))
        m = FC.money
        self.assertEqual(self.sent[-1], f"🧪 🚩 깃발 +5 · KYNB 매수 $2.00\n"
                                        f"기본: 익절 {m(b['TP'])} (+5%) · 손절 {m(b['SL'])} (-5%)\n"
                                        f"공격형: 익절 {m(a['TP'])} (+15%) · 손절 {m(a['SL'])} (-4%)")

    def test_each_variant_exits_on_its_own(self):
        self.sig("KYNB", 2.00, "10:00")
        self.px["KYNB"] = 2.12                                          # +6%: 기본 익절, 공격형은 보유
        self.tick("10:05")
        self.assertEqual(self.held(), ["공격"])
        r = self.rows("기본")[0]["ret"]
        self.assertEqual(self.sent[-1], f"🧪 🚩 깃발 +5 · KYNB 익절 🟢 {r:+.1f}% (기본)\n"
                                        f"기본 누적 익절 1 · 손절 0 · 승률 100% · 합계 {r:+.1f}%")
        self.px["KYNB"] = 1.92                                          # 공격형 손절 (-4%)
        self.tick("10:06")
        r = self.rows("공격")[0]
        self.assertEqual(r["why"], "sl")
        self.assertEqual(self.sent[-1], f"🧪 🚩 깃발 +5 · KYNB 손절 🔴 {r['ret']:+.1f}% (공격형)\n"
                                        f"공격형 누적 익절 0 · 손절 1 · 승률 0% · 합계 {r['ret']:+.1f}%")

    def test_day_end_no_trades(self):
        self.R.day_end(W["flat"], W, self.quote)
        self.assertEqual(self.sent[-1], "🧪 🚩 깃발 +5 · 11/30 결과\n오늘 신호 없음\n"
                                        "[기본]\n오늘 매매 없음\n누적 매매 없음\n[공격형]\n오늘 매매 없음\n누적 매매 없음")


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
