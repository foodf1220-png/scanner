# -*- coding: utf-8 -*-
"""C자리 모의(cz_core·cz_live·cz_backtest) 시험 (python test_cz.py) - 가짜 5분봉·가짜 시세·가짜 시각, 텔레그램 대신 목록에 저장
가짜 장: 앞 3일 $1.00 근처 평평 (224선 약 $1.00~1.01) -> 오늘 $1.00 -> 고점 $1.40 (+41%, 거래량 20만) -> 조정 (2만) -> 224선"""
import json
import os
import shutil
import tempfile
import unittest

import pandas as pd

import bf_core as BC
import cz_backtest as CB
import cz_core as CZ
import cz_live as CL
import fl_core as FC

CFG = CZ.load_config()
P = CFG["pattern"]
D0 = "2026-11-30"
PREV = ["2026-11-23", "2026-11-24", "2026-11-25"]
W = FC.day_windows(D0, CFG)
DAY = pd.Timestamp(D0).date()

SURGE = [(1.00, 1.08, 0.99, 1.07, 2e5), (1.07, 1.18, 1.06, 1.17, 2e5), (1.17, 1.28, 1.16, 1.27, 2e5),
         (1.27, 1.38, 1.26, 1.37, 2e5), (1.37, 1.40, 1.33, 1.34, 2e5)]                       # 고점 $1.40 = 4번 봉
PULL = [(1.34, 1.35, 1.25, 1.26, 2e4), (1.26, 1.27, 1.16, 1.17, 2e4), (1.17, 1.18, 1.08, 1.09, 2e4),
        (1.09, 1.10, 1.03, 1.04, 2e4)]                                                       # 5~8번 봉
REST = [(1.10, 1.12, 1.09, 1.11, 1e4)] * 8
A = SURGE + PULL + [(1.04, 1.05, 0.995, 1.02, 2e4),        # 9: 224선 터치 (종가는 224선 위)
                    (1.02, 1.08, 1.015, 1.075, 5e4),       # 10: 반등 양봉 (지지 확인)
                    (1.08, 1.12, 1.07, 1.11, 4e4)] + REST  # 11: 지지 확인 매수 봉
B = SURGE + PULL + [(1.04, 1.05, 0.95, 0.96, 2e4),          # 9: 터치 후 224선 아래 마감
                    (0.96, 1.04, 0.955, 1.03, 4e4)] + REST  # 10: 224선 회복


def bars_index(day, n=78):
    return pd.date_range(FC.at(day, "09:30"), periods=n, freq="5min")


def frame(today, prev_px=1.0, prev_vol=1000.0, scale=1.0, vol_scale=1.0):
    rows, ix = [], []
    for d in PREV:
        for k, t in enumerate(bars_index(d)):
            p = prev_px * scale * (1.002 if k % 2 else 0.998)
            rows.append((p, p * 1.001, p * 0.999, p, prev_vol))
            ix.append(t)
    for k, (o, h, l, c, v) in enumerate(today):
        rows.append((o * scale, h * scale, l * scale, c * scale, v * vol_scale))
        ix.append(bars_index(D0)[k])
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"], index=pd.DatetimeIndex(ix))


def arrays(today, cut=None, **kw):
    return CZ.day_arrays(CZ.regular_5m(frame(today, **kw)), DAY, P, cut=cut)


def bar_t(k):
    return bars_index(D0)[k]


def sigs(today, **kw):
    return [(s["kind"], s["k"]) for s in CZ.scan_day(arrays(today, **kw), P, buy_end=W["buy_end"])]


