# -*- coding: utf-8 -*-
"""test_rt.py - ⚡ 실시간돌파매매 (rt_core · vw_live RTPaper · VWLive.rt_*) 검증. 실행: python -m unittest test_rt -v
가짜 토스 (여러 종목 현재가 + 시세 시각) · 임시 파일만 씀 (실제 state/rt_* · 텔레그램 안 건드림)"""
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.request

import numpy as np
import pandas as pd

import fl_core as FC
import rt_backtest as RB
import rt_core as RC
import toss_quote as TQ
import vw_core as VC
import vw_live as VL

CFG = VC.load_config()
R0 = RC.rt_cfg(CFG)
CFGP = dict(CFG, rt=dict(CFG["rt"], signal_only=False, title="⚡ 실시간돌파매매 +3"))     # 모의 매매 방식 (신호만 끄면) 시험용
D0 = "2026-11-30"
W = FC.day_windows(pd.Timestamp(D0).date(), CFG)


def t_of(hhmm, sec=0):
    return FC.at(D0, hhmm) + pd.Timedelta(seconds=sec)


def bars(highs, start="09:30", base=1.9):
    """고가 목록 -> 1분봉 (시가·저가·종가는 고가 아래)"""
    idx = pd.date_range(t_of(start), periods=len(highs), freq="1min")
    rows = [(min(h, base), h, min(h, base) - 0.01, min(h, base), 10000.0) for h in highs]
    return pd.DataFrame(rows, index=idx, columns=["Open", "High", "Low", "Close", "Volume"]).astype(float)


class FakeToss:
    """여러 종목 현재가 {종목: (가격, 시세 시각)} - 시세 시각은 now - age 초"""
    enabled = True

    def __init__(self):
        self.px, self.now, self.age, self.calls = {}, None, 1.0, []

    def available(self):
        return True

    def prices(self, tks):
        self.calls.append(tuple(tks))
        t = pd.Timestamp(self.now).timestamp() - self.age
        return {tk: (self.px[tk], t) for tk in tks if tk in self.px}


class RealConfig(unittest.TestCase):
    def test_config(self):
        """12/12 사용자: '급등 바꿀꺼야' -> ⚡ 실시간돌파매매, B 🚀 급등은 끔. 12/12 저녁 '청산시간·익절가 분석해서 수정' ->
        20거래일 분석으로 익절 +7 -> +3, 5분 안 +4.5% -> +2%, 최대 60분 (손절 -3 그대로)"""
        r = CFG["rt"]
        self.assertEqual((r["enabled"], r["title"], r["variants"]),
                         (True, "⚡ 실시간돌파매매", [{"id": "RT", "name": "+3", "tp_pct": 3.0, "sl_pct": 3.0, "hold_min": 60}]))
        self.assertEqual((R0["signal_only"], R0["max_signals_per_ticker"]), (True, 1))      # 12/12 밤 '모의매매는 하지말고 신호만'
        self.assertEqual((R0["scan_sec"], R0["chg_min_pct"], R0["min_price"], R0["min_dollar_vol"], R0["max_watch"]),
                         (15, 10.0, 1.0, 1e6, 40))
        self.assertEqual((R0["base_bars"], R0["max_chase_pct"], R0["poll_sec"], R0["entry_delay_sec"], R0["max_quote_age_sec"]),
                         (2, 1.0, 2, 8, 30))
        self.assertEqual((R0["early_min"], R0["early_need_pct"]), (5, 2.0))
        self.assertIs(CFG["go"]["enabled"], False)


