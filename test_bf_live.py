# -*- coding: utf-8 -*-
"""bf_live 종가 확인 매수(entry_mode close) 시험 (python test_bf_live.py) - 가짜 토스 시세, 가짜 시각"""
import json
import os
import shutil
import tempfile
import unittest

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


class CloseEntry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        BL.QUEUE = os.path.join(self.tmp, "q.jsonl")
        self.bot = BL.BFLive(CFG)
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

    def test_config_is_close_mode(self):
        self.assertEqual((CFG["entry_mode"], CFG["close_chase_pct"], CFG["tp_pct"], CFG["sl_pct"]), ("close", 1.5, 5.0, 5.0))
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


if __name__ == "__main__":
    unittest.main(verbosity=1)