class Pattern(unittest.TestCase):
    def test_touch_then_confirm(self):
        D = arrays(A)
        S = CZ.scan_day(D, P, buy_end=W["buy_end"])
        self.assertEqual([(s["kind"], s["k"]) for s in S], [("touch", 9), ("confirm", 11)])
        t, c = S
        self.assertAlmostEqual(t["E_raw"], D["ma_prev"][9])                       # 봉 안 224선 (직전 봉까지의 선)
        self.assertAlmostEqual(t["depth"], (1.40 - D["ma_prev"][9]) / 1.40 * 100)  # 터치 가격까지 조정폭
        self.assertAlmostEqual(t["surge"], (1.40 / 0.99 - 1) * 100)
        self.assertTrue(t["vol_boom"] and t["vol_dry"])
        self.assertEqual(c["E_raw"], 1.08)                                          # 다음 봉 시가
        self.assertEqual((t["t_peak"], c["t_peak"]), (FC.iso(bar_t(4)), FC.iso(bar_t(4))))

    def test_touch_then_reclaim(self):
        D = arrays(B)
        S = CZ.scan_day(D, P, buy_end=W["buy_end"])
        self.assertEqual([(s["kind"], s["k"]) for s in S], [("touch", 9), ("reclaim", 10)])
        r = S[1]
        self.assertAlmostEqual(r["E_raw"], D["ma_prev"][10])                      # max(시가 0.96, 224선)
        self.assertAlmostEqual(r["depth"], (1.40 - 0.95) / 1.40 * 100)            # 회복은 그때까지 조정 저점

    def test_no_signal_without_surge_volume_price_or_too_deep(self):
        flat = [(1.00, 1.05, 0.99, 1.04, 2e5), (1.04, 1.20, 1.03, 1.18, 2e5), (1.18, 1.19, 1.10, 1.11, 2e4),
                (1.11, 1.12, 1.04, 1.05, 2e4), (1.05, 1.06, 0.99, 1.01, 2e4)] + REST   # 급등 +21%
        self.assertEqual(sigs(flat), [])
        self.assertEqual(sigs(A, vol_scale=0.1), [])                               # 누적 거래량 50만 주 미만
        self.assertEqual(sigs(A, scale=0.4, prev_px=1.0), [])                      # $0.40 (0.5 미만)
        deep = [(1.00, 1.50, 0.99, 1.49, 2e5), (1.49, 2.20, 1.48, 2.10, 2e5), (2.10, 2.11, 1.60, 1.62, 2e4),
                (1.62, 1.63, 1.20, 1.21, 2e4), (1.21, 1.22, 1.00, 1.05, 2e4)] + REST  # 224선에서 조정 -54%
        self.assertEqual([k for k, _ in sigs(deep)], [])

    def test_first_touch_only_and_new_high_resets(self):
        again = A[:10] + [(1.02, 1.20, 1.015, 1.19, 3e4), (1.19, 1.20, 1.05, 1.06, 2e4), (1.06, 1.07, 0.99, 1.00, 2e4)] + REST
        self.assertEqual([k for k, _ in sigs(again)].count("touch"), 1)           # 같은 고점에서 두 번째 터치는 안 삼
        new_high = A[:10] + [(1.02, 1.50, 1.015, 1.49, 3e5), (1.49, 1.50, 1.30, 1.31, 2e4), (1.31, 1.32, 1.10, 1.12, 2e4),
                             (1.12, 1.13, 0.99, 1.02, 2e4)] + REST
        self.assertEqual([x for x in sigs(new_high) if x[0] == "touch"], [("touch", 9), ("touch", 13)])

    def test_touch_bar_with_new_high_is_not_touch(self):
        spike = A[:9] + [(1.04, 1.45, 0.995, 1.02, 2e4)] + A[10:]
        self.assertNotIn(("touch", 9), sigs(spike))

    def test_no_lookahead_live_matches_backtest_every_bar(self):
        for today, kinds in ((A, {9: "touch"}), (B, {9: "touch", 10: "reclaim"})):
            full = arrays(today)
            S = {s["k"]: s for s in CZ.scan_day(full, P, buy_end=W["buy_end"])}
            for m in range(2, len(today)):
                D = arrays(today, cut=bar_t(m))                                    # 0..m-1 봉만 끝남
                self.assertEqual(D["n"], m)
                self.assertTrue(all(abs(D["ma_prev"][i] - full["ma_prev"][i]) < 1e-12 for i in range(m)))
                last, arms, past, _ = CZ.live_state(D, P)
                if kinds.get(m):                                                   # 그 봉이 진행 중일 때 준비돼 있어야 함
                    s = arms[kinds[m]]
                    self.assertAlmostEqual(s["level"], S[m]["level"])
                    self.assertAlmostEqual(s["Lpb"], S[m]["Lpb"])
                for i, k in kinds.items():
                    if m > i:                                                      # 지나간 봉의 터치·회복 = 놓친 것
                        self.assertIn((FC.iso(bar_t(4)), k), past)
                        self.assertNotIn(k, arms)
                if today is A and m == 11:
                    self.assertEqual([x["kind"] for x in last], ["confirm"])
                elif m != 11:
                    self.assertEqual(last, [])


