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
        BL.QUEUE = os.path.join(self.tmp, "q.jsonl")                   # 실전 신호 파일 대신
        BL.BF_SIGNALS = os.path.join(self.tmp, "bf.jsonl")             # Bull Flag 신호 파일 대신 (12/11~ 모의)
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
        """Bull Flag 신호 기록 (12/11~ 실전 아님 -> bf_signals.jsonl)"""
        path = self.bot.sig_file()
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f]


class CloseEntry(Harness, unittest.TestCase):
    MODE = "close"                                                     # 종가 확인 방식 (12/03~12/09 실전, 되돌릴 때 대비)

    def test_config_is_close_mode(self):
        """12/12 사용자 '전에 Bull Flag 눌림 매수 +-5% 70/30 으로 전껄로' = 12/03~12/09 실전 (종가 확인). 12/10 touch, 12/11 A 는 끝"""
        self.assertEqual((CFG["entry_mode"], CFG["close_chase_pct"], CFG["tp_pct"], CFG["sl_pct"], CFG["max_hold_min"]),
                         ("close", 1.5, 5.0, 5.0, 0))
        self.assertEqual(CFG["max_chase_pct"], 0.5)                                    # touch 로 바꿀 때 값
        self.assertIs(CFG["live_orders"], False)                                       # 12/23 '실전매매 중단' (12/12~12/22 실전)
        self.assertEqual((CFG["position_pct"], CFG["max_positions"], CFG["max_total_pct"], CFG["min_cash_pct"],
                          CFG["account_stop_pct"]), (50.0, 2, 100.0, 0.0, 5.0))          # 12/18 '최대 2종목 50대50' (깃발 + C자리), 하루 -5% 정지
        self.assertEqual((CFG["pb_min_bars"], CFG["pb_max_bars"]), (1, 5))
        self.assertEqual(FC.clk(W["buy_start"]), "09:30ET(23:30KST)")                # 한국 22:30 = 겨울엔 개장 전 -> 개장부터
        self.assertEqual(FC.clk(W["buy_end"]), "15:00ET(05:00KST)")                  # 12/18 오후 사용자 '깃발 ~05시 (예전 마감) 이걸로' (01:00 은 몇 시간만)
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

    def test_buy_end_01_kst(self):
        """12/18 '깃발은 본장 시작하고 1시까지만' 은 같은 날 오후에 05:00 으로 되돌림. 01:00 마감을 다시 쓰면 그 전 돌파는 삼, 뒤 돌파는 안 삼"""
        W01 = FC.day_windows(D, dict(CFG, buy_end_kst="01:00"))
        self.assertEqual(FC.clk(W01["buy_end"]), "11:00ET(01:00KST)")

        def poll(t, p):
            self.bot.toss.prices["KYNB"] = p
            self.bot.hot(at(t), W01)
        poll("10:58:10", 2.005)
        poll("10:58:58", 2.012)
        poll("10:59:01", 2.02)
        self.assertEqual(len(self.queue()), 1)
        self.bot.ready = {"KYNB": R(key="k2")}
        poll("11:00:10", 2.005)
        poll("11:00:58", 2.012)
        poll("11:01:01", 2.02)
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
    """touch (12/10 하루 실전): 기준가를 넘는 순간 그 가격으로 매수, 기준가 +0.5% 넘으면 추격 안 함. 12/12~ 실전은 close"""
    MODE = "touch"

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


