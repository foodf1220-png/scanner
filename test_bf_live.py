# -*- coding: utf-8 -*-
"""bf_live 돌파 매수 시험 (python test_bf_live.py) - 가짜 토스 시세, 가짜 시각
실전 = touch (2026-12-10~ 사용자 지정, 넘는 순간 +0.5% 이내). close(종가 확인) 시험은 close 로 고정해서 그대로 둠"""
import json
import os
import shutil
import tempfile
import unittest

import numpy as np
import pandas as pd

import bf_core as BC
import bf_live as BL
import fl_core as FC

CFG = BC.load_config()
D = "2026-11-30"
W = FC.day_windows(D, CFG)


def at(hhmmss):
    return FC.at(D, hhmmss)


class FakeToss:
    def __init__(self):
        self.prices, self.enabled = {}, True

    def available(self):
        return True

    def price(self, tk):
        return self.prices[tk]


def R(T=2.0, key="k1"):
    return dict(trigger=T, ema=T * 0.99, vwap=T * 0.97, key=key, pb_low=T * 0.95, start=T * 0.9, high=T * 1.02,
                retr=30.0, pb=[1, 2], chg=20.0, rvol=5.0, dollar=2e6)


class Harness:
    MODE = None                                                        # None = bf_config 그대로 (실전 설정)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        BL.QUEUE = os.path.join(self.tmp, "q.jsonl")
        self.bot = BL.BFLive(CFG)
        if self.MODE:
            self.bot.c = dict(self.bot.c, entry_mode=self.MODE)
        self.bot.research = None
        self.bot.toss = FakeToss()
        self.bot.log = lambda m: self.logs.append(m)
        self.logs = []
        self.bot.ready = {"KYNB": R()}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def poll(self, t, p):
        self.bot.toss.prices["KYNB"] = p
        self.bot.hot(at(t), W)

    def queue(self):
        if not os.path.exists(BL.QUEUE):
            return []
        with open(BL.QUEUE, encoding="utf-8") as f:
            return [json.loads(x) for x in f]


class CloseEntry(Harness, unittest.TestCase):
    MODE = "close"                                                     # 종가 확인 방식 (12/03~12/09 실전, 되돌릴 때 대비)

    def test_config_is_touch_mode(self):
        """12/10 사용자 '돌파 순간 매수로 바꿔서 실전 매매 해보자'"""
        self.assertEqual((CFG["entry_mode"], CFG["max_chase_pct"], CFG["tp_pct"], CFG["sl_pct"]), ("touch", 0.5, 5.0, 5.0))
        self.assertEqual(CFG["close_chase_pct"], 1.5)                                  # close 로 되돌릴 때 값
        self.assertIs(CFG["live_orders"], False)                                       # 12/11 사용자: 실전은 A (vw_live, VW)
        self.assertEqual((CFG["pb_min_bars"], CFG["pb_max_bars"]), (1, 5))
        self.assertEqual(FC.clk(W["buy_start"]), "09:30ET(23:30KST)")                # 한국 22:30 = 겨울엔 개장 전 -> 개장부터
        self.assertEqual(FC.clk(W["buy_end"]), "15:00ET(05:00KST)")                  # 12/09 사용자: 22:30~05:00
        self.assertEqual(FC.clk(W["flat"]), "15:30ET(05:30KST)")

    def test_no_buy_on_touch_waits_for_close(self):
        self.poll("10:00:10", 2.005)                                   # 기준가 위로 -> 아직 안 삼
        self.assertEqual(self.queue(), [])
        self.poll("10:00:58", 2.012)                                   # 봉 마감 직전 기준가 위
        self.poll("10:01:01", 2.02)                                    # 다음 봉 첫 가격 -> 매수
        q = self.queue()
        self.assertEqual(len(q), 1)
        self.assertEqual((q[0]["strategy"], q[0]["px"], q[0]["entry_mode"], q[0]["close_px"]), ("BF", 2.02, "close", 2.012))
        self.assertNotIn("KYNB", self.bot.ready)
        self.assertIn("k1", self.bot.fired)

    def test_fake_breakout_close_below_trigger(self):
        self.poll("10:00:10", 2.005)
        self.poll("10:00:58", 1.995)                                   # 봉이 기준가 아래로 마감
        self.poll("10:01:01", 2.0)
        self.assertEqual(self.queue(), [])
        self.assertIn("k1", self.bot.fired)
        self.assertTrue(any("가짜 돌파" in m for m in self.logs))

    def test_chase_limit_after_close(self):
        self.poll("10:00:10", 2.01)
        self.poll("10:00:58", 2.02)
        self.poll("10:01:01", 2.04)                                    # 기준가 +2% -> 포기
        self.assertEqual(self.queue(), [])
        self.assertTrue(any("기준가 +1.5% 초과" in m for m in self.logs))

    def test_no_breakout_keeps_watching(self):
        self.poll("10:00:10", 1.99)
        self.poll("10:00:58", 1.995)
        self.poll("10:01:01", 1.999)
        self.assertEqual(self.queue(), [])
        self.assertIn("KYNB", self.bot.ready)
        self.poll("10:01:30", 2.006)
        self.poll("10:02:01", 2.01)                                    # 다음 봉에서 돌파·마감 확인 -> 매수
        self.assertEqual(len(self.queue()), 1)

    def test_decides_even_if_minute_refresh_dropped_ready(self):
        self.poll("10:00:10", 2.005)
        self.bot.ready = {}                                            # 1분 갱신이 돌파 봉을 보고 매수 대기에서 뺌
        self.poll("10:01:01", 2.02)
        self.assertEqual(len(self.queue()), 1)

    def test_no_buy_after_buy_end(self):
        self.poll("14:59:30", 2.01)
        self.poll("14:59:58", 2.012)
        self.poll("15:00:02", 2.02)                                    # 한국 05:00 넘음 -> 안 삼
        self.assertEqual(self.queue(), [])

    def test_buys_between_04_and_05_kst(self):
        """12/09 사용자: 한국 05:00 까지 매매 -> 04:00~05:00 (뉴욕 14:00~15:00) 돌파도 삼"""
        self.poll("14:30:10", 2.005)
        self.poll("14:30:58", 2.012)
        self.poll("14:31:01", 2.02)
        self.assertEqual(len(self.queue()), 1)

    def test_ema_vwap_check_still_applies(self):
        self.bot.ready = {"KYNB": dict(R(), ema=2.05)}                 # 9EMA 가 현재가 위
        self.poll("10:00:10", 2.005)
        self.poll("10:01:01", 2.02)
        self.assertEqual(self.queue(), [])

    def test_touch_mode_still_available(self):
        self.bot.c = dict(self.bot.c, entry_mode="touch")
        self.poll("10:00:10", 2.005)
        self.assertEqual(len(self.queue()), 1)