class Backtest(unittest.TestCase):
    def sig(self, today):
        D = arrays(today)
        s = CZ.scan_day(D, P, buy_end=W["buy_end"])[0]
        return dict(s, D=D, W=W)

    def test_touch_bar_high_not_counted_as_take_profit(self):
        gap = A[:9] + [(1.30, 1.31, 0.995, 1.00, 2e4)] + [(1.00, 1.01, 0.99, 1.00, 1e4)] * 10
        s = self.sig(gap)
        self.assertEqual(s["kind"], "touch")
        r, j, why = CB.sim_exit(s, 20, 10, CFG, 0.001)
        self.assertNotEqual((j, why), (9, "tp"))                                   # 터치 전 고가일 수 있어 익절 인정 안 함
        r2, j2, why2 = CB.sim_exit(s, 20, 10, CFG, 0.001, entry_tp=True)
        self.assertEqual((j2, why2), (9, "tp"))                                    # (비교용 옛 방식)

    def test_tp_high_and_stop(self):
        s = self.sig(A)
        r, j, why = CB.sim_exit(dict(s), "high", 10, CFG, 0.001)
        self.assertEqual(why, "flat")                                              # 전고점 $1.40 못 감, 손절도 안 남
        down = A[:10] + [(1.0, 1.0, 0.80, 0.85, 1e4)] + REST
        r, j, why = CB.sim_exit(self.sig(down), 20, 10, CFG, 0.001)
        self.assertEqual((j, why), (10, "sl"))
        E = s["E_raw"] * 1.002
        self.assertAlmostEqual(r, ((E * 0.9 * 0.995 * 0.999) / (E * 1.001) - 1) * 100)   # 손절가 $1 미만 -> 슬리피지 0.5%


class FakeToss:
    def __init__(self, prices):
        self.prices, self.enabled, self.calls = prices, True, []

    def available(self):
        return True

    def price(self, tk):
        self.calls.append(tk)
        return self.prices[tk]


class FakePB:
    def __init__(self, data5=None, data1=None):
        self.data5, self.data1, self.calls = data5 or {}, data1 or {}, []

    def download(self, tks, chunk=100, period="1d", interval="1m", prepost=False, **kw):
        self.calls.append((tuple(tks), interval))
        src = self.data5 if interval == "5m" else self.data1
        return {tk: src[tk] for tk in tks if tk in src}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sent = []
        self.R = self.make()
        self.R.start_day(D0)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self):
        return CL.CZPaper(CFG, log=lambda m: None, state_file=os.path.join(self.tmp, "st.json"),
                          trades_file=os.path.join(self.tmp, "tr.jsonl"), signals_file=os.path.join(self.tmp, "sg.jsonl"),
                          sender=self.sent.append)

    def sig(self, tk, kind, px, hhmm="10:30", depth=28.0, H=1.40, boom=True, dry=True, key=None):
        s = dict(tk=tk, kind=kind, px=px, H=H, L0=0.99, Lpb=0.95, level=1.008, surge=41.4, depth=depth, vol_boom=boom,
                 vol_dry=dry, t_peak=FC.iso(bar_t(4)), key=key or f"{tk}|{FC.iso(bar_t(4))}|{kind}")
        self.R.on_signal(s, FC.at(D0, hhmm), "토스")

    def held(self, tk=None):
        return sorted(p["v"] for p in self.R.open if tk is None or p["tk"] == tk)

    def lines(self, name):
        p = os.path.join(self.tmp, name)
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(x) for x in f]