class Core(unittest.TestCase):
    def test_scan_filter(self):
        ep = lambda x: pd.Timestamp(D0).date() if x == 1 else pd.Timestamp("2026-11-27").date()
        q = lambda s, px, pc, vol, t=1: dict(symbol=s, regularMarketPrice=px, regularMarketPreviousClose=pc, regularMarketVolume=vol,
                                             regularMarketTime=t)
        quotes = [q("BIG", 3.0, 2.0, 2_000_000),           # +50% · $6M
                  q("MID", 2.2, 2.0, 1_000_000),           # +10% · $2.2M
                  q("LOWCHG", 2.1, 2.0, 5_000_000),        # +5%
                  q("CHEAP", 0.9, 0.5, 9_000_000),         # $1 미만
                  q("THIN", 2.5, 2.0, 100_000),            # 거래대금 $0.25M
                  q("OLD", 3.0, 2.0, 2_000_000, t=2),      # 오늘 시세 아님
                  q("WARRW", 3.0, 2.0, 2_000_000)]         # 보통주 목록에 없음
        uni = {"BIG", "MID", "LOWCHG", "CHEAP", "THIN", "OLD"}
        got = RC.scan_filter(quotes, uni, pd.Timestamp(D0).date(), R0, ep)
        self.assertEqual(list(got), ["BIG", "MID"])                                 # 거래대금 큰 순서
        self.assertEqual((got["BIG"]["chg"], got["BIG"]["dollar_m"], got["BIG"]["pc"]), (50.0, 6.0, 2.0))
        self.assertEqual(list(RC.scan_filter(quotes, uni, pd.Timestamp(D0).date(), dict(R0, max_watch=1), ep)), ["BIG"])

    def test_arm_level_needs_pause_after_high(self):
        a = RC.arm_level(bars([1.8, 1.9, 2.0, 1.95, 1.96]), R0)                    # 고가 2.00 뒤 2봉 쉼
        self.assertEqual((a["level"], a["t_hod"]), (2.0, t_of("09:32")))
        self.assertIsNone(RC.arm_level(bars([1.8, 1.9, 2.0, 1.95]), R0))             # 1봉만 쉼
        self.assertIsNone(RC.arm_level(bars([1.8, 2.0, 1.9, 1.95, 2.0]), R0))       # 같은 고가를 다시 찍으면 그 봉부터 다시 셈
        self.assertIsNone(RC.arm_level(bars([1.8, 1.9, 2.1]), R0))                   # 지금 신고가 중
        self.assertIsNone(RC.arm_level(None, R0))

    def test_breakout(self):
        self.assertIsNone(RC.breakout(2.0, 2.0, R0))                                # 같으면 아직
        self.assertEqual(RC.breakout(2.02, 2.0, R0), "buy")                         # +1% 까지
        self.assertEqual(RC.breakout(2.021, 2.0, R0), "chase")

    def test_early_exit(self):
        p = dict(E=2.0, t_in=FC.iso(t_of("10:00")))
        self.assertFalse(RC.early_exit(dict(p, peak=2.03), t_of("10:04", 59), R0))  # 5분 전
        self.assertTrue(RC.early_exit(dict(p, peak=2.03), t_of("10:05"), R0))       # 5분 · +1.5% 뿐
        self.assertFalse(RC.early_exit(dict(p, peak=2.04), t_of("10:05"), R0))      # +2% 닿음
        self.assertTrue(RC.early_exit(p, t_of("10:05"), R0))                        # 최고가 기록 없음 = 체결가
        self.assertFalse(RC.early_exit(p, t_of("15:00"), dict(R0, early_min=0)))    # 0 = 규칙 없음

    def test_hold_exit(self):
        p = dict(E=2.0, t_in=FC.iso(t_of("10:00")))
        self.assertFalse(RC.hold_exit(p, t_of("10:59", 59), 60))
        self.assertTrue(RC.hold_exit(p, t_of("11:00"), 60))
        self.assertFalse(RC.hold_exit(p, t_of("15:00"), 0))                         # 0 = 시간 제한 없음