class TouchEntry(Harness, unittest.TestCase):
    """실전 설정 그대로 (touch): 기준가를 넘는 순간 그 가격으로 매수, 기준가 +0.5% 넘으면 추격 안 함"""

    def test_buys_at_touch(self):
        self.poll("10:00:10", 1.999)
        self.assertEqual(self.queue(), [])
        self.poll("10:00:12", 2.008)                                   # 기준가 $2 를 넘는 순간 (+0.4%) -> 바로 매수
        q = self.queue()
        self.assertEqual((len(q), q[0]["strategy"], q[0]["px"], q[0]["entry_mode"], q[0]["t"]),
                         (1, "BF", 2.008, "touch", FC.iso(at("10:00:00"))))
        self.assertNotIn("close_px", q[0])
        self.assertNotIn("KYNB", self.bot.ready)
        self.assertIn("k1", self.bot.fired)
        self.poll("10:00:20", 2.009)                                   # 깃대마다 1번
        self.assertEqual(len(self.queue()), 1)

    def test_touch_chase_limit(self):
        self.poll("10:00:12", 2.012)                                   # 기준가 +0.6% -> 추격 안 함, 이 깃대는 끝
        self.assertEqual(self.queue(), [])
        self.assertTrue(any("기준가 +0.5% 초과" in m for m in self.logs))
        self.assertIn("k1", self.bot.fired)

    def test_touch_ema_vwap_and_buy_end(self):
        self.bot.ready = {"KYNB": dict(R(), ema=2.05)}                 # 9EMA 가 현재가 위
        self.poll("10:00:12", 2.005)
        self.assertEqual(self.queue(), [])
        self.bot.ready = {"KYNB": R(key="k2")}
        self.poll("15:00:02", 2.005)                                   # 한국 05:00 넘음
        self.assertEqual(self.queue(), [])
        self.poll("14:59:50", 2.005)
        self.assertEqual(len(self.queue()), 1)


def bars_1m(brk_vol=200.0, base_vol=1000.0, brk="10:00", start="09:30", end="15:40", up_after=None):
    """가짜 야후 1분봉 (UTC 시각): 거래량 base_vol, 돌파봉만 brk_vol. up_after 시각부터 가격이 올라 익절에 닿음"""
    idx = pd.date_range(at(start + ":00"), at(end + ":00"), freq="1min", inclusive="left")
    px = np.full(len(idx), 2.0)
    if up_after:
        px[idx >= at(up_after + ":00")] = 2.2
    df = pd.DataFrame(dict(Open=px, High=px * 1.001, Low=px * 0.999, Close=px, Volume=base_vol), index=idx.tz_convert("UTC"))
    df.loc[at(brk + ":00").tz_convert("UTC"), "Volume"] = brk_vol
    return df


