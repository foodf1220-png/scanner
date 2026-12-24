# -*- coding: utf-8 -*-
"""test_czv1.py - C자리 V1.0 (czv1_core · czv1_backtest · vw_live CZPaper · VWLive.cz_*) 검증. 실행: python -m unittest test_czv1 -v
모의 흐름은 가짜 야후 (검색·1분봉) · 가짜 현재가 · 임시 파일만 씀 (실제 state/cz1_* · 텔레그램 안 건드림)"""
import json
import os
import shutil
import tempfile
import unittest

import numpy as np
import pandas as pd

import czv1_backtest as CB
import czv1_core as CV
import fl_core as FC
import vw_core as VC
import vw_live as VL

CFG = VC.load_config()
# 12/12~12/15 모의 4버전 (거래량 1.2배 진입) - 예전 흐름 테스트 (Flow · LiveCZ · PreFlow) 는 이걸로 고정, 12/16 매집 버전은 BaseFlow
OLD4 = [{"id": "기본", "name": "기본", "pa": "stop", "tp_pct": 10.0, "sl_pct": 10.0, "hold_min": 0},
        {"id": "매수세", "name": "매수세", "pa": "buy", "tp_pct": 10.0, "sl_pct": 10.0, "hold_min": 0},
        {"id": "기본180", "name": "기본 3시간", "pa": "stop", "arm_within_min": 180, "tp_pct": 10.0, "sl_pct": 10.0, "hold_min": 0},
        {"id": "매수세180", "name": "매수세 3시간", "pa": "buy", "arm_within_min": 180, "tp_pct": 10.0, "sl_pct": 10.0, "hold_min": 0}]
CFG4 = dict(CFG, cz=dict(CFG["cz"], variants=OLD4, live=dict(CFG["cz"]["live"], variant="기본180", enabled=True),   # 12/18~ 실전 꺼짐 -> 흐름 시험은 켠 걸로
                            # 12/12~12/16 실전 = 기본 3시간
                          pre=dict(CFG["cz"]["pre"], live=False)))
P0 = dict(CV.CV_DEFAULTS)
D, T = "2026-12-01", "2026-12-02"
WD, WT = FC.day_windows(pd.Timestamp(D).date(), CFG), FC.day_windows(pd.Timestamp(T).date(), CFG)


def at(day, hhmm, sec=0):
    return FC.at(day, hhmm) + pd.Timedelta(seconds=sec)


def m1(day, start, rows):
    idx = pd.date_range(at(day, start), periods=len(rows), freq="1min")
    return pd.DataFrame(rows, index=idx, columns=["Open", "High", "Low", "Close", "Volume"]).astype(float)


INFO = dict(S=2.0, tS=at(D, "09:30"), H=3.0, tH=at(D, "10:00"), Ts=30.0, pc=2.0, d_open=WD["open"], d_close=WD["close"])


def post_bars(rows, start=(T, "09:30")):
    """3분봉 목록 (o, h, l, c, v) -> numpy dict (+ Zone 으로 L_prev 채움)"""
    idx = pd.date_range(at(*start), periods=len(rows), freq="3min")
    o, h, l, c, v = (np.array(x, dtype=float) for x in zip(*rows))
    return dict(o=o, h=h, l=l, c=c, v=v, t=idx)


def run_zone(B, info=INFO, P=P0):
    z = CV.Zone(info, P)
    B["L_prev"] = [z.push(B["t"][k], B["o"][k], B["h"][k], B["l"][k], B["c"][k]) for k in range(len(B["t"]))]
    return z


# 고점 3.0 · 시작 2.0 · 반값 2.5: 2.40 까지 내려와 (k=2, 09:36) 옆으로 기다가 k=14 (10:12~10:15) 거래량 2배 양봉 위쪽 마감
BASE = [(2.6, 2.62, 2.5, 2.52, 1000), (2.52, 2.53, 2.45, 2.46, 1000), (2.46, 2.47, 2.40, 2.43, 1000)] + \
       [(2.43, 2.46, 2.42, 2.44, 1000)] * 11 + [(2.44, 2.49, 2.43, 2.485, 2000)]


class Core(unittest.TestCase):
    def test_config(self):
        """12/12 사용자 스펙: 전일 +30% · 급등폭 50% 되돌림 · 3분봉 · +10% 뒤 3분봉 하락 전환"""
        self.assertEqual((P0["surge_min_pct"], P0["retrace_pct"], P0["bar_min"], P0["arm_pct"]), (30.0, 50.0, 3, 10.0))

    def test_surge_info_gap_and_intraday(self):
        gap = m1(D, "09:30", [(2.6, 2.7, 2.55, 2.65, 1e5), (2.65, 3.0, 2.6, 2.9, 1e5), (2.9, 2.95, 2.7, 2.8, 1e5)])
        a = CV.surge_info(gap, 2.0, WD)                                            # 갭 시작 -> S = 전전날 종가, 시각 = 개장
        self.assertEqual((a["S"], a["tS"], a["H"], a["tH"], a["Ts"]), (2.0, WD["open"], 3.0, at(D, "09:31"), 2.0))
        intra = m1(D, "09:30", [(2.1, 2.1, 1.8, 1.9, 1e5), (1.9, 2.5, 1.85, 2.4, 1e5), (2.4, 3.0, 2.3, 2.9, 1e5)])
        b = CV.surge_info(intra, 2.0, WD)                                          # 장중 저점 1.8 (09:30) 에서 시작
        self.assertEqual((b["S"], b["tS"], b["tH"], b["Ts"]), (1.8, at(D, "09:30"), at(D, "09:32"), 3.0))
        self.assertEqual(CV.half(b, P0), 2.4)

    def test_to_bars_3min(self):
        x = m1(T, "09:30", [(1, 2, 0.5, 1.5, 10)] * 7)
        b = CV.to_bars(x, 3)
        self.assertEqual(list(b.index), [at(T, "09:30"), at(T, "09:33"), at(T, "09:36")])
        self.assertEqual(list(b["Volume"]), [30, 30, 10])

    def test_entry_signal(self):
        B = post_bars(BASE)
        z = run_zone(B)
        k = len(BASE) - 1
        t_end = B["t"][k] + pd.Timedelta(minutes=3)
        self.assertEqual((z.L, z.tL), (2.40, at(T, "09:36")))
        self.assertIsNone(CV.entry_check(z, k, B, t_end, WT, 1e6, P0))           # 매집 39분 / 급등 30분 = 1.3배
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, dict(P0, time_ratio_min=1.5)), "매집 시간 부족 (1.30배)")
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, dict(P0, vol_mult=2.5)), "거래량 증가 부족")
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e4, P0), "거래대금·가격 부족")

    def test_volume_without_price(self):
        """거래량만 튀고 밀린 봉 vs 매수세 (사용자가 중요하게 본 구분)"""
        B = post_bars(BASE[:-1] + [(2.46, 2.47, 2.43, 2.44, 2000)])               # 거래량 2배인데 음봉
        z = run_zone(B)
        k = len(BASE) - 1
        self.assertEqual(CV.entry_check(z, k, B, B["t"][k] + pd.Timedelta(minutes=3), WT, 1e6, P0), "거래량만 튀고 가격 안 오름")
        B = post_bars(BASE[:-1] + [(2.44, 2.49, 2.43, 2.45, 2000)])               # 양봉이지만 아래쪽 마감 (윗꼬리)
        z = run_zone(B)
        t_end = B["t"][k] + pd.Timedelta(minutes=3)
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, P0), "봉 아래쪽 마감 (매수세 약함)")
        self.assertIsNone(CV.entry_check(z, k, B, t_end, WT, 1e6, dict(P0, pa="stop")))

    def test_zone_rules(self):
        B = post_bars(BASE[:-1] + [(2.44, 2.52, 2.43, 2.51, 2000)])               # 반값 2.5 위에서 마감 = 돌파 뒤
        z = run_zone(B)
        k = len(BASE) - 1
        self.assertEqual(CV.entry_check(z, k, B, B["t"][k] + pd.Timedelta(minutes=3), WT, 1e6, P0), "매집 구간 위 (돌파 뒤)")
        B = post_bars(BASE[:-1] + [(2.44, 2.49, 2.39, 2.485, 2000)])              # 새 저점 2.39
        z = run_zone(B)
        self.assertEqual(CV.entry_check(z, k, B, B["t"][k] + pd.Timedelta(minutes=3), WT, 1e6, P0), "지지 저점 깨짐 (새 저점)")
        B = post_bars([(2.9, 2.95, 2.8, 2.85, 1000)] * 12 + [(2.85, 2.9, 2.84, 2.89, 3000)])
        z = run_zone(B)
        self.assertEqual(CV.entry_check(z, 12, B, B["t"][12] + pd.Timedelta(minutes=3), WT, 1e6, P0), "아직 급등폭 50% 안 내려옴")
        z = run_zone(post_bars(BASE + [(2.5, 3.05, 2.5, 3.0, 5000)]))
        self.assertTrue(z.dead.startswith("고점 돌파"))
        z = run_zone(post_bars(BASE + [(2.4, 2.4, 1.95, 2.0, 5000)]))
        self.assertTrue(z.dead.startswith("급등 시작가"))

    def test_base_entry(self):
        """12/16 C자리 매집: 거래량 봉 안 기다림 - 지지 저점 N분 버팀 · 지지 +x% 안 · 양봉 (BASE 의 k=13 = 거래량 그대로인 봉)"""
        PB = dict(P0, entry="base", base_hold_min=30, base_near_pct=3.0, base_green=True)
        B = post_bars(BASE[:-1] + [(2.43, 2.46, 2.42, 2.45, 1000)])                # 거래량 1배 양봉, 지지 2.40 +2.1%
        z = run_zone(B)
        k = len(BASE) - 1
        t_end = B["t"][k] + pd.Timedelta(minutes=3)                                 # 저점 09:36 -> 10:15 = 39분
        self.assertIsNone(CV.entry_check(z, k, B, t_end, WT, 1e6, PB))
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, P0), "거래량 증가 부족")       # 예전 규칙은 거래량 기다림
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, dict(PB, base_hold_min=45)), "지지 확인 중 (39분 / 45분)")
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, dict(PB, base_near_pct=1.5)), "지지에서 멂 (+2.1%)")
        self.assertIsNone(CV.entry_check(z, k, B, t_end, WT, 1e6, dict(PB, base_near_pct=None)))   # 반값 아래면 어디든
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e4, PB), "거래대금·가격 부족")
        B = post_bars(BASE[:-1] + [(2.46, 2.46, 2.42, 2.44, 1000)])                # 음봉
        z = run_zone(B)
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, PB), "음봉 (지지 확인 안 됨)")
        self.assertIsNone(CV.entry_check(z, k, B, t_end, WT, 1e6, dict(PB, base_green=False)))
        B = post_bars(BASE[:-1] + [(2.43, 2.46, 2.39, 2.45, 1000)])                # 새 저점이면 매집 진입도 안 함
        z = run_zone(B)
        self.assertEqual(CV.entry_check(z, k, B, t_end, WT, 1e6, PB), "지지 저점 깨짐 (새 저점)")

    def test_time_ratio_across_days(self):
        """급등일 15:30 에 저점 -> 다음날 09:45 까지 = 30분 + 15분 = 45분"""
        self.assertEqual(CV.trade_min(at(D, "15:30"), at(T, "09:45"), INFO, WT), 45.0)
        self.assertEqual(CV.trade_min(at(T, "09:36"), at(T, "10:15"), INFO, WT), 39.0)

    def test_reversal_kinds(self):
        B = post_bars([(2.0, 2.2, 1.9, 2.1, 1), (2.1, 2.15, 2.0, 2.05, 1), (2.05, 2.06, 1.95, 1.98, 1)])
        self.assertFalse(CV.reversal("prev_low", 1, B))                            # 2.05 >= 1.9
        self.assertTrue(CV.reversal("prev_low", 2, B))                             # 1.98 < 2.0
        self.assertTrue(CV.reversal("red2", 2, B))
        self.assertFalse(CV.reversal("red2", 1, B))                                # 앞 봉 양봉
        self.assertTrue(CV.reversal("lower", 2, B))
        self.assertTrue(CV.reversal("ema", 2, B, ema=np.array([2.0, 2.0, 2.0])))

    def test_stop(self):
        self.assertAlmostEqual(CV.stop_of(2.5, 2.4, P0), 2.376)                    # 지지 -1%
        self.assertAlmostEqual(CV.stop_of(3.0, 2.4, P0), 2.7)                      # 너무 멀면 체결가 -10%