class TossPrices(unittest.TestCase):
    """toss_quote.prices: symbols=A,B 한 번에, 시세 시각 -> epoch"""

    def test_parse(self):
        body = json.dumps({"result": [{"symbol": "SPY", "lastPrice": "708.16", "timestamp": "2026-12-12T09:59:50.000+09:00"},
                                      {"symbol": "AAA", "lastPrice": "2.5", "timestamp": None},
                                      {"symbol": "BAD", "lastPrice": None}]}).encode()

        class Resp(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        seen = []
        orig = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout=None: (seen.append(req.full_url), Resp(body))[1]
        try:
            t = TQ.TossQuote.__new__(TQ.TossQuote)
            t._get_token = lambda bad=None: "TOKEN"
            t.pause_until = 0.0
            got = t.prices(["SPY", "AAA", "BAD", "SPY"])
        finally:
            urllib.request.urlopen = orig
        self.assertTrue(seen[0].endswith("/api/v1/prices?symbols=SPY,AAA,BAD"))     # 중복 빼고 한 번에
        self.assertEqual(got["SPY"], (708.16, pd.Timestamp("2026-12-12T00:59:50Z").timestamp()))
        self.assertEqual(got["AAA"], (2.5, None))
        self.assertNotIn("BAD", got)
        self.assertEqual(TQ.TossQuote.prices(t, []), {})

    def test_bad_symbol_does_not_kill_batch(self):
        """12/12 서버: 'NOPE_X' 하나 섞이면 전체 HTTP 400 -> 형식 안 맞는 건 안 보내고, 그래도 400 이면 반씩 나눠 나머지는 받음"""
        import urllib.error
        seen = []

        class Resp(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake(req, timeout=None):
            syms = req.full_url.split("symbols=")[1].split(",")
            seen.append(syms)
            if "XBAD" in syms:                                                       # 토스가 싫어하는 종목 (형식은 맞음)
                raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b""))
            return Resp(json.dumps({"result": [{"symbol": s, "lastPrice": "1.5"} for s in syms]}).encode())

        orig = urllib.request.urlopen
        urllib.request.urlopen = fake
        try:
            t = TQ.TossQuote.__new__(TQ.TossQuote)
            t._get_token = lambda bad=None: "TOKEN"
            t.pause_until = 0.0
            got = t.prices(["AAA", "NOPE_X", "BRK-B", "XBAD", "CCC", "DD.B"])
        finally:
            urllib.request.urlopen = orig
        self.assertEqual(seen[0], ["AAA", "XBAD", "CCC", "DD.B"])                    # 밑줄·하이픈 종목은 안 보냄
        self.assertEqual(sorted(got), ["AAA", "CCC", "DD.B"])                        # XBAD 만 빠지고 나머지는 받음
        self.assertEqual(t.pause_until, 0.0)


class Backtest(unittest.TestCase):
    """rt_backtest.exit_sim: 진입한 분 봉 안 봄 · 초반 청산 · 최대 보유 · 같은 봉에 둘 다면 손절 먼저"""

    @staticmethod
    def B(rows, start="10:00"):
        o, h, l, c = (np.array(x, dtype=float) for x in zip(*rows))
        return dict(o=o, h=h, l=l, c=c, t=pd.date_range(t_of(start), periods=len(rows), freq="1min"))

    def test_exit_sim(self):
        flat = [(2.0, 2.01, 1.99, 2.0)]
        B = self.B([(2.0, 2.0, 1.5, 2.0), (2.0, 2.07, 1.99, 2.05)] + flat * 5)       # 진입 봉 저가 1.5 무시, 다음 봉 +3.5%
        self.assertEqual(RB.exit_sim(B, 0, 2.0, 3, 3, 5, 2, 60, W), (2.06, "tp", t_of("10:02")))
        B = self.B([(2.0, 2.0, 2.0, 2.0)] + [(2.0, 2.03, 1.99, 2.0)] * 4 + [(2.01, 2.02, 2.0, 2.0)] * 3)
        self.assertEqual(RB.exit_sim(B, 0, 2.0, 3, 3, 5, 2, 60, W)[:3], (2.01, "time", t_of("10:05")))   # 5분 · +1.5% 뿐
        self.assertEqual(RB.exit_sim(B, 0, 2.0, 3, 3, 0, 2, 6, W)[:3], (2.01, "hold", t_of("10:06")))    # 초반 규칙 없음 · 6분
        B = self.B([(2.0, 2.0, 2.0, 2.0), (2.0, 2.1, 1.9, 2.0)] + flat)
        self.assertEqual(RB.exit_sim(B, 0, 2.0, 3, 3, 5, 2, 60, W)[:2], (1.94, "sl"))                    # 둘 다 닿으면 손절