class VolShadow(unittest.TestCase):
    """2026-12-10 사용자 '2번 = 기록만': 실전 신호의 돌파봉 거래량 배수 기록 (매매 판단은 안 바뀜)"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        BL.QUEUE = os.path.join(self.tmp, "q.jsonl")
        BL.VOL_FILE = os.path.join(self.tmp, "vol.jsonl")
        self.bot = BL.BFLive(CFG)
        self.bot.c = dict(self.bot.c, entry_mode="close")              # buy() = 종가 확인 흐름. touch 는 test_touch_* 에서
        self.bot.research = None
        self.bot.toss = FakeToss()
        self.logs = []
        self.bot.log = lambda m: self.logs.append(m)
        self.bot.ready = {"KYNB": R()}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def lines(self, path):
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def buy(self):
        for t, p in (("10:00:10", 2.005), ("10:00:58", 2.012), ("10:01:01", 2.02)):
            self.bot.toss.prices["KYNB"] = p
            self.bot.hot(at(t), W)

    def test_config(self):
        vs = CFG["vol_shadow"]
        self.assertEqual((vs["enabled"], vs["min_ratio"], vs["lookback"], vs["min_prev"]), (True, 0.4, 20, 5))

    def test_vol_ratio(self):
        v = [100.0] * 25
        v[24] = 40.0
        self.assertAlmostEqual(BC.vol_ratio(v, 24), 0.4)
        self.assertIsNone(BC.vol_ratio(v, 3))                         # 직전 봉 3개 -> 장 초반 계산 불가
        self.assertAlmostEqual(BC.vol_ratio(v, 5), 1.0)

    def test_live_signal_unchanged_and_tracked(self):
        """매수 신호는 그대로 나가고, 돌파봉(10:00) 거래량을 잴 목록에 들어감"""
        self.buy()
        q = self.lines(BL.QUEUE)
        self.assertEqual((len(q), q[0]["strategy"], q[0]["px"]), (1, "BF", 2.02))
        self.assertEqual(q[0]["t_brk"], FC.iso(at("10:00:00")))
        self.assertEqual([(p["tk"], p["t_brk"], p["t"]) for p in self.bot.vol_pend],
                         [("KYNB", FC.iso(at("10:00:00")), FC.iso(at("10:01:00")))])

    def test_paper_signal_not_tracked(self):
        self.bot.emit("ABC", R(), 15.0, at("10:01:01"), paper=True, W=W)
        self.assertEqual(self.bot.vol_pend, [])

    def test_low_volume_logged_as_would_block(self):
        self.buy()
        self.bot.vol_check({"KYNB": bars_1m(brk_vol=200.0, end="10:01")}, at("10:01:05"), W)
        rec = self.lines(BL.VOL_FILE)
        self.assertEqual((len(rec), rec[0]["kind"], rec[0]["ratio"], rec[0]["block"]), (1, "live", 0.2, True))
        self.assertTrue(any("0.20배" in m and "안 샀을 신호" in m for m in self.logs))
        self.assertEqual(self.bot.vol_pend, [])
        self.assertEqual(len(self.lines(BL.QUEUE)), 1)                 # 기록만: 신호 파일엔 매수 신호 하나 그대로

    def test_enough_volume_passes(self):
        self.buy()
        self.bot.vol_check({"KYNB": bars_1m(brk_vol=1500.0, end="10:01")}, at("10:01:05"), W)
        rec = self.lines(BL.VOL_FILE)[0]
        self.assertEqual((rec["ratio"], rec["block"]), (1.5, False))
        self.assertTrue(any("필터였어도 삼" in m for m in self.logs))

    def test_waits_until_breakout_bar_done_and_retries(self):
        self.buy()
        self.bot.vol_check({"KYNB": bars_1m(end="10:00")}, at("10:00:59"), W)      # 돌파봉이 아직 안 끝남
        self.assertEqual((len(self.bot.vol_pend), self.lines(BL.VOL_FILE)), (1, []))
        for t in ("10:01:05", "10:02:05", "10:03:05"):                             # 야후에 10:00 봉이 계속 없음
            self.bot.vol_check({"KYNB": bars_1m(start="09:30", end="10:00")}, at(t), W)
        rec = self.lines(BL.VOL_FILE)
        self.assertEqual((len(rec), rec[0]["ratio"]), (1, None))
        self.assertEqual(self.bot.vol_pend, [])

    def test_early_breakout_cannot_measure(self):
        self.bot.vol_pend = [dict(day=D, tk="KYNB", t=FC.iso(at("09:34:00")), t_brk=FC.iso(at("09:33:00")), px=2.0)]
        self.bot.vol_check({"KYNB": bars_1m(brk="09:33", end="09:34")}, at("09:34:05"), W)
        rec = self.lines(BL.VOL_FILE)[0]
        self.assertEqual((rec["ratio"], rec["block"]), (None, False))
        self.assertTrue(any("계산 불가" in m for m in self.logs))

    def test_day_end_review_sends_summary(self):
        self.buy()
        self.bot.vol_check({"KYNB": bars_1m(brk_vol=200.0, end="10:01")}, at("10:01:05"), W)
        full = bars_1m(brk_vol=200.0, up_after="10:30")

        class PB:
            @staticmethod
            def download(tks, **kw):
                return {"KYNB": full}
        orig = BL._pb
        BL._pb = lambda: PB
        try:
            self.bot.vol_review(W)
        finally:
            BL._pb = orig
        fin = [x for x in self.lines(BL.VOL_FILE) if x["kind"] == "final"]
        self.assertEqual((len(fin), fin[0]["ratio_live"], fin[0]["ratio_final"], fin[0]["block"], fin[0]["why"]),
                         (1, 0.2, 0.2, True, "익절"))
        msg = [x for x in self.lines(BL.QUEUE) if x["strategy"] == "BF_PAPER_RESULT"]
        self.assertEqual(len(msg), 1)
        self.assertIn("KYNB", msg[0]["text"])
        self.assertIn("0.20배 ❌ 안 샀을 것", msg[0]["text"])
        self.assertIn("걸렀을 것 1건", msg[0]["text"])
        self.assertTrue(msg[0]["text"].startswith("📊 <b>Bull Flag 돌파 거래량 기록</b> (실전 주문 안 함 · 기록만)"))   # 12/11~ 실전은 A
        self.assertIn("오늘 Bull Flag 신호 1건 중", msg[0]["text"])
        self.bot.c = dict(self.bot.c, live_orders=True)                  # Bull Flag 실전으로 되돌리면 예전 문구
        BL._pb = lambda: PB
        try:
            self.bot.vol_review(W)
        finally:
            BL._pb = orig
        msg = [x for x in self.lines(BL.QUEUE) if x["strategy"] == "BF_PAPER_RESULT"]
        self.assertTrue(msg[-1]["text"].startswith("📊 <b>돌파 거래량 기록</b> (기록만 · 매매는 그대로)"))
        self.assertIn("오늘 실전 신호 1건 중", msg[-1]["text"])

    def test_day_end_no_signal_no_message(self):
        self.bot.vol_review(W)
        self.assertEqual(self.lines(BL.QUEUE), [])

    def touch_buy(self):
        self.bot.c = dict(CFG)                                         # 실전 설정 (touch)
        self.bot.toss.prices["KYNB"] = 2.005
        self.bot.hot(at("10:00:12"), W)

    def test_touch_breakout_bar_is_signal_minute(self):
        """touch: 돌파봉 = 매수한 그 분의 봉 (백테스트 '돌파 순간' 과 같은 봉). 그 봉이 끝난 뒤에 잼"""
        self.touch_buy()
        q = self.lines(BL.QUEUE)
        self.assertEqual((len(q), q[0]["px"], q[0]["entry_mode"]), (1, 2.005, "touch"))
        self.assertEqual([(p["t_brk"], p["t"]) for p in self.bot.vol_pend], [(FC.iso(at("10:00:00")), FC.iso(at("10:00:00")))])
        self.bot.vol_check({"KYNB": bars_1m(brk_vol=200.0, end="10:00")}, at("10:00:30"), W)   # 봉이 아직 진행 중
        self.assertEqual((len(self.bot.vol_pend), self.lines(BL.VOL_FILE)), (1, []))
        self.bot.vol_check({"KYNB": bars_1m(brk_vol=200.0, end="10:01")}, at("10:01:05"), W)
        rec = self.lines(BL.VOL_FILE)
        self.assertEqual((rec[0]["ratio"], rec[0]["block"], rec[0]["t_brk"]), (0.2, True, FC.iso(at("10:00:00"))))

    def test_touch_day_end_review(self):
        self.touch_buy()
        self.bot.vol_check({"KYNB": bars_1m(brk_vol=1500.0, end="10:01")}, at("10:01:05"), W)
        full = bars_1m(brk_vol=1500.0, up_after="10:30")

        class PB:
            @staticmethod
            def download(tks, **kw):
                return {"KYNB": full}
        orig = BL._pb
        BL._pb = lambda: PB
        try:
            self.bot.vol_review(W)
        finally:
            BL._pb = orig
        fin = [x for x in self.lines(BL.VOL_FILE) if x["kind"] == "final"]
        self.assertEqual((fin[0]["t_brk"], fin[0]["ratio_final"], fin[0]["block"], fin[0]["why"]),
                         (FC.iso(at("10:00:00")), 1.5, False, "익절"))
        msg = [x for x in self.lines(BL.QUEUE) if x["strategy"] == "BF_PAPER_RESULT"]
        self.assertIn("✅ 통과", msg[0]["text"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