# 오늘 프리장: 04:00 2.10 에서 시작 -> 04:03 고점 3.00 -> 04:04 2.40 까지 밀림 -> 2.42~2.47 옆으로 (전날 종가 2.00, +50%)
PRE_ROWS = [(2.1, 2.2, 2.05, 2.15, 0), (2.15, 2.2, 2.1, 2.2, 0), (2.2, 2.3, 2.15, 2.25, 0), (2.2, 3.0, 2.2, 2.9, 0),
            (2.9, 2.9, 2.4, 2.45, 0)] + [(2.45, 2.47, 2.42, 2.44, 0)] * 325
PRE_M1 = m1(T, "04:00", PRE_ROWS)


class PreMarket(unittest.TestCase):
    """12/13 사용자 '프리장에서 급등하고 내려오는 얘들도 감시': 오늘 프리장 고가 기준 급등폭 -> 같은 C자리 판단"""

    def test_premarket_1m_only_premarket(self):
        raw = pd.concat([PRE_M1, m1(T, "09:30", [(2.44, 2.46, 2.43, 2.44, 1e4)] * 3)])
        pre = CV.premarket_1m(raw, WT)
        self.assertEqual((len(pre), pre.index[0], pre.index[-1]), (330, at(T, "04:00"), at(T, "09:29")))

    def test_pre_surge_info(self):
        a = CV.pre_surge_info(PRE_M1, 2.0, WT, 30.0)                                # 프리장 첫 가격부터 전날 종가 위 -> S = 전날 종가
        self.assertEqual((a["S"], a["tS"], a["H"], a["tH"], a["Ts"], a["pre"], a["d_close"]),
                         (2.0, at(T, "04:00"), 3.0, at(T, "04:03"), 4.0, True, WT["open"]))
        self.assertEqual(CV.half(a, P0), 2.5)
        b = CV.pre_surge_info(PRE_M1, 2.2, WT, 30.0)                                # 고점 전 프리장 저가 2.05 가 더 낮음
        self.assertEqual((b["S"], b["tS"]), (2.05, at(T, "04:00")))
        self.assertIsNone(CV.pre_surge_info(PRE_M1, 2.5, WT, 30.0))                 # 3.00 < 2.50 x 1.3
        self.assertIsNone(CV.pre_surge_info(PRE_M1.iloc[:0], 2.0, WT, 30.0))
        post = CV.pre_post_bars(PRE_M1, a, P0)
        self.assertEqual((post.index[0], float(post["Volume"].sum()), float(post["Low"].min())), (at(T, "04:06"), 0.0, 2.42))

    def test_volume_from_regular_bars_only(self):
        """프리장 거래량 0 -> 거래량 평균 10봉이 다 정규장 봉일 때부터 (3분봉 10:00 봉)"""
        info = CV.pre_surge_info(PRE_M1, 2.0, WT, 30.0)
        flat, pre_flat, spike = (2.44, 2.46, 2.43, 2.44, 1000), (2.45, 2.47, 2.42, 2.44, 0), (2.44, 2.49, 2.43, 2.48, 3000)
        B = post_bars([pre_flat] * 10 + [flat] * 5 + [spike], start=(T, "09:00"))   # 09:45 봉: 평균 10봉 중 5봉이 프리장
        z = run_zone(B, info)
        self.assertEqual(CV.entry_check(z, 15, B, B["t"][15] + pd.Timedelta(minutes=3), WT, 1e6, P0), "정규장 봉 부족 (프리장 거래량 없음)")
        B = post_bars([pre_flat] * 10 + [flat] * 10 + [spike], start=(T, "09:00"))  # 10:00 봉: 평균 10봉 다 정규장
        z = run_zone(B, info)
        self.assertEqual(CV.trade_min(z.tL, B["t"][20] + pd.Timedelta(minutes=3), info, WT), 63.0)   # 09:00 -> 10:03 (시계 분)
        self.assertIsNone(CV.entry_check(z, 20, B, B["t"][20] + pd.Timedelta(minutes=3), WT, 1e6, P0))