class Flow(unittest.TestCase):
    """VWLive ⚡ 모의 매매 방식 (signal_only 끔): 돌파 준비 -> 2초 현재가로 돌파 -> 8초 딜레이 뒤 체결 -> 익절·손절·5분 규칙·최대 60분"""
    CFG = CFGP

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sent, self.logs = [], []
        self.L = VL.VWLive(self.CFG, check=True)                                   # check: 기본 A·실전 기록 안 씀
        self.L.log = self.logs.append
        self.rt = VL.RTPaper(self.CFG, log=self.logs.append, state_file=os.path.join(self.tmp, "st.json"),
                             trades_file=os.path.join(self.tmp, "tr.jsonl"), signals_file=os.path.join(self.tmp, "sg.jsonl"),
                             sender=self.sent.append)
        self.rt.start_day(D0)
        self.L.rt = self.rt
        self.L.toss = self.toss = FakeToss()
        self.L.rt_watch = {"ABC": dict(pc=1.6, chg=25.0, px=2.0, dollar_m=5.0)}
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96], start="09:56")})   # 기준가 2.00 (09:58 고가, 2봉 쉼)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def hot(self, hhmm, sec, px):
        now = t_of(hhmm, sec)
        self.toss.now = now
        if px is not None:
            self.toss.px["ABC"] = px
        self.L.rt_hot(now, W)

    def rows(self):
        p = os.path.join(self.tmp, "tr.jsonl")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def buy(self):
        self.hot("10:01", 10, 1.98)                                                # 아직 아래
        self.hot("10:01", 12, 2.01)                                                # 돌파 -> 8초 뒤 체결 대기
        self.hot("10:01", 16, 2.03)                                                # 아직 8초 안 됨
        self.hot("10:01", 20, 2.04)                                                # 8초 -> 그때 가격으로 체결
        return self.rt.open[0]

    def test_armed_from_bars(self):
        self.assertEqual(self.L.rt_arm["ABC"]["level"], 2.0)
        self.assertEqual(self.L.rt_arm["ABC"]["key"], "ABC|09:58")

    def test_breakout_fills_after_delay_with_message(self):
        self.hot("10:01", 10, 1.98)
        self.hot("10:01", 12, 2.01)
        self.assertEqual((self.rt.open, self.sent, len(self.L.rt_pend)), ([], [], 1))
        self.assertNotIn("ABC", self.L.rt_arm)
        self.hot("10:01", 16, 2.03)
        self.assertEqual(self.rt.open, [])
        self.hot("10:01", 20, 2.04)
        (p,) = self.rt.open
        E = 2.04 * 1.002                                                             # 슬리피지 0.2% ($1~5)
        self.assertAlmostEqual(p["E"], E)
        self.assertEqual((p["TP"], p["SL"], p["t_in"]), (FC.round_near(E * 1.03), FC.round_near(E * 0.97), FC.iso(t_of("10:01", 20))))
        f = p["feat"]
        self.assertEqual((f["level"], f["sig_px"], f["delay_s"], f["age_s"], f["fill_age_s"], f["t_hod"]), (2.0, 2.01, 8.0, 1.0, 1.0, "09:58"))
        self.assertAlmostEqual(f["fill_pct"], round((E / 2.01 - 1) * 100, 3))
        m = FC.money
        self.assertEqual(self.sent[-1], f"🧪 ⚡ 실시간돌파매매 +3 · ABC 매수 {m(E)}\n"
                                        f"익절 {m(p['TP'])} (+3%) · 손절 {m(p['SL'])} (-3%) · 5분 안에 +2% 못 가면 청산 · 최대 60분\n"
                                        f"돌파 $2.00 · 신호 $2.01 → 8초 뒤 체결 {m(E)} (+1.7%)")

    def test_chase_limit_and_once_per_level(self):
        self.hot("10:01", 10, 2.03)                                                # +1.5% -> 추격 안 함
        self.assertEqual((self.L.rt_pend, self.rt.chased), ([], 1))
        self.assertIn("ABC|09:58", self.L.rt_fired)
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96], start="09:56")})
        self.assertNotIn("ABC", self.L.rt_arm)                                     # 같은 기준가는 다시 안 봄
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96, 2.1, 2.05, 2.06], start="09:56")})
        self.assertEqual(self.L.rt_arm["ABC"]["level"], 2.1)                       # 새 고가 찍고 쉬면 새 기준가

    def test_needs_plus10_and_fresh_quote_and_buy_window(self):
        self.L.rt_watch["ABC"]["pc"] = 1.9                                         # 2.01 / 1.9 = +5.8%
        self.hot("10:01", 12, 2.01)
        self.assertEqual(self.L.rt_pend, [])
        self.L.rt_watch["ABC"]["pc"] = 1.6
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96, 2.1, 2.05, 2.06], start="09:56")})
        self.toss.age = 45                                                          # 45초 전 시세
        self.hot("10:05", 2, 2.11)
        self.assertEqual(self.L.rt_pend, [])
        self.toss.age = 1
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96, 2.1, 2.05, 2.06, 2.2, 2.1, 2.1], start="09:56")})
        self.hot("15:01", 0, 2.21)                                                  # 신규 매수 끝 (한국 05:00 = 뉴욕 15:00) 뒤
        self.assertEqual(self.L.rt_pend, [])

    def test_take_profit(self):
        p = self.buy()
        self.hot("10:02", 0, 2.11)                                                  # +3.2%
        self.assertEqual(self.rt.open, [])
        r = self.rows()[0]
        self.assertEqual(r["why"], "tp")
        self.assertEqual(self.sent[-1], f"🧪 ⚡ 실시간돌파매매 +3 · ABC 익절 🟢 {r['ret']:+.1f}%\n"
                                        f"누적 익절 1 · 손절 0 · 승률 100% · 합계 {r['ret']:+.1f}%")
        self.assertGreater(r["ret"], 2)
        self.assertEqual(r["feat"]["delay_s"], 8.0)                                 # 딜레이 기록이 거래에 남음
        self.assertAlmostEqual(r["E"], round(p["E"], 6))

    def test_stop_loss(self):
        self.buy()
        self.hot("10:01", 40, 1.97)                                                  # -3.6%
        self.assertEqual(self.rows()[0]["why"], "sl")

    def test_five_minute_rule(self):
        self.buy()
        self.hot("10:03", 0, 2.08)                                                  # +1.8% 까지만 (+2% 못 감)
        self.hot("10:06", 18, 2.07)                                                 # 4분 58초
        self.assertEqual(len(self.rt.open), 1)
        self.hot("10:06", 20, 2.07)                                                 # 5분 -> 시간 청산
        r = self.rows()[0]
        self.assertEqual(r["why"], "time")
        self.assertIn("ABC 시간 청산 🟢", self.sent[-1])

    def test_five_minute_rule_passed_keeps_holding(self):
        p = self.buy()
        self.hot("10:03", 0, round(p["E"] * 1.025, 4))                              # +2.5% 닿음
        self.hot("10:06", 30, 2.06)
        self.hot("10:20", 0, 2.06)
        self.assertEqual(len(self.rt.open), 1)                                      # 5분 지나도 보유

    def test_max_hold_60(self):
        p = self.buy()
        self.hot("10:03", 0, round(p["E"] * 1.025, 4))
        self.hot("11:01", 18, 2.06)                                                 # 59분 58초
        self.assertEqual(len(self.rt.open), 1)
        self.hot("11:01", 20, 2.06)                                                 # 60분 -> 시간 청산
        r = self.rows()[0]
        self.assertEqual((r["why"], r["X"]), ("time", round(2.06 * (1 - 0.002), 6)))

    def test_bar_check_skips_entry_minute(self):
        p = self.buy()
        b = pd.DataFrame([(1.95, 2.05, 1.90, 2.04, 1e4), (2.04, 2.06, 1.97, 2.0, 1e4)], index=[t_of("10:01"), t_of("10:02")],
                         columns=["Open", "High", "Low", "Close", "Volume"])
        self.rt.bar_check(t_of("10:01", 59), {"ABC": b.iloc[:1]})                  # 진입한 분 봉 저가 1.90 (진입 전) -> 무시
        self.assertEqual(len(self.rt.open), 1)
        self.rt.bar_check(t_of("10:03", 6), {"ABC": b})                             # 다음 봉 저가 1.97 <= 손절
        r = self.rows()[0]
        self.assertEqual((r["why"], r["X"]), ("sl", round(p["SL"] * (1 - 0.002), 6)))

    def test_bar_highs_count_for_peak(self):
        p = self.buy()
        b = pd.DataFrame([(2.05, round(p["E"] * 1.025, 4), 2.04, 2.06, 1e4)], index=[t_of("10:02")],
                         columns=["Open", "High", "Low", "Close", "Volume"])
        self.rt.bar_check(t_of("10:03", 6), {"ABC": b})                             # 2초 사이 +2.5% 찍은 봉
        self.hot("10:06", 20, 2.08)
        self.assertEqual(len(self.rt.open), 1)

    def test_day_end_note_has_delay(self):
        self.buy()
        self.hot("10:02", 0, 2.11)
        self.rt.day_end(W["flat"], W, lambda tks, W: {})
        f = self.rows()[0]["feat"]
        self.assertEqual(self.sent[-1].split("\n")[:3],
                         ["🧪 ⚡ 실시간돌파매매 +3 · 11/30 결과", "돌파 1건 (1종목) · 매수 1건",
                          f"체결 딜레이 평균 8초 · 신호가 대비 {f['fill_pct']:+.2f}% (슬리피지 포함)"])

    def test_day_end_no_breakout(self):
        self.rt.day_end(W["flat"], W, lambda tks, W: {})
        self.assertEqual(self.sent[-1], "🧪 ⚡ 실시간돌파매매 +3 · 11/30 결과\n오늘 돌파 없음\n오늘 매매 없음\n누적 매매 없음")

    def test_one_toss_call_per_loop(self):
        self.L.rt_watch["XYZ"] = dict(pc=1.0, chg=30.0, px=1.3, dollar_m=2.0)
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96], start="09:56"),
                              "XYZ": bars([1.2, 1.3, 1.25, 1.26], start="09:57")})
        self.toss.px["XYZ"] = 1.29
        self.hot("10:01", 10, 1.98)
        self.assertEqual(self.toss.calls, [("ABC", "XYZ")])

    def test_minute_updates_arms(self):
        class PB:
            @staticmethod
            def download(tks, **kw):
                return {"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96, 1.97], start="09:56")}
        orig = VL._pb
        VL._pb = lambda: PB
        try:
            self.L.rt_arm = {}
            self.L.minute(t_of("10:02", 6), W)
        finally:
            VL._pb = orig
        self.assertEqual(self.L.rt_arm["ABC"]["level"], 2.0)

    def test_restart_keeps_fired_levels(self):
        self.buy()
        self.assertEqual(self.rt.fired(), {"ABC|09:58"})


class Signals(Flow):
    """신호만 (실제 설정, 12/12 밤~): 돌파 순간 알림 + 기록, 가상 매수·딜레이 체결·청산 없음, 종목당 하루 1번"""
    CFG = CFG

    def test_breakout_sends_signal_only(self):
        self.hot("10:01", 10, 1.98)
        self.assertEqual(self.sent, [])
        self.hot("10:01", 12, 2.01)
        self.assertEqual(self.sent, ["🧪 ⚡ 실시간돌파매매 · ABC 돌파 $2.01\n당일 고가 $2.00 (뉴욕 09:58) 넘음 · 전일 대비 +26% · 거래대금 $5.0M"])
        self.assertEqual((self.rt.open, self.L.rt_pend, self.rows()), ([], [], []))     # 가상 매수·체결 대기·거래 기록 없음
        self.hot("10:01", 20, 2.10)
        self.hot("10:30", 0, 1.80)
        self.assertEqual(len(self.sent), 1)                                          # 청산 알림도 없음
        with open(os.path.join(self.tmp, "sg.jsonl"), encoding="utf-8") as f:
            (row,) = [json.loads(x) for x in f]
        self.assertEqual((row["tk"], row["px"], row["level"], row["t_hod"], row["nth"], row["age_s"]), ("ABC", 2.01, 2.0, "09:58", 1, 1.0))
        self.assertEqual(self.rt.fired(), {"ABC|09:58"})

    def test_one_per_ticker_per_day(self):
        self.hot("10:01", 12, 2.01)
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96, 2.1, 2.05, 2.06], start="09:56")})   # 새 고가 2.10
        self.assertEqual(self.L.rt_arm["ABC"]["level"], 2.1)
        self.hot("10:05", 0, 2.11)
        self.assertEqual(len(self.sent), 1)                                          # 같은 종목 두 번째 돌파는 알림 안 함
        self.assertTrue(any("1번 다 보내서" in x for x in self.logs))

    def test_restart_keeps_count(self):
        self.hot("10:01", 12, 2.01)
        rt2 = VL.RTPaper(self.CFG, log=self.logs.append, state_file=os.path.join(self.tmp, "st.json"),
                         trades_file=os.path.join(self.tmp, "tr.jsonl"), signals_file=os.path.join(self.tmp, "sg.jsonl"),
                         sender=self.sent.append)
        rt2.start_day(D0)
        self.assertEqual((rt2.fired(), rt2.nth), ({"ABC|09:58"}, {"ABC": 1}))
        self.assertFalse(rt2.alert(dict(tk="ABC", key="ABC|10:03", level=2.1, t_hod=t_of("10:03"), sig_px=2.11), t_of("10:06")))

    def test_chase_no_alert(self):
        self.hot("10:01", 10, 2.03)
        self.assertEqual((self.sent, self.rt.chased), ([], 1))
        self.assertTrue(any("알림 안 함" in x for x in self.logs))

    def test_day_end_lists_signals(self):
        self.L.rt_watch["XYZ"] = dict(pc=1.0, chg=30.0, px=1.3, dollar_m=2.0)
        self.L.rt_arm_update({"ABC": bars([1.8, 1.9, 2.0, 1.95, 1.96], start="09:56"),
                              "XYZ": bars([1.2, 1.3, 1.25, 1.26], start="09:57")})
        self.toss.px["XYZ"] = 1.29
        self.hot("10:01", 12, 2.01)
        self.toss.px["XYZ"] = 1.305
        self.hot("10:02", 0, None)
        self.rt.day_end(W["flat"], W, lambda tks, W: {})
        self.assertEqual(self.sent[-1], "🧪 ⚡ 실시간돌파매매 · 11/30 신호 정리\n돌파 신호 2건 (2종목)\n"
                                        "10:01 (00:01) ABC $2.01 +26%\n10:02 (00:02) XYZ $1.30 +30%")
        self.assertEqual(self.rows(), [])

    def test_needs_plus10_and_fresh_quote_and_buy_window(self):
        super().test_needs_plus10_and_fresh_quote_and_buy_window()
        self.assertEqual(self.sent, [])                                              # +10% 미만 · 오래된 시세 · 시간 밖 = 알림 없음

    def test_day_end_no_signal(self):
        self.rt.day_end(W["flat"], W, lambda tks, W: {})
        self.assertEqual(self.sent[-1], "🧪 ⚡ 실시간돌파매매 · 11/30 신호 정리\n오늘 돌파 신호 없음")

    # 모의 매매 시험은 신호만에서는 해당 없음
    test_breakout_fills_after_delay_with_message = test_take_profit = test_stop_loss = test_five_minute_rule = None
    test_five_minute_rule_passed_keeps_holding = test_max_hold_60 = test_bar_check_skips_entry_minute = None
    test_bar_highs_count_for_peak = test_day_end_note_has_delay = test_day_end_no_breakout = test_restart_keeps_fired_levels = None


if __name__ == "__main__":
    unittest.main()