class Paper(Base):
    def test_config_variants(self):
        v = CFG["research"]["variants"]
        self.assertEqual([(x["id"], x["name"], x["filter"]["kind"], CL.exit_text(x)) for x in v],
                         [("①", "224 회복", "reclaim", "+20/-10"), ("②", "회복 전고점 익절", "reclaim", "전고점/-10"),
                          ("③", "224 터치", "touch", "+20/-10"), ("④", "224 지지 확인", "confirm", "+20/-10")])
        self.assertTrue(all((x["filter"]["depth_min"], x["filter"]["depth_max"]) == (10, 35) for x in v))
        self.assertEqual((P["ma_type"], P["ma_len"], P["surge_min_pct"], P["min_price"], P["min_cum_volume"]),
                         ("sma", 224, 30.0, 0.5, 500000))
        self.assertEqual((CFG["max_hold_min"], CFG["research"]["fee_pct"]), (0, 0.1))
        self.assertEqual((FC.clk(W["buy_end"]), FC.clk(W["flat"])), ("14:00ET(04:00KST)", "15:30ET(05:30KST)"))

    def test_reclaim_buys_both_reclaim_variants_with_levels(self):
        self.sig("AAA", "reclaim", 1.00)
        self.assertEqual(self.held(), ["①", "②"])
        p1, p2 = self.R.open
        self.assertAlmostEqual(p1["E"], 1.002)                                     # $1~5 슬리피지 0.2%
        self.assertEqual((p1["TP"], p1["SL"]), (FC.round_near(1.002 * 1.2), FC.round_near(1.002 * 0.9)))
        self.assertEqual(p2["TP"], 1.40)                                           # 전고점
        m = self.sent[-1]
        self.assertTrue(m.startswith("🧪 C자리 224 회복 · AAA $1.00 (토스) · 오늘 1번째"))
        self.assertIn("고점 $1.40 (급등 +41%) → 조정 -28% · 224선 $1.01 · 뉴욕 10:30", m)
        self.assertIn("거래량 폭발 ✓ · 감소 ✓", m)
        self.assertIn("① 224 회복  매수 $1.00 → 익절 $1.20 (+20%) / 손절 $0.9018 (-10%)", m)      # $1 미만은 4자리
        self.assertIn("② 회복 전고점 익절  매수 $1.00 → 익절 $1.40 (전고점) / 손절 $0.9018 (-10%)", m)
        self.assertNotIn("③", m.split("(가상 매매")[0])                            # 다른 진입 방식 버전은 안 보임
        self.assertTrue(m.splitlines()[-1].startswith("📊 전체 누적: 아직 끝난 거래 없음"))

    def test_kind_routing_depth_and_holding(self):
        self.sig("TCH", "touch", 1.01)
        self.sig("CNF", "confirm", 1.08)
        self.assertEqual((self.held("TCH"), self.held("CNF")), (["③"], ["④"]))
        n = len(self.sent)
        self.sig("DEEP", "reclaim", 1.00, depth=40.0)                              # 35% 넘음 -> 아무도 안 삼, 알림 없음
        self.sig("TCH", "touch", 1.02, key="TCH|x|touch")                          # 이미 가상 보유 중
        self.assertEqual(len(self.sent), n)
        dec = {s["tk"]: s["decide"] for s in self.lines("sg.jsonl")}
        self.assertEqual(dec["DEEP"]["①"], "조정폭 -40% (10~35%만)")
        self.assertEqual(dec["DEEP"]["③"], "다른 진입 방식")
        self.assertEqual(self.lines("sg.jsonl")[-1]["decide"]["③"], "이미 가상 보유 중")

    def test_volume_filter_variant(self):
        v = dict(id="⑨", name="회복 거래량", tp_pct=20.0, sl_pct=10.0, filter=dict(kind="reclaim", depth_min=10, depth_max=35, vol=True))
        self.assertEqual(CL.CZPaper.reject(v, dict(kind="reclaim", depth=20, vol_boom=True, vol_dry=False)),
                         "거래량 조건 미달 (폭발 ✓ · 감소 ✗)")
        self.assertIsNone(CL.CZPaper.reject(v, dict(kind="reclaim", depth=20, vol_boom=True, vol_dry=True)))

    def test_tp_sl_exits_and_day_end(self):
        self.sig("AAA", "reclaim", 1.00, dry=False)
        self.sig("TCH", "touch", 1.01)
        px = {"AAA": 1.21, "TCH": 0.90}
        q = lambda tks, W: {tk: (px[tk], "토스") for tk in tks if tk in px}
        self.R.tick(FC.at(D0, "11:00"), W, q, force=True)
        t = {(x["v"], x["why"]) for x in self.lines("tr.jsonl")}
        self.assertEqual(t, {("①", "tp"), ("③", "sl")})                            # ② 전고점 $1.40 은 아직 보유
        r = [x for x in self.lines("tr.jsonl") if x["v"] == "①"][0]
        X = 1.20 * (1 - 0.002)
        self.assertAlmostEqual(r["ret"], round(((X * 0.999) / (1.002 * 1.001) - 1) * 100, 3), places=3)
        self.assertEqual((r["feat"]["kind"], r["feat"]["vol_dry"]), ("reclaim", False))
        self.R.day_end(W["flat"], W, q)
        s = self.sent[-1]
        self.assertTrue(s.startswith("🧪 C자리 모의 결과 · 2026-11-30"))
        self.assertIn("신호 2건 (224 터치 1 · 224 회복 1)", s)
        self.assertIn("① 224 회복 (+20/-10)\n   오늘 1건 1승 0패", s)
        self.assertIn("② 회복 전고점 익절 (전고점/-10)\n   오늘 1건", s)          # 마감 청산
        self.assertIn("└ 거래량 조건 맞은 것만 0건", s)                            # AAA 는 거래량 감소 ✗
        self.assertEqual(self.R.open, [])

    def test_restart_restores_positions_and_fired_keys(self):
        self.sig("AAA", "reclaim", 1.00)
        R2 = self.make()
        R2.start_day(D0)
        self.assertEqual(len(R2.open), 2)
        self.assertEqual(R2.fired(), {f"AAA|{FC.iso(bar_t(4))}|reclaim"})