class Routing(Harness, unittest.TestCase):
    """live_orders false 면 Bull Flag 신호는 실전 신호 파일에 아예 안 씀 (12/11 '실전은 A형으로만' 때). 12/12~ 다시 true"""

    def lines(self, path):
        return [json.loads(x) for x in open(path, encoding="utf-8")] if os.path.exists(path) else []

    def test_bf_goes_to_paper_file_only(self):
        self.assertIs(self.bot.is_live(), False)                        # 12/23~ 실전 중단 설정
        self.bot.c = dict(self.bot.c, live_orders=False)
        self.assertIs(self.bot.is_live(), False)
        self.bot.emit("KYNB", R(), 2.005, at("10:00:12"), src="토스", W=W)
        self.assertEqual(self.lines(BL.QUEUE), [])
        self.assertEqual([(x["strategy"], x["tk"]) for x in self.lines(BL.BF_SIGNALS)], [("BF", "KYNB")])
        self.bot.c = dict(self.bot.c, live_orders=True)                # 다시 실전으로 돌리면 실전 신호 파일
        self.bot.emit("ABCD", R(), 2.005, at("10:05:12"), src="토스", W=W)
        self.assertEqual([x["tk"] for x in self.lines(BL.QUEUE)], ["ABCD"])


class Notices(Harness, unittest.TestCase):
    """12/12 밤 사용자 '장시작하고 Bull Flag 감시 종목 생기면 바로바로 알람': 신호 파일 strategy=NOTICE -> bot.py 🔴"""

    def setUp(self):
        Harness.setUp(self)
        self.bot.c = dict(self.bot.c, live_orders=True)                  # 🔴 알림은 실전일 때만 (12/23~ 진짜 설정은 실전 꺼짐)

    def notes(self):
        return [json.loads(x) for x in open(BL.QUEUE, encoding="utf-8")] if os.path.exists(BL.QUEUE) else []

    def test_watch_notice_live_price_range_only(self):
        rows = [("AAA", 2.0, 2.5), ("BBB", 4.0, 5.0), ("CCC", 10.0, 12.0), ("DDD", 1.0, None)]
        self.bot.watch_notice(rows, at("09:33:13"))
        (n,) = self.notes()
        self.assertEqual((n["strategy"], n["src"], n["kind"], n["tk"]), ("NOTICE", "BF", "watch", "AAA,CCC"))
        self.assertEqual(n["text"], "👀 🚩 깃발 감시 +2 (오늘 2종목)\n• <b>AAA</b> $2.50 · 오늘 +25%\n• <b>CCC</b> $12.00 · 오늘 +20%\n"
                                    "깃대 +5% → 1~5봉 눌림 → 기준가 돌파하면 매수")
        self.bot.watch_notice([("AAA", 2.0, 2.6), ("BBB", 4.0, 5.0)], at("09:35:13"))   # 이미 알린 종목·범위 밖만 -> 안 보냄
        self.assertEqual(len(self.notes()), 1)

    def test_ready_notice_once_per_pole(self):
        ready = {"KYNB": dict(R(2.0, "k1"), last=1.98), "HIGH": dict(R(5.0, "k9"), last=4.9)}
        self.bot.ready_notice(ready, at("09:29:05"), W)                   # 신규 매수 시간 전
        self.assertEqual(self.notes(), [])
        self.bot.ready_notice(ready, at("10:00:05"), W)
        self.bot.ready_notice(ready, at("10:01:05"), W)                   # 같은 깃대 -> 한 번만, $5 는 실전 범위 밖
        self.bot.ready_notice({"KYNB": dict(R(2.1, "k2"), last=2.05)}, at("10:20:05"), W)   # 새 깃대
        ns = self.notes()
        self.assertEqual([(n["kind"], n["tk"]) for n in ns], [("ready", "KYNB"), ("ready", "KYNB")])
        self.assertEqual(ns[0]["text"], "⏳ 🚩 깃발 매수 대기 · <b>KYNB</b> 기준가 $2.00\n지금 $1.98 · 깃대 +13.3% · 눌림 2봉 · 오늘 +20%\n"
                                        "1분봉이 기준가 위에서 끝나면 매수 (+1.5% 넘게 뛰면 안 삼)")

    def test_no_notice_when_not_live(self):
        self.bot.c = dict(self.bot.c, live_orders=False)
        self.bot.watch_notice([("AAA", 2.0, 2.5)], at("09:33:13"))
        self.bot.ready_notice({"KYNB": dict(R(), last=1.98)}, at("10:00:05"), W)
        self.assertEqual(self.notes(), [])
        self.assertTrue(any("🔴 [알림]" in x for x in self.logs))          # 로그엔 남김