class Exits(unittest.TestCase):
    """czv1_backtest.exit_sim: +10% 전엔 손절·마감만, +10% 뒤 3분봉 하락 전환"""

    def B(self, rows):
        return post_bars(rows)

    def test_wait_then_reversal(self):
        B = self.B([(2.0, 2.1, 1.98, 2.08, 1), (2.08, 2.2, 2.05, 2.18, 1), (2.18, 2.3, 2.15, 2.28, 1),
                    (2.28, 2.29, 2.1, 2.12, 1), (2.11, 2.12, 2.0, 2.05, 1)])
        X, why, t = CB.exit_sim(B, 0, 2.0, 1.9, P0, "prev_low", None)               # +10% = 2.2 (봉 1) -> 봉 3 종가 2.12 < 봉 2 저가 2.15
        self.assertEqual((X, why, t), (2.11, "rev", at(T, "09:42")))
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, P0, "tp", None)[:2], (2.2, "tp"))

    def test_no_exit_before_plus10(self):
        B = self.B([(2.0, 2.1, 1.98, 2.08, 1), (2.08, 2.09, 1.99, 2.0, 1), (2.0, 2.01, 1.95, 1.96, 1)])
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, P0, "prev_low", None)[1], "flat")   # 음봉·저가 이탈이어도 +10% 전이면 기다림

    def test_stop_first(self):
        B = self.B([(2.0, 2.25, 1.85, 2.0, 1), (2.0, 2.1, 1.95, 2.0, 1)])
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, P0, "tp", None)[:2], (1.9, "sl"))   # 같은 봉에 둘 다 -> 손절 먼저
        B = self.B([(2.0, 2.05, 1.95, 2.0, 1), (1.85, 1.9, 1.8, 1.85, 1)])
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, P0, "tp", None)[:2], (1.85, "sl"))  # 시가가 손절 아래 -> 시가

    def test_arm_within_time(self):
        """시험 규칙: 진입 뒤 6분 (3분봉 2개) 안에 +10% 못 닿으면 그 뒤 첫 봉 시가에 정리. 닿았으면 계속 보유"""
        B = self.B([(2.0, 2.1, 1.98, 2.08, 1), (2.08, 2.12, 2.0, 2.1, 1), (2.09, 2.15, 2.05, 2.1, 1), (2.1, 2.3, 2.1, 2.25, 1)])
        P = dict(P0, arm_within_min=6)
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, P, "red1", None), (2.09, "time", at(T, "09:36")))
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, P0, "red1", None)[1], "flat")            # 기본 (끔) 은 그대로
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, dict(P, arm_within_pct=5), "red1", None)[1], "flat")   # +5% (2.10) 닿음 -> 보유
        B = self.B([(2.0, 2.25, 1.98, 2.2, 1), (2.2, 2.3, 2.15, 2.28, 1), (2.28, 2.35, 2.25, 2.3, 1), (2.3, 2.32, 2.2, 2.22, 1)])
        self.assertEqual(CB.exit_sim(B, 0, 2.0, 1.9, P, "red1", None)[:2], (2.22, "rev"))     # 봉 0 에 +10% -> 시간 규칙 없음

    def test_trail(self):
        B = self.B([(2.0, 2.25, 1.98, 2.2, 1), (2.2, 2.5, 2.2, 2.45, 1), (2.45, 2.46, 2.3, 2.35, 1)])
        X, why, _ = CB.exit_sim(B, 0, 2.0, 1.9, P0, "trail", None)                 # 최고 2.5 -> -5% = 2.375
        self.assertEqual(why, "rev")
        self.assertAlmostEqual(X, 2.375)


# ───────── 모의 (vw_live CZPaper · VWLive.cz_*) ─────────
# 급등일 D: 전전날 종가 1.60 -> 09:30 1.80 에서 10:00 고점 3.00 (31분) -> 10:59 2.20 까지 밀림 (반값 2.30 아래) -> 오후 2.22~2.27 옆으로
UP = [(1.79 + 1.2 * i / 30, 1.8 + 1.2 * i / 30, 1.78 if i == 0 else 1.77 + 1.2 * i / 30, 1.8 + 1.2 * i / 30, 1e5) for i in range(31)]
DOWN = [(p + 0.01, p + 0.02, p - 0.02, p, 1e5) for p in np.linspace(2.95, 2.22, 59)]
SIDE = (2.25, 2.27, 2.22, 2.25, 1e4)
DD = m1(D, "09:30", UP + DOWN + [SIDE] * 300)
# 오늘 T: 10:11 까지 옆으로 -> 10:12~10:14 거래량 2배 양봉 위쪽 마감 (신호) -> 10:15~10:20 상승 (+10% 닿음) -> 10:21~10:23 음봉
TT = m1(T, "09:30", [SIDE] * 42
        + [(2.23, 2.24, 2.22, 2.24, 2e4), (2.24, 2.27, 2.23, 2.26, 2e4), (2.26, 2.28, 2.25, 2.275, 2e4)]
        + [(2.28, 2.35, 2.27, 2.34, 2e4), (2.34, 2.45, 2.33, 2.44, 2e4), (2.44, 2.53, 2.43, 2.52, 2e4)]
        + [(2.52, 2.56, 2.50, 2.55, 2e4)] * 3
        + [(2.55, 2.56, 2.48, 2.50, 2e4), (2.50, 2.51, 2.46, 2.47, 2e4), (2.47, 2.48, 2.44, 2.45, 2e4)])


def quote_row(s, px, pc, vol, t=1):
    return dict(symbol=s, regularMarketPrice=px, regularMarketPreviousClose=pc, regularMarketVolume=vol, regularMarketTime=t)


QUOTES = [quote_row("ABC", 2.25, 1.6, 5e6),             # +40.6% · $11M -> 기억
          quote_row("SMALL", 3.0, 2.0, 1e6),           # +50% 인데 거래대금 $3M
          quote_row("OLD", 3.0, 2.0, 9e6, t=0),        # 다른 날 시세
          quote_row("NOTUNI", 3.0, 2.0, 9e6),          # 보통주 목록 밖
          quote_row("CHEAP", 0.8, 0.5, 9e7),           # $1 미만 (+60% · $72M) -> 안 기억 (12/12 밤 잠깐 전체 가격이었다가 다시 $1)
          quote_row("MILD", 2.4, 2.0, 9e6)]            # +20%
UNI = {"ABC": {}, "SMALL": {}, "OLD": {}, "CHEAP": {}, "MILD": {}}


class RealConfig(unittest.TestCase):
    def test_cz_config(self):
        """12/12 백테스트 (3분봉 20일 · 5분봉 41일) 로 고른 설정: 거래량 1.2배 · 매집/급등 시간 1배 · +10% 뒤 첫 음봉.
        버전 = 가격 조건만 (기본 = 양봉·직전 종가 이상 / 매수세 = + 봉 위쪽 마감)"""
        P = CV.cv_cfg(CFG)
        c = CFG["cz"]
        self.assertEqual((c["enabled"], c["title"]), (True, "🎯 C자리 +10"))
        self.assertEqual((P["surge_min_pct"], P["retrace_pct"], P["bar_min"], P["vol_mult"], P["time_ratio_min"], P["exit"],
                          P["arm_pct"], P["sl_buffer_pct"], P["max_risk_pct"], P["max_entries_per_ticker"]),
                         (30.0, 50.0, 3, 1.2, 1.0, "red1", 10.0, 3.0, 10.0, 1))   # 12/12 밤 손절 지지 -1 -> -3%
        self.assertEqual([(v["id"], v.get("entry"), v.get("base_near_pct"), v.get("arm_within_min"), v.get("buy_end_et")) for v in c["variants"]],
                         [("기본180", None, None, 180, "13:00"), ("넓게20", "base", None, 240, "13:00")])
        # 12/23 '모의에 추가해서 지켜보자 겹치는거 지우고': 모의 = 기본 3시간 + 매집 넓게 +20 (같은 매집 진입인 매집 · 매집 3시간 · 매집 넓게는 지움)
        w = c["variants"][1]
        self.assertEqual((w["name"], w["prev_only"], w["exit"], w["arm_pct"], w["base_hold_min"], w["base_green"]),
                         ("매집 넓게 +20", True, "tp", 20.0, 30, False))
        self.assertEqual(P["min_price"], 1.0)                                      # 12/12 밤 전체 가격 -> '1달러 이상으로 바꿔줘'
        self.assertEqual(c["live"], {"enabled": True, "variant": "넓게20", "strategy": "CZ", "name": "🎯 C자리 +20"})  # 12/24 '그거 넣어서 실전매매 돌려보자'
        self.assertEqual(CV.pre_cfg(P), {"enabled": True, "live": False, "surge_min_pct": 30.0, "prefilter_pct": 3.0})  # 전날 급등만 실전
        self.assertIn(c["live"]["variant"], [v["id"] for v in c["variants"]])

    def test_memory_from_quotes(self):
        ep = lambda x: pd.Timestamp(D).date() if x == 1 else pd.Timestamp("2026-11-30").date()
        mem = CV.memory_from_quotes(QUOTES, UNI, pd.Timestamp(D).date(), CV.cv_cfg(CFG), ep)
        self.assertEqual(list(mem), ["ABC"])
        self.assertEqual(mem["ABC"], dict(pc=1.6, close=2.25, chg=40.6, dollar=2.25 * 5e6))
        allp = CV.memory_from_quotes(QUOTES, UNI, pd.Timestamp(D).date(), dict(CV.cv_cfg(CFG), min_price=0.0), ep)
        self.assertEqual(sorted(allp), ["ABC", "CHEAP"])                              # 가격 제한 없으면 $1 미만도


