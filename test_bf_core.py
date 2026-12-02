# -*- coding: utf-8 -*-
"""bf_core.detect 조정봉 개수 시험 (python test_bf_core.py) - 가짜 1분봉"""
import unittest

import numpy as np
import pandas as pd

import bf_core as BC
import fl_core as FC

D = "2026-11-30"
BASE = BC.load_config()
W = FC.day_windows(D, BC.derive(dict(BASE, buy_end_kst=None, buy_start_kst=None)))


def frame(bars):
    """bars: [(o, h, l, c, v)] 를 뉴욕 10:00 부터 1분봉으로. EMA 1.02 / VWAP 1.00 고정, 상승률 20%, RVOL 5"""
    idx = pd.date_range(FC.at(D, "10:00"), periods=len(bars), freq="min")
    F = pd.DataFrame(bars, columns=["Open", "High", "Low", "Close", "Volume"], index=idx, dtype=float)
    F["ema"], F["vwap"], F["chg"], F["rvol"], F["gap"] = 1.02, 1.00, 20.0, 5.0, 1
    return F


WARM = [(1.01, 1.01, 1.01, 1.01, 1000)] * 5
POLE = [(1.01, 1.04, 1.01, 1.04, 5000), (1.04, 1.07, 1.04, 1.07, 5000), (1.07, 1.10, 1.07, 1.10, 5000)]
PB1 = (1.10, 1.095, 1.08, 1.085, 1500)                 # 조정 음봉 1 (기준가 1.095)
UP2 = (1.085, 1.098, 1.08, 1.096, 1500)                # 다음 봉이 기준가 위로 (깃대 고점 1.10 아래)


def detect(bars, pb_min, pb_max=5):
    cfg = BC.derive(dict(BASE, pb_min_bars=pb_min, pb_max_bars=pb_max))
    F = frame(bars)
    nan = np.full(len(F), np.nan)
    return BC.detect(F, cfg, W, "TEST", 5e6, (nan, nan, nan), return_state=True)


class PullbackBars(unittest.TestCase):
    def test_min1_buys_on_second_bar(self):
        out, ev, _ = detect(WARM + POLE + [PB1, UP2], pb_min=1)
        self.assertEqual([r["j"] for r in out], [9])
        self.assertEqual(out[0]["pb_bars"], 1)

    def test_min2_waits_for_two_pullback_bars(self):
        out, ev, (state, P) = detect(WARM + POLE + [PB1, UP2], pb_min=2)
        self.assertEqual(out, [])
        self.assertEqual(state, "READY")
        self.assertEqual(len(P["pb"]), 2)

    def test_min2_breakout_after_two_bars(self):
        PB2 = (1.085, 1.09, 1.08, 1.082, 1400)          # 조정 음봉 2 (기준가 1.09)
        BRK = (1.083, 1.10, 1.083, 1.099, 4000)
        out, ev, _ = detect(WARM + POLE + [PB1, PB2, BRK], pb_min=2)
        self.assertEqual([(r["j"], r["pb_bars"], round(r["trigger"], 3)) for r in out], [(10, 2, 1.09)])

    def test_min2_new_high_extends_pole(self):
        NEW = (1.085, 1.12, 1.085, 1.115, 6000)         # 조정 1봉 뒤 깃대 고점 돌파 -> 깃대 계속
        out, ev, (state, P) = detect(WARM + POLE + [PB1, NEW], pb_min=2)
        self.assertEqual(out, [])
        self.assertEqual(state, "TRACKING")
        self.assertAlmostEqual(P["high"], 1.12)

    def test_max_bars_cancel(self):
        pbs = [(1.09, 1.09, 1.08, 1.085, 1000)] * 6
        out, ev, (state, _) = detect(WARM + POLE + pbs, pb_min=1, pb_max=5)
        self.assertEqual(ev["눌림 취소: 조정봉 5개 초과"], 1)
        self.assertEqual(state, "SCANNER")


if __name__ == "__main__":
    unittest.main(verbosity=1)