class VolShadow(unittest.TestCase):
    """2026-12-10 사용자 '2번 = 기록만': 실전 신호의 돌파봉 거래량 배수 기록 (매매 판단은 안 바뀜)"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        BL.QUEUE = os.path.join(self.tmp, "q.jsonl")
        BL.BF_SIGNALS = os.path.join(self.tmp, "bf.jsonl")
        BL.VOL_FILE = os.path.join(self.tmp, "vol.jsonl")
        self.bot = BL.BFLive(CFG)
        self.sent = []
        self.bot.paper_send = lambda text, log=None: self.sent.append(text)   # 🧪 모의 텔레그램 대신
        self.bot.c = dict(self.bot.c, entry_mode="close")              # buy() = 종가 확인 흐름. touch 는 test_touch_* 에서
        self.bot.c = dict(self.bot.c, live_orders=False)               # 12/11 모의 흐름 기준 (🧪 요약). 실전 흐름은 '되돌리면' 부분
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
        """매수 신호는 그대로 기록되고, 돌파봉(10:00) 거래량을 잴 목록에 들어감. 12/11~ 실전 신호 파일에는 안 씀 (모의)"""
        self.buy()
        self.assertEqual(self.lines(BL.QUEUE), [])
        q = self.lines(BL.BF_SIGNALS)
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
        self.assertEqual(len(self.lines(BL.BF_SIGNALS)), 1)            # 기록만: 신호 파일엔 매수 신호 하나 그대로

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
        self.assertEqual(self.lines(BL.QUEUE), [])                     # 12/11~ 요약은 🧪 모의 텔레그램 (실전 봇 안 거침)
        r = fin[0]["net_pct"]
        self.assertEqual(self.sent, [f"🧪 📊 Bull Flag 돌파 거래량 · {D[5:].replace('-', '/')} (기록만, 기준 0.4배)\n"
                                     f"10:01 KYNB 0.20배 ❌ → 익절 {r:+.1f}%\n"
                                     f"누적 1일: ✅ 0건 / ❌ 1건 승률 100% 평균 {r:+.1f}%"])
        with open(BL.QUEUE, "w", encoding="utf-8") as f:                 # Bull Flag 실전으로 되돌리면: 실전 신호 파일 + 🔴 요약
            f.write(open(BL.BF_SIGNALS, encoding="utf-8").read())
        self.bot.c = dict(self.bot.c, live_orders=True)
        BL._pb = lambda: PB
        try:
            self.bot.vol_review(W)
        finally:
            BL._pb = orig
        msg = [x for x in self.lines(BL.QUEUE) if x["strategy"] == "BF_PAPER_RESULT"]
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(msg[-1]["text"].startswith("📊 Bull Flag 돌파 거래량 · "))

    def test_day_end_no_signal_no_message(self):
        self.bot.vol_review(W)
        self.assertEqual((self.lines(BL.QUEUE), self.sent), ([], []))

    def touch_buy(self):
        self.bot.c = dict(CFG, entry_mode="touch", live_orders=False)  # touch (12/10 하루 실전) · 12/11 모의 흐름 기준
        self.bot.toss.prices["KYNB"] = 2.005
        self.bot.hot(at("10:00:12"), W)

    def test_touch_breakout_bar_is_signal_minute(self):
        """touch: 돌파봉 = 매수한 그 분의 봉 (백테스트 '돌파 순간' 과 같은 봉). 그 봉이 끝난 뒤에 잼"""
        self.touch_buy()
        q = self.lines(BL.BF_SIGNALS)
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
        self.assertIn("10:00 KYNB 1.50배 ✅ → 익절", self.sent[0])


if __name__ == "__main__":
    unittest.main(verbosity=1)