class Flow(unittest.TestCase):
    """VWLive 🎯: 장 전 어제 급등 검색·기억 -> 3분봉 마감마다 신호면 가상 매수 -> +10% 닿음 -> 3분봉 첫 음봉 청산"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sent, self.logs, self.px = [], [], {}
        self.now = None
        self.L = VL.VWLive(CFG4, check=True)                                        # check: A·⚡·실전 기록 안 씀
        self.L.log = self.logs.append
        self.L.queue, self.L.cz_live_file = self.f("q.jsonl"), self.f("live.json")  # 실수로 써도 임시 파일 (실제 신호 파일 아님)
        self.cz = VL.CZPaper(CFG4, log=self.logs.append, state_file=self.f("st.json"), trades_file=self.f("tr.jsonl"),
                             signals_file=self.f("sg.jsonl"), sender=self.sent.append, memory_file=self.f("mem.json"))
        self.cz.start_day(T)
        self.L.cz = self.cz
        self.L.uni = UNI
        self.L.quote = lambda tks, W: {tk: (self.px[tk], "토스") for tk in tks if tk in self.px}
        self.screens = []
        test = self

        class YF:
            EquityQuery = staticmethod(lambda *a: a)

            @staticmethod
            def screen(q, **kw):
                test.screens.append(q)
                return dict(quotes=QUOTES)

        class PB:
            EXCHANGES = ("NMS",)
            epoch_date = staticmethod(lambda x: pd.Timestamp(D).date() if x == 1 else pd.Timestamp("2026-11-30").date())
            _yf = staticmethod(lambda: YF)

            @staticmethod
            def download(tks, **kw):
                if kw.get("period") == "5d":                                       # 급등일 1분봉 (cz_prepare)
                    return {tk: DD for tk in tks if tk == "ABC"}
                return {tk: TT[TT.index <= test.now] for tk in tks if tk == "ABC"}   # 오늘 지금까지 (진행 중 봉 포함)
        self.orig = VL._pb
        VL._pb = lambda: PB

    def tearDown(self):
        VL._pb = self.orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def f(self, name):
        return os.path.join(self.tmp, name)

    def rows(self, name="tr.jsonl"):
        if not os.path.exists(self.f(name)):
            return []
        with open(self.f(name), encoding="utf-8") as fh:
            return [json.loads(x) for x in fh]

    def prep(self, hhmm="09:22"):
        self.now = at(T, hhmm)
        self.L.cz_prepare(self.now, WT)

    def step(self, hhmm, sec=7):
        self.now = at(T, hhmm) + pd.Timedelta(seconds=sec)
        self.L.cz_step(self.now, WT)

    def buy(self):
        self.prep()
        self.px["ABC"] = 2.28
        self.step("10:15")
        return self.cz.open

    def test_prepare_before_open_screens_and_remembers(self):
        self.prep()
        self.assertEqual(len(self.screens), 1)
        m = self.cz.mem["ABC"]
        self.assertEqual(list(self.cz.mem), ["ABC"])
        i = m["info"]
        self.assertEqual((i["S"], i["tS"], i["H"], i["tH"], i["Ts"]), (1.6, WD["open"], 3.0, at(D, "10:00"), 31.0))
        self.assertEqual(m["post_d"].index[0], at(D, "10:03"))                    # 고점 봉 (10:00~10:02) 다음 3분봉부터
        with open(self.f("mem.json"), encoding="utf-8") as fh:                     # 기억 파일 (재시작·다음날용)
            self.assertEqual(list(json.load(fh)), [D])
        self.assertEqual(self.sent, ["🧪 🎯 C자리 +10 · 오늘 감시 (어제 +30% 급등 1종목)\n"
                                     "ABC +41% · 급등 $1.60→$3.00 (31분) · 반값 $2.30"])

    def test_restart_uses_memory_file(self):
        self.prep()
        self.screens.clear()
        cz2 = VL.CZPaper(CFG4, log=self.logs.append, state_file=self.f("st.json"), trades_file=self.f("tr.jsonl"),
                         signals_file=self.f("sg.jsonl"), sender=self.sent.append, memory_file=self.f("mem.json"))
        cz2.start_day(T)
        self.L.cz = cz2
        self.L.cz_prepare(at(T, "11:00"), WT)                                      # 장 중 재시작: 검색 안 하고 파일, 알림 다시 안 보냄
        self.assertEqual((self.screens, list(cz2.mem), cz2.mem_src, len(self.sent)), ([], ["ABC"], "기억 파일", 1))

    def test_no_signal_before_volume_bar(self):
        self.prep()
        self.px["ABC"] = 2.25
        for hh in ("09:57", "10:03", "10:12"):                                    # 옆으로 기는 봉 (거래량 그대로)
            self.step(hh)
        self.assertEqual((self.cz.open, self.rows("sg.jsonl")), ([], []))

    def test_signal_buys_both_versions_one_message(self):
        ps = self.buy()
        self.assertEqual([p["v"] for p in ps], ["기본", "매수세", "기본180", "매수세180"])
        p = ps[0]
        E = 2.28 * 1.002                                                             # 슬리피지 0.2% ($1~5)
        self.assertAlmostEqual(p["E"], E)
        self.assertEqual((p["SL"], p["TP"], p["armed"], p["t_in"]), (2.13, FC.round_near(E * 1.1), False, FC.iso(at(T, "10:15") + pd.Timedelta(seconds=7))))
        f = p["feat"]
        self.assertEqual((f["bar"], f["L"], f["M"], f["tL"], f["Ta"], f["volx"], f["close_pos"]),
                         ("10:12", 2.2, 2.3, "12/01 10:57", 348.0, 2.0, 0.92))
        m = FC.money
        self.assertEqual((ps[2]["arm_by"], ps[2]["need"], ps[2]["reached"], "arm_by" in ps[0]), (FC.iso(at(T, "13:15", 7)), p["TP"], False, False))
        self.assertEqual(self.sent[-1], f"🧪 🎯 C자리 +10 · ABC 매수 {m(E)} (기본·매수세·기본 3시간·매수세 3시간)\n"
                                        f"손절 $2.13 ({(2.13 / E - 1) * 100:+.1f}%, 지지 $2.20 아래) · +10% {m(p['TP'])} 닿은 뒤 3분봉 첫 음봉에 청산\n"
                                        f"어제 $1.60→$3.00 급등 (31분) · 반값 $2.30 · 매집 348분 (11.2배) · 거래량 2.0배\n"
                                        f"3시간 버전: 뉴욕 13:15 까지 +10% 못 가면 정리")
        (row,) = self.rows("sg.jsonl")
        self.assertEqual((row["tk"], row["decide"]), ("ABC", {"기본": "매수", "매수세": "매수", "기본180": "매수", "매수세180": "매수"}))

    def test_one_entry_per_ticker(self):
        self.buy()
        post = pd.concat([self.cz.mem["ABC"]["post_d"], CV.to_bars(TT[TT.index < at(T, "10:15")], 3)])
        self.assertEqual(self.cz.check_bar("ABC", post, WT, at(T, "10:12")), [])  # 같은 봉이 다시 와도 (재시작 등) 안 삼

    def test_arm_then_first_red_bar_exits(self):
        self.buy()
        self.cz.bar_check(at(T, "10:18", 6), {"ABC": TT[TT.index < at(T, "10:18")]})   # 10:17 1분봉 고가 2.53 >= +10%
        self.assertEqual([(p["armed"], p.get("reached")) for p in self.cz.open], [(True, None)] * 2 + [(True, True)] * 2)
        self.assertEqual(self.cz.open[0]["t_arm"], FC.iso(at(T, "10:17")))
        self.px["ABC"] = 2.54
        self.step("10:18")                                                         # 10:15 봉 양봉 -> 보유
        self.step("10:21")                                                         # 10:18 봉 양봉 -> 보유
        self.assertEqual(len(self.cz.open), 4)
        self.px["ABC"] = 2.45
        self.step("10:24")                                                         # 10:21 봉 음봉 -> 지금 가격으로 청산
        self.assertEqual(self.cz.open, [])
        rs = self.rows()
        self.assertEqual([(r["v"], r["why"], r["X"]) for r in rs], [(v, "tp", round(2.45 * 0.998, 6)) for v in ["기본", "매수세", "기본180", "매수세180"]])
        self.assertTrue(self.sent[-1].startswith(f"🧪 🎯 C자리 +10 · ABC 익절 🟢 {rs[0]['ret']:+.1f}% (기본)"))

    def test_red_bar_before_plus10_holds(self):
        self.buy()
        self.px["ABC"] = 2.45
        self.step("10:24")                                                         # 음봉이어도 +10% 전이면 기다림
        self.assertEqual(len(self.cz.open), 4)

    def test_tick_arms_and_stops(self):
        self.buy()
        p = self.cz.open[0]
        self.cz.tick(at(T, "10:16"), WT, lambda tks, W: {"ABC": (p["TP"], "토스")}, force=True)
        self.assertEqual(([x["armed"] for x in self.cz.open], self.rows()), ([True] * 4, []))   # 닿기만 하고 청산 안 함
        self.cz.tick(at(T, "10:30"), WT, lambda tks, W: {"ABC": (2.12, "토스")}, force=True)
        self.assertEqual([r["why"] for r in self.rows()], ["sl"] * 4)          # 손절은 +10% 닿은 뒤에도 그대로

    def test_stop_by_1m_low(self):
        self.buy()
        b = m1(T, "10:15", [(2.28, 2.30, 2.20, 2.25, 1e4), (2.25, 2.26, 2.10, 2.11, 1e4)])
        self.cz.bar_check(at(T, "10:17", 6), {"ABC": b.iloc[:1]})                  # 진입한 분 봉은 안 봄
        self.assertEqual(len(self.cz.open), 4)
        self.cz.bar_check(at(T, "10:17", 6), {"ABC": b})
        self.assertEqual([(r["why"], r["X"]) for r in self.rows()], [("sl", round(2.13 * 0.998, 6))] * 4)

    def test_day_end(self):
        self.buy()
        self.cz.day_end(WT["flat"], WT, lambda tks, W: {"ABC": (2.30, "토스")})
        self.assertEqual([r["why"] for r in self.rows()], ["flat"] * 4)
        self.assertEqual(self.sent[-1].split("\n")[:4],
                         ["🧪 🎯 C자리 +10 · 12/02 결과", "어제 +30% 급등 기억 1종목 (ABC)", "C자리 신호 1건 · 매수 1건", "[기본]"])

    def test_day_end_quiet(self):
        self.prep()
        self.cz.day_end(WT["flat"], WT, lambda tks, W: {})
        self.assertEqual(self.sent[-1].split("\n")[:3], ["🧪 🎯 C자리 +10 · 12/02 결과", "어제 +30% 급등 기억 1종목 (ABC)", "오늘 C자리 신호 없음"])

    def test_three_hour_version_exits_if_never_plus10(self):
        """3시간 버전만: 진입 (10:15:07) 뒤 3시간 동안 +10% 에 한 번도 못 닿으면 13:15:07 현재가로 정리, 기본 버전은 계속 보유"""
        self.buy()
        q = lambda px: (lambda tks, W: {"ABC": (px, "토스")})
        self.cz.tick(at(T, "13:15", 6), WT, q(2.40), force=True)
        self.assertEqual(len(self.cz.open), 4)
        self.cz.tick(at(T, "13:15", 7), WT, q(2.40), force=True)
        self.assertEqual([p["v"] for p in self.cz.open], ["기본", "매수세"])
        self.assertEqual([(r["v"], r["why"], r["X"]) for r in self.rows()], [(v, "time", round(2.40 * 0.998, 6)) for v in ("기본180", "매수세180")])
        self.assertTrue(self.sent[-1].startswith(f"🧪 🎯 C자리 +10 · ABC 시간 청산 🟢 {self.rows()[0]['ret']:+.1f}% (기본 3시간)"))

    def test_three_hour_version_keeps_after_plus10(self):
        self.buy()
        self.cz.bar_check(at(T, "10:18", 6), {"ABC": TT[TT.index < at(T, "10:18")]})   # 10:17 에 +10% 닿음
        self.cz.tick(at(T, "13:30"), WT, lambda tks, W: {"ABC": (2.40, "토스")}, force=True)
        self.assertEqual((len(self.cz.open), self.rows()), (4, []))               # 닿았으면 시간 정리 없음 (기본과 같이 음봉 청산 대기)

    def test_three_hour_version_by_1m_bar(self):
        """현재가 확인이 끊겼어도 1분봉으로: 마감 시각 (13:15:07) 뒤 첫 봉 (13:16) 시가"""
        self.buy()
        b = m1(T, "13:14", [(2.30, 2.32, 2.28, 2.31, 1e4)] * 2 + [(2.33, 2.35, 2.30, 2.34, 1e4)])
        self.cz.bar_check(at(T, "13:17", 6), {"ABC": b})
        self.assertEqual([(r["v"], r["why"], r["X"]) for r in self.rows()], [(v, "time", round(2.33 * 0.998, 6)) for v in ("기본180", "매수세180")])
        self.assertEqual(len(self.cz.open), 2)

    def test_papers_include_cz(self):
        self.assertIn(self.cz, self.L.papers())

    def test_check_mode_writes_no_live_files(self):
        self.buy()
        self.assertTrue(any("🔴 [실전 C자리] ABC 신호 → 봇" in x for x in self.logs))
        self.assertFalse(os.path.exists(self.f("q.jsonl")) or os.path.exists(self.f("live.json")))


class LiveCZ(unittest.TestCase):
    """12/12 밤 사용자 '실전매매 두가지로 · 20% · 최대 5개': 실전 버전 (기본 3시간) 이 사는 봉 -> 신호 파일에 strategy=CZ (종목당 하루 한 번),
    +10% 닿은 뒤 3분봉 첫 음봉 / 3시간 안에 +10% 못 감 -> CZ_EXIT (bot.py -> monitor.py 시장가 매도). 임시 신호 파일만 씀"""
    setUp, tearDown, f, prep, step, buy = Flow.setUp, Flow.tearDown, Flow.f, Flow.prep, Flow.step, Flow.buy

    def q(self, notice=False):
        """신호 파일 줄 (기본 = 매매 신호·청산 요청, notice=True = 감시 알림만)"""
        if not os.path.exists(self.f("q.jsonl")):
            return []
        with open(self.f("q.jsonl"), encoding="utf-8") as fh:
            return [r for r in map(json.loads, fh) if (r["strategy"] == "NOTICE") == notice]

    def test_watch_list_notice_before_open(self):
        """12/12 밤 '감시 종목 생기면 바로바로 알람': 장 전 감시 목록 한 번 (🔴). ABC 는 어제 이미 반값 아래 -> ⏳ 따로 안 보냄"""
        self.L.check = False
        self.prep()
        (n,) = self.q(notice=True)
        self.assertEqual((n["src"], n["kind"], n["tk"]), ("CZ", "watch", "ABC"))
        self.assertEqual(n["text"], "👀 🎯 C자리 오늘 감시 1종목 (어제 +30% 급등)\n"
                                    "• <b>ABC</b> 어제 +41% · 반값 $2.30 · 이미 매집 구간 (지지 $2.20)\n"
                                    "반값 아래에서 거래량 1.2배 양봉 나오면 매수 (한국 23:30~05:00)")
        self.assertEqual(self.live()["zone"], ["ABC"])
        self.px["ABC"] = 2.25
        self.step("10:03")
        self.assertEqual(len(self.q(notice=True)), 1)

    def test_zone_notice_once(self):
        self.L.check = False
        self.prep()
        self.L.cz_zone_seen.clear()
        post = self.cz.mem["ABC"]["post_d"]
        self.L.cz_zone_notice("ABC", post.iloc[:3], at(T, "10:03", 6), WT)   # 아직 반값 위 -> 없음
        self.L.cz_zone_notice("ABC", post, at(T, "10:03", 6), WT)
        self.L.cz_zone_notice("ABC", post, at(T, "10:06", 6), WT)
        ns = self.q(notice=True)[1:]
        self.assertEqual([(n["kind"], n["tk"]) for n in ns], [("zone", "ABC")])
        self.assertEqual(ns[0]["text"], "⏳ 🎯 C자리 매집 구간 · <b>ABC</b> $2.25\n어제 +41% 급등의 반값 $2.30 아래로 내려옴 · 지지 $2.20\n"
                                        "지지 안 깨고 31분 넘게 버틴 뒤 거래량 1.2배 양봉 나오면 매수 (손절 지지 -3%)")

    def live(self):
        with open(self.f("live.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def go(self):
        self.L.check = False                                                       # 신호 파일 = setUp 의 임시 파일
        self.buy()

    def test_signal_written_once(self):
        self.go()
        (r,) = self.q()
        self.assertEqual((r["strategy"], r["tk"], r["px"], r["L"], r["SL"], r["variant"], r["bar"], r["block"]),
                         ("CZ", "ABC", 2.28, 2.2, 2.13, "기본180", "10:12", None))      # 손절 max(2.2 -3%, 2.28 -10%)
        self.assertEqual(r["plan"], dict(kind="cz", L=2.2, sl_buffer_pct=3.0, max_risk_pct=10.0, arm_pct=10.0, arm_within_min=180.0,
                                         need_pct=10.0, bar_min=3))
        lv = self.live()
        self.assertEqual(lv["day"], T)
        x = lv["pos"]["ABC"]
        self.assertEqual((x["arm"], x["need"], x["arm_by"], x["armed"], x["done"]), (2.51, 2.51, FC.iso(at(T, "13:15", 7)), False, None))
        L2 = VL.VWLive(CFG4, check=True)                                              # 재시작: 같은 종목 다시 안 냄
        L2.log, L2.queue, L2.cz_live_file, L2.cz, L2.uni = self.logs.append, self.f("q.jsonl"), self.f("live.json"), self.cz, UNI
        L2.check = False
        L2.cz_prepare(at(T, "11:00"), WT)
        self.assertEqual(list(L2.cz_lv), ["ABC"])
        self.assertIsNone(L2.cz_live_signal("ABC", self.cz.open[0]["feat"], 2.3, "토스", at(T, "11:00")))
        self.assertEqual(len(self.q()), 1)

    def test_arm_then_first_red_bar_requests_exit(self):
        self.go()
        self.px["ABC"] = 2.54
        self.step("10:18")                                                         # 10:17 고가 2.53 >= 2.51 닿음, 10:15 봉 양봉
        self.assertEqual((self.live()["pos"]["ABC"]["armed"], self.live()["pos"]["ABC"]["t_arm"]), (True, FC.iso(at(T, "10:17"))))
        self.step("10:21")                                                         # 10:18 봉 양봉
        self.assertEqual(len(self.q()), 1)
        self.px["ABC"] = 2.45
        self.step("10:24")                                                         # 10:21 봉 음봉 -> 청산 요청
        r = self.q()[-1]
        self.assertEqual((r["strategy"], r["tk"], r["kind"], r["why"], r["t_in"]),
                         ("CZ_EXIT", "ABC", "cz_red", "+10% 뒤 3분봉 음봉 (뉴욕 10:21)", FC.iso(at(T, "10:15", 7))))
        self.assertEqual(self.live()["pos"]["ABC"]["done"], "cz_red")
        self.step("10:27")
        self.assertEqual(len(self.q()), 2)                                         # 한 번만

    def test_red_bar_before_arm_holds(self):
        self.go()
        b = m1(T, "10:15", [(2.28, 2.30, 2.25, 2.26, 1e4)] * 6)
        self.L.cz_live_track(at(T, "10:21", 6), {"ABC": b}, {"ABC": CV.to_bars(b, 3)}, at(T, "10:18"))
        self.assertEqual((len(self.q()), self.L.cz_lv["ABC"]["armed"]), (1, False))

    def test_three_hours_without_plus10_requests_exit(self):
        """진입 10:15:07 -> 13:15:07 까지 +10% (2.51) 못 닿음 -> 정리 요청. 마감 뒤 봉 (13:16 고가 2.60) 은 안 셈 (백테스트·모의와 같음)"""
        self.go()
        b = m1(T, "10:16", [(2.30, 2.40, 2.28, 2.35, 1e4)]).combine_first(m1(T, "13:16", [(2.40, 2.60, 2.40, 2.55, 1e4)]))
        self.L.cz_live_track(at(T, "13:15", 6), {"ABC": b}, {}, at(T, "13:12"))
        self.assertEqual(len(self.q()), 1)
        self.L.cz_live_track(at(T, "13:18", 7), {"ABC": b}, {}, at(T, "13:15"))
        r = self.q()[-1]
        self.assertEqual((r["strategy"], r["kind"], r["why"]), ("CZ_EXIT", "cz_time", "3시간 안에 +10% 못 감"))
        self.assertEqual((self.L.cz_lv["ABC"]["reached"], self.live()["pos"]["ABC"]["done"]), (False, "cz_time"))

    def test_reached_in_time_no_time_exit(self):
        self.go()
        b = m1(T, "10:16", [(2.30, 2.52, 2.28, 2.35, 1e4)])
        self.L.cz_live_track(at(T, "13:18", 7), {"ABC": b}, {}, at(T, "13:15"))
        self.assertEqual((len(self.q()), self.L.cz_lv["ABC"]["armed"]), (1, True))   # 닿았으면 음봉 청산만 기다림

    def test_live_off_no_signal(self):
        self.L.check, self.L.cz_live = False, None
        self.buy()
        self.assertEqual((self.q(), len(self.cz.open)), ([], 4))                   # 모의는 그대로


# 프리장 급등 PRE 의 오늘 정규장: 09:59 까지 옆으로 -> 10:00~10:02 거래량 2배 양봉 (신호) -> 위로
PT = m1(T, "09:30", [(2.44, 2.46, 2.43, 2.44, 1e4)] * 30 + [(2.44, 2.49, 2.43, 2.48, 2e4)] * 3 + [(2.48, 2.50, 2.47, 2.49, 1e4)] * 10)
PRE_QUOTES = [dict(symbol="PRE", regularMarketPrice=2.0, regularMarketTime=1, preMarketPrice=2.44),    # 장 전: 전날 종가 2.00, 프리장 +22%
              dict(symbol="FLAT", regularMarketPrice=2.0, regularMarketTime=1, preMarketPrice=2.02),   # +1% -> 후보 아님
              dict(symbol="ABC", regularMarketPrice=2.25, regularMarketTime=1, preMarketPrice=2.40)]   # 어제 급등으로 이미 감시


class PreFlow(unittest.TestCase):
    """12/13 사용자 '프리장에서 급등하고 내려오는 얘들도 감시' + '실전매매에 적용': 장 전 전 종목 시세 -> 프리장 1분봉 고가 +30% ->
    감시 추가 (모의·실전 같이) -> 정규장 봉 10개 뒤부터 같은 C자리 신호. 임시 파일만 씀"""
    f, prep, step, q, live = Flow.f, Flow.prep, Flow.step, LiveCZ.q, LiveCZ.live

    def setUp(self):
        Flow.setUp(self)
        self.L.uni = dict(UNI, PRE={}, FLAT={})
        self.pre_screens = []
        test = self
        base = VL._pb()

        class PB2:
            EXCHANGES, epoch_date, _yf = base.EXCHANGES, base.epoch_date, base._yf

            @staticmethod
            def screen_all():
                test.pre_screens.append(1)
                return PRE_QUOTES, None

            @staticmethod
            def download(tks, **kw):
                if kw.get("prepost"):                                              # 프리장 포함 1분봉 (cz_pre_add)
                    return {tk: PRE_M1 for tk in tks if tk == "PRE"}
                if kw.get("period") == "5d":
                    return {tk: DD for tk in tks if tk == "ABC"}
                src = {"ABC": TT, "PRE": PT}
                return {tk: src[tk][src[tk].index <= test.now] for tk in tks if tk in src}
        VL._pb = lambda: PB2

    def tearDown(self):
        Flow.tearDown(self)

    def pre(self, **kw):
        self.cz.P = dict(self.cz.P, pre=dict(self.cz.P["pre"], **kw))

    def test_prepare_adds_premarket_surge(self):
        self.prep()
        self.assertEqual((list(self.cz.mem), len(self.pre_screens)), (["ABC", "PRE"], 1))
        m = self.cz.mem["PRE"]
        self.assertEqual((m["src"], m["chg"], m["info"]["S"], m["info"]["H"], m["info"]["Ts"]), ("pre", 50.0, 2.0, 3.0, 4.0))
        with open(self.f("mem.json"), encoding="utf-8") as fh:
            mem = json.load(fh)
        self.assertEqual((list(mem), mem[f"{T} pre"]), ([D, f"{T} pre"], {"PRE": {"pc": 2.0, "chg": 50.0}}))
        self.assertEqual(self.sent, ["🧪 🎯 C자리 +10 · 오늘 감시 (어제 +30% 급등 1종목 · 오늘 프리장 +30% 급등 1종목)\n"
                                     "ABC +41% · 급등 $1.60→$3.00 (31분) · 반값 $2.30\n"
                                     "PRE 프리장 +50% · 급등 $2.00→$3.00 (4분) · 반값 $2.50"])

    def test_live_watch_notice_lists_premarket(self):
        self.pre(live=True)
        self.L.check = False
        self.prep()
        (n,) = self.q(notice=True)
        self.assertEqual((n["kind"], n["tk"]), ("watch", "ABC,PRE"))
        self.assertEqual(n["text"], "👀 🎯 C자리 오늘 감시 2종목 (어제 +30% 급등 · 오늘 프리장 +30% 급등)\n"
                                    "• <b>ABC</b> 어제 +41% · 반값 $2.30 · 이미 매집 구간 (지지 $2.20)\n"
                                    "• <b>PRE</b> 오늘 프리장 +50% · 반값 $2.50 · 이미 매집 구간 (지지 $2.42)\n"
                                    "반값 아래에서 거래량 1.2배 양봉 나오면 매수 (한국 23:30~05:00)\n"
                                    "프리장 급등 종목은 한국 00:03 부터 (프리장 거래량을 몰라 정규장 봉으로 비교)")
        self.L.cz_zone_seen.clear()
        self.L.cz_zone_notice("PRE", self.cz.mem["PRE"]["post_d"], at(T, "10:03", 6), WT)
        self.assertEqual(self.q(notice=True)[-1]["text"].split("\n")[1:],
                         ["오늘 프리장 +50% 급등의 반값 $2.50 아래로 내려옴 · 지지 $2.42",
                          "지지 안 깨고 4분 넘게 버틴 뒤 거래량 1.2배 양봉 나오면 매수 (손절 지지 -3% · 한국 00:03 부터)"])

    def test_live_off_notices_say_paper_only(self):
        self.pre(live=False)
        self.L.check = False
        self.prep()
        (n,) = self.q(notice=True)
        self.assertEqual(n["text"].split("\n")[2:], ["• <b>PRE</b> 오늘 프리장 +50% · 반값 $2.50 · 이미 매집 구간 (지지 $2.42) · 모의만",
                                                     "반값 아래에서 거래량 1.2배 양봉 나오면 매수 (한국 23:30~05:00)",
                                                     "프리장 급등 종목은 실전 매수 꺼둠 (백테스트 손해) - 알림·모의만"])
        self.L.cz_zone_seen.clear()
        self.L.cz_zone_notice("PRE", self.cz.mem["PRE"]["post_d"], at(T, "10:03", 6), WT)
        self.assertEqual(self.q(notice=True)[-1]["text"].split("\n")[2],
                         "지지 안 깨고 4분 넘게 버틴 뒤 거래량 1.2배 양봉 나오면 모의 매수만 (프리장 급등은 실전 매수 꺼둠)")

    def test_premarket_signal_goes_live(self):
        self.pre(live=True)
        self.L.check = False
        self.prep()
        self.px.update(ABC=2.25, PRE=2.48)
        self.step("10:00")                                                         # 09:57 봉까지는 옆으로
        self.assertEqual(self.q(), [])
        self.step("10:03")                                                         # 10:00 봉 거래량 2배 양봉
        (r,) = self.q()
        self.assertEqual((r["strategy"], r["tk"], r["surge"], r["chg_d"], r["L"], r["SL"], r["S"], r["H"], r["M"], r["bar"]),
                         ("CZ", "PRE", "pre", 50.0, 2.42, 2.35, 2.0, 3.0, 2.5, "10:00"))
        self.assertEqual([p["tk"] for p in self.cz.open], ["PRE"] * 4)
        self.assertIn("오늘 프리장 $2.00→$3.00 급등 (4분) · 반값 $2.50 · 매집 357분", self.sent[-1])

    def test_restart_uses_saved_premarket(self):
        self.prep()
        cz2 = VL.CZPaper(CFG4, log=self.logs.append, state_file=self.f("st.json"), trades_file=self.f("tr.jsonl"),
                         signals_file=self.f("sg.jsonl"), sender=self.sent.append, memory_file=self.f("mem.json"))
        cz2.start_day(T)
        self.L.cz = cz2
        self.L.cz_prepare(at(T, "11:00"), WT)                                      # 장 중 재시작: 전 종목 시세 다시 안 봄
        self.assertEqual((len(self.pre_screens), list(cz2.mem), cz2.mem["PRE"]["src"]), (1, ["ABC", "PRE"], "pre"))

    def test_premarket_live_off_paper_only(self):
        self.pre(live=False)
        self.L.check = False
        self.prep()
        self.px.update(ABC=2.25, PRE=2.48)
        self.step("10:03")
        self.assertEqual((self.q(), [p["tk"] for p in self.cz.open]), ([], ["PRE"] * 4))

    def test_premarket_off(self):
        self.pre(enabled=False)
        self.prep()
        self.assertEqual((list(self.cz.mem), self.pre_screens), (["ABC"], []))


MAEJIP = dict(id="매집", name="매집", entry="base", base_hold_min=30, base_near_pct=5.0, base_green=True, tp_pct=10.0, sl_pct=10.0, hold_min=0)


class BaseFlow(unittest.TestCase):
    """12/16 사용자 'C자리 매집으로 바꿔줘' -> 12/23 진짜 설정 = 모의 기본 3시간 + 매집 넓게 +20 (실전 꺼짐). 매집 진입은 거래량 봉을 안 기다리고
    지지 (2.20, 어제 10:57) 가 30분 넘게 버틴 반값 아래 옆으로 기는 봉에서 삼. 매집 넓게 +20 = 어제 급등만 · +20% 닿으면 바로 익절 ·
    4시간 안에 못 가면 정리 (12/23 백테스트). 임시 파일만"""
    f, prep, step, q, live, rows = Flow.f, Flow.prep, Flow.step, LiveCZ.q, LiveCZ.live, Flow.rows

    def setUp(self):
        Flow.setUp(self)
        self.L = VL.VWLive(CFG, check=True)
        self.L.log = self.logs.append
        self.L.queue, self.L.cz_live_file = self.f("q.jsonl"), self.f("live.json")
        self.cz = VL.CZPaper(CFG, log=self.logs.append, state_file=self.f("st.json"), trades_file=self.f("tr.jsonl"),
                             signals_file=self.f("sg.jsonl"), sender=self.sent.append, memory_file=self.f("mem.json"))
        self.cz.start_day(T)
        self.L.cz, self.L.uni = self.cz, UNI
        self.L.quote = lambda tks, W: {tk: (self.px[tk], "토스") for tk in tks if tk in self.px}

    def tearDown(self):
        Flow.tearDown(self)

    def test_base_versions_buy_sideways_bar_without_volume(self):
        self.L.check = False
        self.prep()
        self.px["ABC"] = 2.25
        self.step("09:57")                                                         # 거래대금 $500k 넘은 첫 봉 (09:54~09:57, 옆으로)
        self.assertEqual([p["v"] for p in self.cz.open], ["넓게20"])                  # 기본 3시간은 거래량 기다림
        (r,) = self.q()                                                            # 12/24~ 실전 = 매집 넓게 +20 -> 같은 봉에 실전 신호
        self.assertEqual((r["strategy"], r["tk"], r["px"], r["variant"], r["entry"], r["SL"]), ("CZ", "ABC", 2.25, "넓게20", "base", 2.13))
        self.assertEqual(r["plan"], dict(kind="cz", L=2.2, sl_buffer_pct=3.0, max_risk_pct=10.0, arm_pct=20.0, arm_within_min=240.0,
                                         need_pct=20.0, bar_min=3, exit="tp", tp_pct=20.0))  # monitor.py 가 체결가 +20% 익절 조건주문
        x = self.live()["pos"]["ABC"]
        self.assertEqual((x["tp"], x["arm"], x["need"], x["arm_by"]), (True, 2.7, 2.7, FC.iso(at(T, "13:57", 7))))
        p = self.cz.open[0]
        f = p["feat"]
        self.assertEqual((f["entry"], f["near"], f["Ta"], f["volx"]), ("base", 2.27, 330.0, 1.0))
        self.assertEqual((p["exit"], p["TP"], p["SL"], p["need"], p["arm_by"]), ("tp", 2.71, 2.13, 2.71, at(T, "13:57", 7).isoformat()))
        self.assertIn("어제 $1.60→$3.00 급등 (31분) · 반값 $2.30 · 지지 330분 버팀 · 지지 +2.3% 에서 매집 매수", self.sent[-1])
        self.assertIn("손절 $2.13 (-5.5%, 지지 $2.20 아래) · +20% $2.71 닿으면 바로 익절", self.sent[-1])
        self.assertIn("4시간 버전: 뉴욕 13:57 까지 +20% 못 가면 정리", self.sent[-1])

    def buy20(self):
        self.L.check = False
        self.prep()
        self.px["ABC"] = 2.25
        self.step("09:57")
        (p,) = self.cz.open
        return p

    def test_wide20_takes_profit_at_20pct(self):
        """+20% 전엔 안 팔고 (음봉 안 기다림 · '익절 감시' 없음), 닿으면 익절가에 바로 청산 (백테스트 exit_sim 'tp')"""
        p = self.buy20()
        self.cz.tick(at(T, "10:30"), WT, lambda tks, W: {"ABC": (2.60, "토스")}, force=True)
        self.assertEqual((len(self.cz.open), p.get("armed")), (1, False))
        self.cz.tick(at(T, "10:40"), WT, lambda tks, W: {"ABC": (2.72, "토스")}, force=True)
        self.assertEqual(self.cz.open, [])
        self.assertEqual([(r["v"], r["why"], r["X"]) for r in self.rows()], [("넓게20", "tp", round(2.71 * 0.998, 6))])

    def test_wide20_bar_high_hits_tp(self):
        """현재가 사이 1분봉 고가가 +20% 닿음 -> 익절가에 청산 (갭 위로 열려도 익절가, 백테스트와 같음)"""
        p = self.buy20()
        idx = pd.date_range(at(T, "09:58"), periods=3, freq="1min")
        b = pd.DataFrame(dict(Open=[2.26, 2.40, 2.75], High=[2.30, 2.50, 2.80], Low=[2.24, 2.38, 2.70], Close=[2.28, 2.45, 2.78]), index=idx)
        self.cz.bar_check(at(T, "10:01", 6), {"ABC": b.iloc[:2]})
        self.assertEqual(len(self.cz.open), 1)
        self.cz.bar_check(at(T, "10:01", 6), {"ABC": b})
        self.assertEqual([(r["v"], r["why"], r["X"]) for r in self.rows()], [("넓게20", "tp", round(p["TP"] * 0.998, 6))])

    def test_wide20_time_exit_after_4h(self):
        self.buy20()
        self.cz.tick(at(T, "13:50"), WT, lambda tks, W: {"ABC": (2.40, "토스")}, force=True)
        self.assertEqual(len(self.cz.open), 1)
        self.cz.tick(at(T, "13:58"), WT, lambda tks, W: {"ABC": (2.40, "토스")}, force=True)
        self.assertEqual([(r["v"], r["why"], r["X"]) for r in self.rows()], [("넓게20", "time", round(2.40 * 0.998, 6))])

    def test_live20_no_red_bar_exit_after_20pct(self):
        """실전 +20: +20% 닿아도 3분봉 음봉 청산 요청 안 함 (익절은 토스 조건주문), 시간 정리도 안 함"""
        self.buy20()
        b = m1(T, "09:58", [(2.30, 2.75, 2.28, 2.70, 1e4), (2.70, 2.71, 2.40, 2.42, 1e4), (2.42, 2.43, 2.30, 2.31, 1e4)])
        self.L.cz_live_track(at(T, "10:01", 6), {"ABC": b}, {"ABC": CV.to_bars(b, 3)}, at(T, "09:57"))
        x = self.L.cz_lv["ABC"]
        self.assertEqual((x["reached"], x["armed"], x["done"], len(self.q())), (True, False, None, 1))
        self.L.cz_live_track(at(T, "14:00", 6), {"ABC": b}, {"ABC": CV.to_bars(b, 3)}, at(T, "13:57"))
        self.assertEqual(len(self.q()), 1)

    def test_live20_time_exit_after_4h(self):
        """진입 09:57:07 -> 13:57:07 까지 +20% (2.70) 못 닿음 -> CZ_EXIT cz_time (+10% 은 넘었어도)"""
        self.buy20()
        b = m1(T, "09:58", [(2.30, 2.60, 2.28, 2.55, 1e4)])
        self.L.cz_live_track(at(T, "13:54", 6), {"ABC": b}, {}, at(T, "13:51"))
        self.assertEqual(len(self.q()), 1)
        self.L.cz_live_track(at(T, "13:57", 8), {"ABC": b}, {}, at(T, "13:54"))
        r = self.q()[-1]
        self.assertEqual((r["strategy"], r["tk"], r["kind"], r["why"]), ("CZ_EXIT", "ABC", "cz_time", "4시간 안에 +20% 못 감"))
        self.assertEqual(self.live()["pos"]["ABC"]["done"], "cz_time")

    def test_wide20_skips_premarket_surge(self):
        """어제 급등만: 오늘 프리장 급등 종목이면 매집 넓게 +20 은 안 삼"""
        self.L.check = False
        self.prep()
        self.cz.mem["ABC"]["src"] = "pre"
        self.px["ABC"] = 2.25
        self.step("09:57")
        self.assertEqual(self.cz.open, [])

    def test_wide20_ignores_red_bar_exit(self):
        """+20% 고정 익절 버전은 3분봉 음봉 청산 (bar_exit) 대상이 아님"""
        p = self.buy20()
        p["armed"], p["t_arm"] = True, at(T, "09:57", 7).isoformat()                # 억지로 '닿음' 상태여도
        self.cz.bar_exit(at(T, "10:03", 6), {"ABC": self.cz.mem["ABC"]["post_d"]}, self.cz.mem["ABC"]["post_d"].index[-1],
                         lambda tks, W: {"ABC": (2.20, "토스")}, WT)
        self.assertEqual(len(self.cz.open) + len(self.rows()), 1)

    def test_describe(self):
        self.assertEqual(self.cz.exit_text(self.cz.variants[1]),
                         "어제 급등만 · 반값 아래 지지 30분 버팀 매수 (거래량 안 기다림) · +20% 익절 · 손절 지지 -3% (최대 -10%)"
                         " · 4시간 안에 +20% 못 가면 정리 · 새 매수 뉴욕 13:00 까지")
        self.assertEqual(self.cz.exit_text(dict(MAEJIP, arm_within_min=180, base_near_pct=None, base_green=False)),
                         "반값 아래 지지 30분 버팀 매수 (거래량 안 기다림) · +10% 뒤 3분봉 첫 음봉 · 손절 지지 -3% (최대 -10%)"
                         " · 3시간 안에 +10% 못 가면 정리")                       # 예전 매집 넓게 (+10 뒤 음봉) 문구 그대로

    def test_live_switched_to_base(self):
        """사용자가 실전도 매집으로 하라면 live.variant = 매집: 알림 문구 · 실전 신호 (entry base, near)"""
        cfg = dict(CFG, cz=dict(CFG["cz"], variants=CFG["cz"]["variants"] + [MAEJIP]))   # 12/23~ 진짜 설정엔 매집 버전 없음 -> 넣어서
        self.cz = VL.CZPaper(cfg, log=self.logs.append, state_file=self.f("st.json"), trades_file=self.f("tr.jsonl"),
                             signals_file=self.f("sg.jsonl"), sender=self.sent.append, memory_file=self.f("mem.json"))
        self.cz.start_day(T)
        self.L.cz = self.cz
        self.L.cz_live = dict(CFG["cz"]["live"], enabled=True, variant="매집")       # 12/18~ 진짜 설정은 C자리 실전 꺼짐
        self.L.check = False
        self.prep()
        (n,) = self.q(notice=True)
        self.assertEqual(n["text"].split("\n")[-1], "반값 아래 지지 30분 버티고 지지 +5% 안에서 양봉이면 매수 · 손절 지지 -3% (한국 23:30~05:00)")
        self.L.cz_zone_seen.clear()
        self.L.cz_zone_notice("ABC", self.cz.mem["ABC"]["post_d"], at(T, "09:33", 6), WT)
        self.assertEqual(self.q(notice=True)[-1]["text"].split("\n")[2],
                         "지지 안 깨고 30분 버티고 $2.31 (지지 +5%) 아래에서 양봉이면 매수 · 손절 지지 -3% · 2차 상승까지 기다림")
        self.px["ABC"] = 2.25
        self.step("09:57")
        (r,) = self.q()
        self.assertEqual((r["strategy"], r["tk"], r["entry"], r["near"], r["variant"], r["plan"]["arm_within_min"], r["SL"]),
                         ("CZ", "ABC", "base", 2.27, "매집", 0.0, 2.13))


class BuyEnd(unittest.TestCase):
    """12/16 22:4x '예전 실전 + 13시 마감 적용해서 오늘 보자': 버전 buy_end_et 뒤 끝난 봉에선 그 버전만 안 삼 (다른 버전은 그대로).
    실전 = 기본 3시간 + 13:00 -> 알림 매수 시간 한국 ~03:00 (겨울). 임시 파일만"""
    f, prep, step, q = Flow.f, Flow.prep, Flow.step, LiveCZ.q

    def setUp(self, end="13:00"):
        v4 = [dict(v, buy_end_et=end) if v["id"] == "기본180" else v for v in OLD4]
        cfg = dict(CFG4, cz=dict(CFG4["cz"], variants=v4))
        Flow.setUp(self)
        self.L = VL.VWLive(cfg, check=True)
        self.L.log = self.logs.append
        self.L.queue, self.L.cz_live_file = self.f("q.jsonl"), self.f("live.json")
        self.cz = VL.CZPaper(cfg, log=self.logs.append, state_file=self.f("st.json"), trades_file=self.f("tr.jsonl"),
                             signals_file=self.f("sg.jsonl"), sender=self.sent.append, memory_file=self.f("mem.json"))
        self.cz.start_day(T)
        self.L.cz, self.L.uni = self.cz, UNI
        self.L.quote = lambda tks, W: {tk: (self.px[tk], "토스") for tk in tks if tk in self.px}

    def tearDown(self):
        Flow.tearDown(self)

    def test_v_end(self):
        v = dict(OLD4[2], buy_end_et="13:00")
        self.assertEqual(VL.CZPaper.v_end(v, WT), at(T, "13:00"))
        self.assertEqual(VL.CZPaper.v_end(OLD4[2], WT), WT["buy_end"])          # 없으면 공통 마감 그대로
        self.assertEqual(VL.CZPaper.v_end(dict(v, buy_end_et="17:00"), WT), WT["buy_end"])   # 공통 마감보다 늦으면 공통
        self.assertEqual(VL.CZPaper.v_end(None, WT), WT["buy_end"])

    def test_before_end_buys_as_before(self):
        self.L.check = False
        self.prep()
        self.px["ABC"] = 2.28
        self.step("10:15")
        self.assertEqual(sorted(p["v"] for p in self.cz.open), ["기본", "기본180", "매수세", "매수세180"])
        (r,) = self.q()
        self.assertEqual((r["tk"], r["variant"]), ("ABC", "기본180"))
        self.assertIn("새 매수 뉴욕 13:00 까지", self.cz.exit_text(self.cz.variants[2]))
        n = self.q(notice=True)[0]
        self.assertEqual(n["kind"], "watch")
        self.assertTrue(n["text"].endswith("반값 아래에서 거래량 1.2배 양봉 나오면 매수 (한국 23:30~03:00)"))

    def test_after_end_only_that_version_skips(self):
        self.tearDown()
        self.setUp(end="10:00")                                                    # 같은 봉 (10:12~10:15) 을 마감 뒤로
        self.L.check = False
        self.prep()
        self.px["ABC"] = 2.28
        self.step("10:15")
        self.assertEqual(sorted(p["v"] for p in self.cz.open), ["기본", "매수세", "매수세180"])   # 마감 없는 버전은 삼
        self.assertEqual(self.q(), [])                                             # 실전 (기본180) 신호 없음

    def test_zone_notice_after_end_silent(self):
        self.L.check = False
        self.prep()
        self.L.cz_zone_seen.clear()
        self.L.cz_zone_notice("ABC", self.cz.mem["ABC"]["post_d"], at(T, "09:33", 6), WT)
        self.assertTrue(self.q(notice=True)[-1]["text"].endswith("(손절 지지 -3% · 한국 03:00 까지)"))
        k = len(self.q(notice=True))
        self.L.cz_zone_seen.clear()
        self.L.cz_zone_notice("ABC", self.cz.mem["ABC"]["post_d"], at(T, "13:03", 6), WT)
        self.assertEqual(len(self.q(notice=True)), k)                              # 13시 뒤엔 ⏳ 알림 안 보냄


if __name__ == "__main__":
    unittest.main()