class Live(Base):
    def setUp(self):
        super().setUp()
        self.L = CL.CZLive(CFG)
        self.L.paper = self.R
        self.L.log = lambda m: None
        self.pb = FakePB()
        self._orig = CL._pb
        CL._pb = lambda: self.pb

    def tearDown(self):
        CL._pb = self._orig
        super().tearDown()

    def arm_from(self, tk, today, m):
        D = arrays(today, cut=bar_t(m))
        _, arms, _, Wk = CZ.live_state(D, P)
        self.L.arm[tk] = dict(arms, W=Wk)
        return arms

    def test_touch_buy_once_when_price_reaches_level(self):
        arms = self.arm_from("AAA", A, 9)
        lvl = arms["touch"]["level"]
        self.L.last_px["AAA"] = 1.03                                                # 224선 +3% 안 -> 토스로 확인
        self.L.toss = FakeToss({"AAA": 1.03})
        self.L.watch(FC.at(D0, "10:16"), W)
        self.assertEqual(self.R.open, [])
        self.L.toss.prices["AAA"] = round(lvl - 0.001, 4)
        self.L.watch(FC.at(D0, "10:17"), W)
        self.assertEqual(self.held(), ["③"])
        self.assertAlmostEqual(self.R.open[0]["px"], round(lvl - 0.001, 4))        # 실시간은 본 가격 그대로
        self.assertNotIn("AAA", self.L.arm)                                         # 이 고점 터치는 끝
        self.arm_from("AAA", A, 9)
        self.L.watch(FC.at(D0, "10:18"), W)                                         # 같은 고점 -> 다시 안 삼
        self.assertEqual(len(self.R.open), 1)

    def test_reclaim_buy(self):
        arms = self.arm_from("BBB", B, 10)
        self.assertEqual(list(arms), ["reclaim"])
        lvl = arms["reclaim"]["level"]
        self.L.last_px["BBB"] = 0.98
        self.L.toss = FakeToss({"BBB": 0.99})
        self.L.watch(FC.at(D0, "10:21"), W)
        self.assertEqual(self.R.open, [])
        self.L.toss.prices["BBB"] = round(lvl + 0.002, 4)
        self.L.watch(FC.at(D0, "10:22"), W)
        self.assertEqual(self.held(), ["①", "②"])

    def test_far_tickers_not_quoted_by_toss_and_cap(self):
        for i in range(6):
            self.arm_from(f"N{i}", A, 9)
            self.L.last_px[f"N{i}"] = 1.02                                          # 모두 근처
        self.arm_from("FAR", A, 9)
        self.L.last_px["FAR"] = 1.30                                                # 224선 +29% -> 토스 안 부름
        self.L.toss = FakeToss({f"N{i}": 1.02 for i in range(6)})
        self.L.watch(FC.at(D0, "10:16"), W)
        self.assertEqual(len(self.L.toss.calls), 4)                                 # 한 번에 최대 4종목
        self.assertNotIn("FAR", self.L.toss.calls)
        self.L.watch(FC.at(D0, "10:16:04"), W)
        self.assertEqual(len(set(self.L.toss.calls)), 6)                            # 돌아가며 나머지도
        self.assertIn("FAR", self.pb.calls[0][0])                                   # 먼 종목(+ 이번에 순번 밖)은 야후로 위치만
        self.assertEqual(self.pb.calls[0][1], "1m")

    def test_no_watch_after_buy_end(self):
        self.arm_from("AAA", A, 9)
        self.L.last_px["AAA"] = 1.0
        self.L.toss = FakeToss({"AAA": 0.9})
        self.L.watch(W["buy_end"], W)
        self.assertEqual(self.L.toss.calls, [])

    def test_refresh_buys_fresh_confirm_and_marks_past_touch(self):
        self.pb.data5 = {"AAA": frame(A)}
        self.L.cands = {"AAA": {}}
        self.L.toss = FakeToss({"AAA": 1.09})
        self.L.refresh(bar_t(11) + pd.Timedelta(seconds=10), W)                     # 10번 봉(지지 확인) 방금 끝남
        self.assertEqual(self.held(), ["④"])
        self.assertAlmostEqual(self.R.open[0]["px"], 1.09)
        self.assertIn(f"AAA|{FC.iso(bar_t(4))}|touch", self.L.fired)               # 9번 봉 터치는 지나감 -> 늦게 안 삼
        self.assertNotIn("AAA", self.L.arm)
        self.L.refresh(bar_t(11) + pd.Timedelta(seconds=40), W)                     # 같은 신호 다시 안 삼
        self.assertEqual(len(self.R.open), 1)

    def test_refresh_skips_stale_confirm(self):
        self.pb.data5 = {"AAA": frame(A)}
        self.L.cands = {"AAA": {}}
        self.L.toss = FakeToss({"AAA": 1.09})
        self.L.refresh(bar_t(11) + pd.Timedelta(seconds=100), W)                    # 봉 끝나고 100초 (90초 넘음)
        self.assertEqual(self.R.open, [])


class LiveConfigOff(unittest.TestCase):
    def test_bull_flag_research_paper_removed_from_live(self):
        """12/04 예전 Bull Flag 연구판 4버전 (실전 범위 밖 신호까지) 은 없음.
        12/11~ bf_live 안 모의는 🚩 Bull Flag 기본 +5/-5 · 공격형 +15/-4 (진입가 범위 안 신호만, test_research.BullFlagPaper)"""
        cfg = BC.load_config()
        r = cfg.get("research") or {}
        self.assertEqual([v["name"] for v in r.get("variants", [])], ["기본", "공격형"])
        import bf_live as BL
        bot = BL.BFLive(cfg)
        self.assertEqual(bot.rsch, [])                                  # 실전 범위 밖 연구 신호 없음


if __name__ == "__main__":
    unittest.main(verbosity=1)
