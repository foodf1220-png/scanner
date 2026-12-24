# -*- coding: utf-8 -*-
"""monitor.py 매수 수량 시험 (python test_monitor_buy.py) - 12/07 UPLD·HMR 422 insufficient-buying-power 재현.
70/30 두 번째 자리는 승인 금액 = 남은 예수금 전부 -> 예수금의 99.9% 시장가 주문 -> 토스 거절.
가짜 토스(urlopen 바꿔치기): 주문액 > 예수금 x (1 - 토스 여유분) 이면 422 (실제 요청 없음)"""
import datetime
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "toss"))
TMP = tempfile.mkdtemp()
os.environ.update(TELEGRAM_TOKEN="x", TELEGRAM_CHAT_ID="1", TOSS_CLIENT_ID="cid", TOSS_CLIENT_SECRET="sec",
                  POSITIONS_STORE="file", POSITIONS_FILE=os.path.join(TMP, "pos.json"),
                  POSITIONS_LOCK=os.path.join(TMP, "pos.lock"), TOSS_TOKEN_CACHE=os.path.join(TMP, "tok.json"),
                  LIVE_ORDERS="true")
os.environ.pop("BUY_BUFFER_PCT", None)
import store  # noqa: E402
import toss_token  # noqa: E402

toss_token.CACHE = os.environ["TOSS_TOKEN_CACHE"]


class FakeToss:
    """예수금 cash, 현재가 price. 주문액이 cash x (1 - reserve%) 를 넘으면 422 insufficient-buying-power"""

    def __init__(self, cash, price, reserve_pct=1.0, fail=None):
        self.cash, self.price, self.reserve, self.fail = cash, price, reserve_pct, fail
        self.orders, self.accepted, self.bp_calls = [], [], 0

    def urlopen(self, req, timeout=None):
        url = req.full_url
        if url.endswith("/oauth2/token"):
            return self.resp({"access_token": "T1"})
        if "/accounts" in url:
            return self.resp({"result": [{"accountSeq": "ACC"}]})
        if "/buying-power" in url:
            self.bp_calls += 1
            return self.resp({"result": {"cashBuyingPower": str(self.cash)}})
        if "/prices" in url:
            return self.resp({"result": [{"lastPrice": str(self.price)}]})
        if "/holdings" in url:
            return self.resp({"result": {"items": []}})
        if "/orders" in url and req.get_method() == "POST":
            q = int(json.loads(req.data)["quantity"])
            self.orders.append(q)
            if self.fail:
                raise self.err(self.fail, "forbidden", "허용되지 않은 IP")
            if q * self.price > self.cash * (1 - self.reserve / 100):
                raise self.err(422, "insufficient-buying-power", "주문가능 달러가 부족합니다.")
            self.accepted.append(q)
            return self.resp({"result": {"orderId": f"O{len(self.orders)}"}})
        raise AssertionError(f"예상 못 한 요청 {req.get_method()} {url}")

    @staticmethod
    def err(code, c, msg):
        body = json.dumps({"error": {"code": c, "message": msg}}).encode()
        return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(body))

    @staticmethod
    def resp(d):
        class R(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return R(json.dumps(d).encode())


class Buy(unittest.TestCase):
    def setUp(self):
        for f in ("tok.json", "tok.json.lock", "pos.json"):
            p = os.path.join(TMP, f)
            if os.path.exists(p):
                os.remove(p)
        import monitor
        self.M = importlib.reload(monitor)
        self.M.is_market_open = lambda now=None: True
        self.M.is_flatten_time = lambda now=None: False
        self.sent = []
        self.M.send_message = lambda chat, text: self.sent.append(text)
        self._orig = urllib.request.urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig

    def run_buy(self, T, symbol, budget):
        urllib.request.urlopen = T.urlopen
        store.save_positions({symbol: {"status": "APPROVED", "chat_id": "1", "budget": budget}})
        tok = self.M.toss_get_token()
        self.M.handle_approved(tok, symbol, store.load_positions()[symbol])
        return store.load_positions().get(symbol)

    def test_second_slot_1207_upld_now_fills(self):
        """12/07 09:51 UPLD: 승인 = 예수금 $1366.71, $1.43 -> 예전 955주(99.9%) 거절. 이제 3% 남기고 927주 한 번에 접수"""
        T = FakeToss(1366.71, 1.43, reserve_pct=1.0)
        pos = self.run_buy(T, "UPLD", 1366.71)
        self.assertEqual(T.orders, [927])
        self.assertEqual(pos["status"], "PENDING")
        self.assertEqual(pos["order_qty"], 927)
        self.assertLessEqual(927 * 1.43, 1366.71 * 0.97)
        self.assertEqual(self.sent, [])                                  # 12/11 가독성: 주문 접수 알림 없음 (체결 때 한 번)
        self.assertEqual(pos["first_qty"], 927)

    def test_old_sizing_would_fail(self):
        """예전 방식(예수금 전부 = 955주)은 같은 가짜 토스에서 거절 - 시험 장치가 실제 거절을 재현하는지 확인"""
        T = FakeToss(1366.71, 1.43, reserve_pct=1.0)
        urllib.request.urlopen = T.urlopen
        with self.assertRaises(urllib.error.HTTPError):
            self.M.place_market_buy("T1", "ACC", "UPLD", int(1366.71 // 1.43))

    def test_stricter_toss_reserve_retries_with_fewer_shares(self):
        """토스 여유분이 5% 라면: 3% 남긴 927주 거절 -> 예수금 다시 읽고 6% 남긴 898주 접수"""
        T = FakeToss(1366.71, 1.43, reserve_pct=5.0)
        pos = self.run_buy(T, "UPLD", 1366.71)
        self.assertEqual(T.orders, [927, 898])
        self.assertEqual(T.accepted, [898])
        self.assertEqual(T.bp_calls, 2)                                  # 재주문 전에 예수금 다시 조회
        self.assertEqual((pos["status"], pos["order_qty"], pos["first_qty"]), ("PENDING", 898, 927))   # 줄인 것은 체결 알림에
        self.assertEqual(self.sent, [])

    def test_gives_up_after_three_retries(self):
        """계속 거절이면 3% · 6% · 10% · 15% 네 번까지만, 그다음 승인 정리 + '환전' 대신 원인 안내"""
        T = FakeToss(1366.71, 1.43, reserve_pct=50.0)
        pos = self.run_buy(T, "HMR", 1366.71)
        self.assertEqual(len(T.orders), 4)
        self.assertEqual(T.orders, sorted(T.orders, reverse=True))
        self.assertEqual(len(set(T.orders)), 4)
        self.assertIsNone(pos)                                           # 승인 정리됨
        self.assertIn("매수 실패", self.sent[-1])
        self.assertIn("주문가능 달러 부족", self.sent[-1])

    def test_first_slot_70pct_unchanged(self):
        """12/07 09:47 PLYX 첫 자리: 승인 $2971.93 (70%) / 예수금 $4245.62 -> 여유분과 무관하게 예전과 같은 1779주"""
        T = FakeToss(4245.62, 1.67, reserve_pct=1.0)
        pos = self.run_buy(T, "PLYX", 2971.93)
        self.assertEqual(T.orders, [1779])
        self.assertEqual(pos["order_qty"], 1779)

    def test_non_422_not_retried(self):
        T = FakeToss(1366.71, 1.43, fail=403)
        pos = self.run_buy(T, "UPLD", 1366.71)
        self.assertEqual(len(T.orders), 1)
        self.assertIsNone(pos)
        self.assertIn("IP", self.sent[-1])

    def test_cannot_afford_one_share_after_buffer(self):
        """예수금 $2.00, 주가 $1.99: 3% 남기면 1주도 못 삼 -> 주문 안 보냄"""
        T = FakeToss(2.00, 1.99)
        pos = self.run_buy(T, "BNGO", 2.00)
        self.assertEqual(T.orders, [])
        self.assertIsNone(pos)
        self.assertIn("매수 불가", self.sent[-1])

    def test_buffer_env(self):
        os.environ["BUY_BUFFER_PCT"] = "1"
        try:
            import monitor
            M = importlib.reload(monitor)
            self.assertEqual(M.buy_qty(1366.71, 1366.71, 1.43, M.BUY_BUFFER_PCT), int(1366.71 * 0.99 // 1.43))
        finally:
            os.environ.pop("BUY_BUFFER_PCT", None)


LIVE_ENV = dict(EXIT_MODE="pct", TP_PCT="4", SL_PCT="6", MAX_HOLD_MIN="60", FEE_PCT="0", BE_TRIGGER_PCT="1000",
                ACCEPT_STRATEGY="VW", MAX_POSITIONS="2", POSITION_PCT="48", CASH_RESERVE_PCT="4")   # 12/11 서버 bot.env (실전 A)


class Held(FakeToss):
    def __init__(self, qty, avg, **kw):
        super().__init__(10000.0, avg, **kw)
        self.qty, self.avg = qty, avg

    def urlopen(self, req, timeout=None):
        if "/holdings" in req.full_url:
            return self.resp({"result": {"items": [{"symbol": "CODX", "quantity": str(self.qty), "averagePurchasePrice": str(self.avg)}]}})
        return super().urlopen(req, timeout)


class Messages(unittest.TestCase):
    """12/11 사용자: 텔레그램 가독성 - 거래 하나에 신호(bot) -> ✅ 체결 -> 결과, 세 알림만 (주문 접수·조건주문 등록·청산 주문은 로그만)"""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in LIVE_ENV}
        os.environ.update(LIVE_ENV)
        for f in ("tok.json", "tok.json.lock", "pos.json", "day.json"):
            p = os.path.join(TMP, f)
            if os.path.exists(p):
                os.remove(p)
        import monitor
        self.M = importlib.reload(monitor)
        self.M.DAY_FILE = os.path.join(TMP, "day.json")
        self.sent = []
        self.M.send_message = lambda chat, text: self.sent.append(text)
        self.M.manage_open = lambda *a, **k: None                       # 조건주문 등록은 따로 (여기선 알림만 봄)
        self._orig = urllib.request.urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def fill(self, flat_in_min):
        M = self.M
        now = M.datetime.now(M.ET)
        M.flatten_time = lambda n: now + M.timedelta(minutes=flat_in_min)
        urllib.request.urlopen = Held(673, 2.46).urlopen
        store.save_positions({"CODX": {"status": "PENDING", "chat_id": "1", "account_seq": "ACC", "order_qty": 673, "first_qty": 700,
                                       "base_qty": 0, "base_avg": 0, "ordered_at": M.now_iso()}})
        M.handle_pending(M.toss_get_token(), "CODX", store.load_positions()["CODX"])
        return store.load_positions()["CODX"], now

    def test_fill_message_levels_and_time_exit(self):
        pos, _ = self.fill(300)
        self.assertEqual((pos["status"], pos["buy_price"], pos["SL"], pos["TP"], pos["exits_announced"]), ("OPEN", 2.46, 2.31, 2.56, True))
        dead = self.M.datetime.fromisoformat(pos["filled_at"]) + self.M.timedelta(minutes=60)
        self.assertEqual(self.sent, ["✅ <b>CODX</b> 매수 체결 $2.46 × 673주 ($1,655.58) (예수금 한도로 700주 → 673주)\n"
                                     f"익절 $2.56 (+4.1%) · 손절 $2.31 (-6.1%) · {dead.astimezone(self.M.KST):%H:%M} 시간 청산"])

    def test_fill_message_flatten_before_time_exit(self):
        _, now = self.fill(10)                                           # 05:30 전량 청산이 60분보다 먼저
        flat = now + self.M.timedelta(minutes=10)
        self.assertTrue(self.sent[0].endswith(f"· {flat.astimezone(self.M.KST):%H:%M} 전량 청산"))

    def test_exit_report_three_lines(self):
        M = self.M
        M.save_day(dict(date=f"{M.datetime.now(M.ET):%Y-%m-%d}", start_eq=3445.35, realized=0.0))
        filled = (M.datetime.now(M.timezone.utc) - M.timedelta(minutes=12, seconds=5)).isoformat()
        pos = dict(chat_id="1", buy_price=2.46, quantity=673, filled_at=filled)
        M.exit_report("CODX", pos, 2.56, "tp", "토스 익절 조건주문 실행")
        self.assertEqual(self.sent[-1], "🟢 <b>익절</b> · <b>CODX</b> <b>+4.1%</b> (+$67.30)\n"
                                        "$2.46 → $2.56 · 673주 · 12분\n"
                                        "오늘 +$67.30 (+1.95%) · 1승 0패 · 수수료 전")
        M.exit_report("CODX", pos, 2.31, "other", "직접 매도했거나 조건주문 상태 불명 - 토스 앱에서 확인해주세요")
        lines = self.sent[-1].split("\n")
        self.assertEqual((lines[0], lines[2], lines[3]), ("🔴 <b>청산</b> · <b>CODX</b> <b>-6.1%</b> (-$100.95)",
                                                          "직접 매도했거나 조건주문 상태 불명 - 토스 앱에서 확인해주세요",
                                                          "오늘 -$33.65 (-0.98%) · 1승 1패 · 수수료 전"))


class BotText(unittest.TestCase):
    """bot.py 신호·자동 매수 알림 (12/11 가독성): 신호 두 줄 + 결과 한 줄"""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in LIVE_ENV}
        os.environ.update(LIVE_ENV)
        for f in ("tok.json", "tok.json.lock", "pos.json"):
            p = os.path.join(TMP, f)
            if os.path.exists(p):
                os.remove(p)
        import bot
        self.B = importlib.reload(bot)
        self.edits = []
        self.B.edit_message = lambda chat, mid, text, buttons=None: self.edits.append((text, buttons))
        self.B.run_monitor_now = lambda: None
        self._orig = urllib.request.urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    @staticmethod
    def vw(tk="CODX", px=2.45):
        t = datetime.datetime(2026, 12, 11, 15, 30, 6, tzinfo=datetime.timezone.utc).isoformat()
        return dict(strategy="VW", tk=tk, px=px, t_detect=t, SL=2.3, TP=2.55, sl_pct=6.0, tp_pct=4.0, hold_min=60.0,
                    gap=31.2, vwap=2.62, sigma_pct=2.5, dist_sigma=2.6, chg=25.0, rvol=None, block=None)

    def test_signal_text(self):
        """12/12 밤 '신호알람도 가독성 좋게': 제목 (전략 매수 신호 · 종목 가격 · 한국 시각) / 이유 / 익절·손절 계획"""
        self.assertEqual(self.B.signal_text(self.vw()), "😊 반등 +4 매수 신호 · <b>CODX</b> $2.45 · 한국 00:30\nVWAP 아래 2.6σ 반등 · 갭 +31%\n"
                                                        "익절 +4% $2.55 · 손절 -6% $2.30 · 최대 60분")
        bf = dict(strategy="BF", tk="MOBX", px=2.2, t_detect=self.vw()["t_detect"], trigger=2.19, pole_pct=6.5, pb_bars=1, L=2.1,
                  close_px=2.21, chg=34.2)
        self.assertEqual(self.B.signal_text(bf), "🚩 깃발 매수 신호 · <b>MOBX</b> $2.20 · 한국 00:30\n"
                                                 "기준가 $2.19 돌파 (1분봉 $2.21 마감 확인) · 깃대 +6.5% · 눌림 1봉 · 오늘 +34%\n"
                                                 "익절 +4% $2.29 · 손절 -6% $2.07 · 최대 60분")
        self.assertEqual(self.B.strategy_line(), "실전 😊 반등 +4 · 익절 +4% / 손절 -6% · 최대 60분")

    def test_auto_approve_one_line(self):
        urllib.request.urlopen = FakeToss(3445.35, 2.45).urlopen
        store.save_positions({})
        st = {"signals": {"1": self.vw()}}
        self.B.auto_approve(st, "1", 99)
        text, buttons = self.edits[-1]
        amount = round(3445.35 * 0.48, 2)
        self.assertEqual(text, self.B.signal_text(self.vw()) + "\n"
                               f"🤖 자동 매수 <b>${amount:,.2f}</b> (계좌 48%) · 약 {int(amount // 2.45)}주 · 1/2종목")
        self.assertEqual(buttons, [[{"text": "❌ 승인 취소", "callback_data": "cancel:CODX"}]])
        self.assertEqual(store.load_positions()["CODX"]["status"], "APPROVED")
        store.save_positions({"AAA": {"status": "OPEN", "budget": 1600}, "BBB": {"status": "OPEN", "budget": 1600}})
        st["signals"]["2"] = self.vw("DDD")
        self.B.auto_approve(st, "2", 100)
        self.assertTrue(self.edits[-1][0].endswith("\n⏭ 안 삼 - 2종목 보유 중 (AAA, BBB)"))


CZ_ENV = dict(EXIT_MODE="pct", TP_PCT="5", SL_PCT="5", MAX_HOLD_MIN="0", FEE_PCT="0", BE_TRIGGER_PCT="1000",
              ACCEPT_STRATEGY="BF,CZ", MAX_POSITIONS="4", POSITION_PCT="25", CASH_RESERVE_PCT="0", FORCE_EXIT_KST="05:30",
              ACCOUNT_STOP_PCT="5")   # 12/12 밤 실전 두 가지 (20% x 5 -> 25% x 4, 계좌 -4 -> -5%)
CZ_PLAN = dict(kind="cz", L=2.2, sl_buffer_pct=3.0, max_risk_pct=10.0, arm_pct=10.0, arm_within_min=180.0, need_pct=10.0, bar_min=3)


class CZToss(Held):
    """보유 CODX + 조건주문 (등록·조회·취소) + 시장가 매도 기록"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.conds, self.sells, self.cancelled = {}, [], []

    def urlopen(self, req, timeout=None):
        url, m = req.full_url, req.get_method()
        if "/conditional-orders" in url:
            if m == "POST":
                d = json.loads(req.data)
                cid = f"C{len(self.conds) + 1}"
                self.conds[cid] = (d["first"]["orderSide"], d["first"]["triggerPrice"], d["quantity"])
                return self.resp({"result": {"conditionalOrderId": cid}})
            cid = url.rsplit("/", 1)[-1]
            if cid not in self.conds:
                raise self.err(404, "not-found", "없음")
            if m == "DELETE":
                self.cancelled.append(cid)
                self.conds.pop(cid)
            return self.resp({"result": {}})
        if "/orders" in url and m == "POST" and json.loads(req.data)["side"] == "SELL":
            self.sells.append(int(json.loads(req.data)["quantity"]))
            return self.resp({"result": {"orderId": f"S{len(self.sells)}"}})
        return super().urlopen(req, timeout)


class CZLive(unittest.TestCase):
    """12/12 밤 사용자 '실전매매 두가지로 (🚩 깃발 + 🎯 C자리) · 20% 비중 · 최대 5개'. C자리 = strategy CZ (plan 으로 손절 계산,
    익절 조건주문 없음) + CZ_EXIT (vw_live 가 본 3분봉 음봉 · 3시간) -> bot.py close_req -> monitor.py 시장가 매도"""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in CZ_ENV}
        os.environ.update(CZ_ENV)
        for f in ("tok.json", "tok.json.lock", "pos.json", "day.json"):
            p = os.path.join(TMP, f)
            if os.path.exists(p):
                os.remove(p)
        import bot
        import monitor
        self.B, self.M = importlib.reload(bot), importlib.reload(monitor)
        self.M.DAY_FILE = os.path.join(TMP, "day.json")
        self.M.is_market_open = lambda now=None: True
        self.M.is_flatten_time = lambda now=None: False
        self.edits, self.sent, self.runs = [], [], []
        self.B.edit_message = lambda chat, mid, text, buttons=None: self.edits.append((text, buttons))
        self.B.send_message = lambda chat, text, buttons=None: self.sent.append(text) or 7
        self.B.run_monitor_now = lambda: self.runs.append(1)
        self.M.send_message = lambda chat, text: self.sent.append(text)
        self._orig = urllib.request.urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def sig(self, age_sec=5, **kw):
        t = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age_sec)).isoformat()
        return dict(dict(strategy="CZ", tk="CODX", px=2.45, t_detect=t, L=2.2, SL=2.21, M=2.5, S=1.6, H=3.4, chg_d=41.0, volx=2.0,
                         ratio=1.5, Ta=60.0, variant="기본180", plan=CZ_PLAN, block=None), **kw)

    def test_names(self):
        self.assertEqual(self.B.strat_name("CZ"), "🎯 C자리 +10")
        self.assertEqual(self.B.strategy_line(), "실전 🚩 깃발 +5 · 익절 +5% / 손절 -5%\n실전 🎯 C자리 +10 · 손절 지지 -3% (최대 -10%) · "
                                                 "+10% 뒤 3분봉 첫 음봉 (시간 정리는 신호마다)")
        s = self.sig()
        self.assertEqual(self.B.signal_text(s).split("\n")[1:], ["어제 +41% 급등 → 반값 $2.50 아래 매집 · 거래량 2.0배",
                                                                 "손절 약 $2.21 (-9.8%, 지지 $2.20 -3%) · +10% $2.70 닿고 3분봉 첫 음봉에 익절",
                                                                 "3시간 안에 +10% 못 가면 정리"])
        self.assertTrue(self.B.signal_text(s).startswith("🎯 C자리 +10 매수 신호 · <b>CODX</b> $2.45 · 한국 "))
        self.assertEqual(self.B.signal_text(self.sig(surge="pre", chg_d=50.0)).split("\n")[1],   # 12/13 프리장 급등 종목
                         "오늘 프리장 +50% 급등 → 반값 $2.50 아래 매집 · 거래량 2.0배")
        self.assertEqual(self.B.signal_text(self.sig(entry="base", near=2.27, volx=None)).split("\n")[1],   # 12/16 C자리 매집 진입
                         "어제 +41% 급등 → 반값 $2.50 아래 매집 · 지지 $2.20 60분 버팀 · 지지 +2.3% 에서 매집 매수")
        self.assertEqual(self.M.exit_label("acct"), "계좌 -5% 청산")

    def test_notice_relayed_for_live_strategies_only(self):
        """감시 알림 (bf_live·vw_live 가 strategy=NOTICE 로 쓴 문구) -> 받는 전략 (BF,CZ) 이고 10분 안 된 것만 🔴 텔레그램"""
        t = self.sig()["t_detect"]
        for src in ("CZ", "BF", "VW"):
            self.B.on_signal({"signals": {}}, dict(strategy="NOTICE", src=src, kind="zone", tk="ABC", t_detect=t, text=f"⏳ {src}"))
        self.B.on_signal({"signals": {}}, dict(strategy="NOTICE", src="CZ", kind="zone", tk="ABC", t_detect=self.sig(age_sec=700)["t_detect"],
                                               text="⏳ 늦음"))
        self.assertEqual(self.sent, ["⏳ CZ", "⏳ BF"])
        self.assertEqual(store.load_positions(), {})                             # 주문과 무관

    def test_auto_approve_25pct_and_plan(self):
        urllib.request.urlopen = FakeToss(5000.0, 2.45).urlopen
        store.save_positions({"AAA": {"status": "OPEN", "budget": 1000, "source": "BF"}})
        st = {"signals": {"1": self.sig()}}
        self.B.auto_approve(st, "1", 99)
        p = store.load_positions()["CODX"]
        self.assertEqual((p["status"], p["source"], p["plan"], p["budget"]), ("APPROVED", "CZ", CZ_PLAN, round(6000 * 0.25, 2)))
        self.assertIn("(계좌 25%)", self.edits[-1][0])
        self.assertIn("2/4종목", self.edits[-1][0])

    def test_cz_exit_marks_close_and_runs_monitor(self):
        store.save_positions({"CODX": {"status": "OPEN", "source": "CZ", "plan": CZ_PLAN}})
        self.B.on_signal({"signals": {}}, dict(strategy="CZ_EXIT", tk="CODX", kind="cz_red", why="+10% 뒤 3분봉 음봉 (뉴욕 10:21)",
                                               t_detect=self.sig()["t_detect"]))
        p = store.load_positions()["CODX"]
        self.assertEqual((p["close_req"], p["close_req_why"], len(self.runs), self.sent), ("cz_red", "+10% 뒤 3분봉 음봉 (뉴욕 10:21)", 1, []))

    def test_cz_exit_ignored_unless_cz_position(self):
        store.save_positions({"CODX": {"status": "OPEN", "source": "BF"}})       # 같은 종목을 깃발로 보유
        ex = dict(strategy="CZ_EXIT", tk="CODX", kind="cz_time", why="3시간", t_detect=self.sig()["t_detect"])
        self.B.on_signal({"signals": {}}, ex)
        self.assertNotIn("close_req", store.load_positions()["CODX"])
        store.save_positions({})
        self.B.on_signal({"signals": {}}, ex)                                       # 손절로 이미 정리
        self.assertEqual((store.load_positions(), self.runs), ({}, []))
        store.save_positions({"CODX": {"status": "APPROVED", "source": "CZ"}})     # 주문 전이면 승인 취소
        self.B.on_signal({"signals": {}}, ex)
        self.assertEqual(store.load_positions(), {})
        store.save_positions({"CODX": {"status": "OPEN", "source": "CZ"}})         # 30분 넘게 지난 요청
        self.B.on_signal({"signals": {}}, dict(ex, t_detect=self.sig(age_sec=1900)["t_detect"]))
        self.assertNotIn("close_req", store.load_positions()["CODX"])

    def test_cz_exit_not_accepted_when_cz_off(self):
        os.environ["ACCEPT_STRATEGY"] = "BF"
        B = importlib.reload(self.B)
        B.run_monitor_now = lambda: self.runs.append(1)
        store.save_positions({"CODX": {"status": "OPEN", "source": "CZ"}})
        B.on_signal({"signals": {}}, dict(strategy="CZ_EXIT", tk="CODX", kind="cz_red", why="x", t_detect=self.sig()["t_detect"]))
        self.assertNotIn("close_req", store.load_positions()["CODX"])

    def test_levels_from_actual_fill(self):
        M = self.M
        pos = {"plan": CZ_PLAN}
        self.assertEqual(M.levels_for(pos, 2.46), (2.21, None))                  # max(2.2 x 0.97, 2.46 x 0.9 = 2.214)
        self.assertEqual(M.levels_for(pos, 2.30), (2.13, None))                  # 지지 2.2 -3% = 2.134
        self.assertIsNone(M.levels_for(pos, 2.12))                               # 체결가가 손절가 아래
        self.assertEqual(M.levels_for({"signal_low": 2.0}, 2.40), (2.28, 2.52))  # 깃발은 그대로 -5% / +5%

    def test_fill_message(self):
        M = self.M
        now = M.datetime.now(M.ET)
        M.flatten_time = lambda n: now + M.timedelta(minutes=400)
        urllib.request.urlopen = Held(400, 2.46).urlopen
        store.save_positions({"CODX": {"status": "PENDING", "chat_id": "1", "account_seq": "ACC", "order_qty": 400, "first_qty": 400,
                                       "base_qty": 0, "base_avg": 0, "ordered_at": M.now_iso(), "source": "CZ", "plan": CZ_PLAN}})
        M.manage_open = lambda *a, **k: None
        M.handle_pending(M.toss_get_token(), "CODX", store.load_positions()["CODX"])
        p = store.load_positions()["CODX"]
        self.assertEqual((p["status"], p["SL"], p["TP"]), ("OPEN", 2.21, None))
        dead = M.datetime.fromisoformat(p["filled_at"]) + M.timedelta(minutes=180)
        flat = now + M.timedelta(minutes=400)
        self.assertEqual(self.sent[-1], "✅ 🎯 C자리 · <b>CODX</b> 매수 체결 $2.46 × 400주 ($984.00)\n"
                                        "손절 $2.21 (-10.2%) · +10% $2.71 닿고 3분봉 첫 음봉에 익절\n"
                                        f"{dead.astimezone(M.KST):%H:%M} 까지 +10% 못 가면 정리 · 늦어도 {flat.astimezone(M.KST):%H:%M} 전량 청산")

    def open_pos(self, **kw):
        store.save_positions({"CODX": dict(dict(status="OPEN", chat_id="1", account_seq="ACC", buy_price=2.46, quantity=400, base_qty=0,
                                                filled_at=self.M.now_iso(), source="CZ", plan=CZ_PLAN, SL=2.21, TP=None,
                                                exits_announced=True), **kw)})
        return store.load_positions()["CODX"]

    def test_only_stop_conditional(self):
        T = CZToss(400, 2.46)
        urllib.request.urlopen = T.urlopen
        M = self.M
        M.manage_open(M.toss_get_token(), "CODX", self.open_pos())
        self.assertEqual(list(T.conds.values()), [("SELL", "2.21", "400")])     # 손절 하나, 익절 조건주문 없음
        p = store.load_positions()["CODX"]
        self.assertEqual((p["sl_id"], p.get("tp_id"), p["status"]), ("C1", None, "OPEN"))
        M.manage_open(M.toss_get_token(), "CODX", p)                             # 다음 실행: 살아 있으면 그대로
        self.assertEqual(len(T.conds), 1)
        self.assertEqual(self.sent, [])

    def test_close_request_sells_and_reports(self):
        T = CZToss(400, 2.71)
        urllib.request.urlopen = T.urlopen
        M = self.M
        M.save_day(dict(date=f"{M.datetime.now(M.ET):%Y-%m-%d}", start_eq=5000.0, realized=0.0))
        T.conds["C1"] = ("SELL", "2.21", "400")
        pos = self.open_pos(sl_id="C1", close_req="cz_red", close_req_why="+10% 뒤 3분봉 음봉 (뉴욕 10:21)")
        M.manage_open(M.toss_get_token(), "CODX", pos)
        p = store.load_positions()["CODX"]
        self.assertEqual((T.sells, T.cancelled, p["status"], p["close_kind"], p["sl_id"]), ([400], ["C1"], "CLOSING", "cz_red", None))
        T.qty = 0                                                                 # 매도 체결
        M.handle_closing(M.toss_get_token(), "CODX", p)
        self.assertEqual(store.load_positions(), {})
        self.assertTrue(self.sent[-1].startswith("🟢 <b>3분봉 음봉 청산</b> · 🎯 C자리 · <b>CODX</b> <b>+10.2%</b> (+$100.00)"), self.sent[-1])

    def test_time_close_label(self):
        self.assertEqual(self.M.exit_label("cz_time"), "시간 정리 (+10% 못 감)")

    def test_stop_hit_resolves_as_stop(self):
        T = CZToss(0, 2.20)                                                       # 토스 손절 조건주문 실행 -> 보유 0
        urllib.request.urlopen = T.urlopen
        M = self.M
        M.manage_open(M.toss_get_token(), "CODX", self.open_pos(sl_id="C9"))   # C9 = not-found (실행됨)
        self.assertEqual(store.load_positions(), {})
        self.assertTrue(self.sent[-1].startswith("🔴 <b>손절</b> · 🎯 C자리 · <b>CODX</b> <b>-10.2%</b>"), self.sent[-1])


CZ20_ENV = dict(CZ_ENV, ACCEPT_STRATEGY="CZ", POSITION_PCT="24", CASH_RESERVE_PCT="4", CZ_ARM_PCT="20", CZ_EXIT="tp")   # 12/24 서버 bot.env
CZ20_PLAN = dict(CZ_PLAN, arm_pct=20.0, arm_within_min=240.0, need_pct=20.0, exit="tp", tp_pct=20.0)


class CZ20Live(CZLive):
    """12/24 사용자 '그거 넣어서 실전매매 돌려보자' = 🎯 C자리 매집 넓게 +20 하나만 (4종목 x 24% + 현금 4%). 손절 조건주문 +
    체결가 +20% 익절 조건주문 (plan.tp_pct), 4시간 정리는 vw_live CZ_EXIT. 음봉 청산 없음"""

    def setUp(self):
        self._env20 = {k: os.environ.get(k) for k in CZ20_ENV}
        os.environ.update(CZ20_ENV)
        CZLive.setUp(self)
        os.environ.update(CZ20_ENV)
        import bot
        import monitor
        self.B, self.M = importlib.reload(bot), importlib.reload(monitor)
        self.M.DAY_FILE = os.path.join(TMP, "day.json")
        self.M.is_market_open = lambda now=None: True
        self.M.is_flatten_time = lambda now=None: False
        self.B.edit_message = lambda chat, mid, text, buttons=None: self.edits.append((text, buttons))
        self.B.send_message = lambda chat, text, buttons=None: self.sent.append(text) or 7
        self.B.run_monitor_now = lambda: self.runs.append(1)
        self.M.send_message = lambda chat, text: self.sent.append(text)

    def tearDown(self):
        CZLive.tearDown(self)
        for k, v in self._env20.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def sig(self, age_sec=5, **kw):
        return CZLive.sig(self, age_sec, **dict(dict(variant="넓게20", plan=CZ20_PLAN, entry="base", near=2.27, volx=1.0, Ta=330.0), **kw))

    def test_names(self):
        self.assertEqual(self.B.strat_name("CZ"), "🎯 C자리 +20")
        self.assertEqual(self.B.strategy_line(), "실전 🎯 C자리 +20 · 어제 급등만 · 익절 +20% · 손절 지지 -3% (최대 -10%) (시간 정리는 신호마다)")
        self.assertEqual(self.B.signal_text(self.sig()).split("\n")[1:],
                         ["어제 +41% 급등 → 반값 $2.50 아래 매집 · 지지 $2.20 330분 버팀 · 지지 +2.3% 에서 매집 매수",
                          "손절 약 $2.21 (-9.8%, 지지 $2.20 -3%) · +20% $2.94 닿으면 바로 익절",
                          "4시간 안에 +20% 못 가면 정리"])

    def test_auto_approve_24pct_and_plan(self):
        urllib.request.urlopen = FakeToss(5000.0, 2.45).urlopen
        store.save_positions({"AAA": {"status": "OPEN", "budget": 1000, "source": "CZ"}})
        self.B.auto_approve({"signals": {"1": self.sig()}}, "1", 99)
        p = store.load_positions()["CODX"]
        self.assertEqual((p["status"], p["source"], p["plan"], p["budget"]), ("APPROVED", "CZ", CZ20_PLAN, round(6000 * 0.24, 2)))
        self.assertIn("2/4종목", self.edits[-1][0])

    def test_levels_from_actual_fill(self):
        M = self.M
        self.assertEqual(M.levels_for({"plan": CZ20_PLAN}, 2.46), (2.21, 2.95))   # 손절 max(2.134, 2.214) · 익절 2.46 x 1.2 = 2.952
        self.assertEqual(M.levels_for({"plan": CZ20_PLAN}, 2.30), (2.13, 2.76))
        self.assertIsNone(M.levels_for({"plan": CZ20_PLAN}, 2.12))
        self.assertEqual(M.levels_for({"plan": CZ_PLAN}, 2.46), (2.21, None))     # 예전 +10 뒤 음봉 버전은 그대로

    def test_fill_message(self):
        M = self.M
        now = M.datetime.now(M.ET)
        M.flatten_time = lambda n: now + M.timedelta(minutes=400)
        urllib.request.urlopen = Held(400, 2.46).urlopen
        store.save_positions({"CODX": {"status": "PENDING", "chat_id": "1", "account_seq": "ACC", "order_qty": 400, "first_qty": 400,
                                       "base_qty": 0, "base_avg": 0, "ordered_at": M.now_iso(), "source": "CZ", "plan": CZ20_PLAN}})
        M.manage_open = lambda *a, **k: None
        M.handle_pending(M.toss_get_token(), "CODX", store.load_positions()["CODX"])
        p = store.load_positions()["CODX"]
        self.assertEqual((p["status"], p["SL"], p["TP"]), ("OPEN", 2.21, 2.95))
        dead = M.datetime.fromisoformat(p["filled_at"]) + M.timedelta(minutes=240)
        flat = now + M.timedelta(minutes=400)
        self.assertEqual(self.sent[-1], "✅ 🎯 C자리 · <b>CODX</b> 매수 체결 $2.46 × 400주 ($984.00)\n"
                                        "익절 $2.95 (+19.9%) · 손절 $2.21 (-10.2%)\n"
                                        f"{dead.astimezone(M.KST):%H:%M} 까지 +20% 못 가면 정리 · 늦어도 {flat.astimezone(M.KST):%H:%M} 전량 청산")

    def test_only_stop_conditional(self):
        """+20 버전은 손절 + 익절 조건주문 둘 다 (예전 버전 시험 대신)"""
        T = CZToss(400, 2.60)
        urllib.request.urlopen = T.urlopen
        M = self.M
        M.manage_open(M.toss_get_token(), "CODX", self.open_pos(plan=CZ20_PLAN, TP=2.95))
        self.assertEqual(sorted(T.conds.values()), [("SELL", "2.21", "400"), ("SELL", "2.95", "400")])
        p = store.load_positions()["CODX"]
        self.assertEqual((sorted([p["sl_id"], p["tp_id"]]), p["status"]), (["C1", "C2"], "OPEN"))
        M.manage_open(M.toss_get_token(), "CODX", p)
        self.assertEqual((len(T.conds), self.sent), (2, []))

    def test_tp_hit_resolves_as_tp(self):
        T = CZToss(0, 2.95)                                                       # 토스 익절 조건주문 실행 -> 보유 0
        urllib.request.urlopen = T.urlopen
        T.conds["C1"] = ("SELL", "2.21", "400")
        M = self.M
        M.save_day(dict(date=f"{M.datetime.now(M.ET):%Y-%m-%d}", start_eq=5000.0, realized=0.0))
        M.manage_open(M.toss_get_token(), "CODX", self.open_pos(plan=CZ20_PLAN, TP=2.95, sl_id="C1", tp_id="C9"))
        self.assertEqual((store.load_positions(), T.cancelled), ({}, ["C1"]))
        self.assertTrue(self.sent[-1].startswith("🟢 <b>익절</b> · 🎯 C자리 · <b>CODX</b> <b>+19.9%</b> (+$196.00)"), self.sent[-1])

    def test_time_close_label(self):
        self.assertEqual(self.M.exit_label("cz_time", need=20.0), "시간 정리 (+20% 못 감)")
        self.assertEqual(self.M.exit_label("cz_time"), "시간 정리 (+10% 못 감)")

    def test_close_request_sells_and_reports(self):
        T = CZToss(400, 2.40)
        urllib.request.urlopen = T.urlopen
        M = self.M
        M.save_day(dict(date=f"{M.datetime.now(M.ET):%Y-%m-%d}", start_eq=5000.0, realized=0.0))
        T.conds.update(C1=("SELL", "2.21", "400"), C2=("SELL", "2.95", "400"))
        pos = self.open_pos(plan=CZ20_PLAN, TP=2.95, sl_id="C1", tp_id="C2", close_req="cz_time", close_req_why="4시간 안에 +20% 못 감")
        M.manage_open(M.toss_get_token(), "CODX", pos)
        p = store.load_positions()["CODX"]
        self.assertEqual((T.sells, sorted(T.cancelled), p["status"], p["close_kind"]), ([400], ["C1", "C2"], "CLOSING", "cz_time"))
        T.qty = 0
        M.handle_closing(M.toss_get_token(), "CODX", p)
        self.assertTrue(self.sent[-1].startswith("🔴 <b>시간 정리 (+20% 못 감)</b> · 🎯 C자리 · <b>CODX</b> <b>-2.4%</b>"), self.sent[-1])

    def test_notice_relayed_for_live_strategies_only(self):
        """실전 = C자리만 -> 깃발·반등 감시 알림은 안 보냄"""
        t = self.sig()["t_detect"]
        for src in ("CZ", "BF", "VW"):
            self.B.on_signal({"signals": {}}, dict(strategy="NOTICE", src=src, kind="zone", tk="ABC", t_detect=t, text=f"⏳ {src}"))
        self.assertEqual(self.sent, ["⏳ CZ"])

    test_auto_approve_25pct_and_plan = None                                        # 위 24% 시험으로 대신


TWO_ENV = dict(EXIT_MODE="pct", TP_PCT="5", SL_PCT="5", MAX_HOLD_MIN="0", TP_PCT_VW="4", SL_PCT_VW="6", MAX_HOLD_MIN_VW="60",
               FEE_PCT="0", BE_TRIGGER_PCT="1000", ACCEPT_STRATEGY="BF,VW", MAX_POSITIONS="2", POSITION_PCT="50",
               CASH_RESERVE_PCT="0", FORCE_EXIT_KST="05:30", ACCOUNT_STOP_PCT="5", BUY_END_KST_BF="01:00")   # 12/18 서버 bot.env


class TwoLive(unittest.TestCase):
    """12/18 사용자 '실전 = 깃발 (1시까지) + 반등 · C자리는 모의로 · 최대 2종목 50대50': 두 전략 익절·손절·보유 시간이 달라
    bot.env 전략별 키 (TP_PCT_VW ...) 를 monitor·bot 이 같이 씀. 깃발은 공통 키 (+5/-5 · 시간 청산 없음)"""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in TWO_ENV}
        os.environ.update(TWO_ENV)
        import bot
        import monitor
        self.B, self.M = importlib.reload(bot), importlib.reload(monitor)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        import bot
        import monitor
        importlib.reload(bot), importlib.reload(monitor)

    def test_names_and_strategy_line(self):
        self.assertEqual((self.B.strat_name("BF"), self.B.strat_name("VW")), ("🚩 깃발 +5", "😊 반등 +4"))
        self.assertEqual(self.B.strategy_line(), "실전 🚩 깃발 +5 · 익절 +5% / 손절 -5% · 새 매수 한국 01:00 까지\n"
                                                 "실전 😊 반등 +4 · 익절 +4% / 손절 -6% · 최대 60분")

    def test_signal_cards_use_own_exits(self):
        t = datetime.datetime.now(datetime.timezone.utc).isoformat()
        vw = dict(strategy="VW", tk="NXL", px=2.0, t_detect=t, dist_sigma=2.6, gap=15.0)
        self.assertEqual(self.B.signal_text(vw).split("\n")[1:], ["VWAP 아래 2.6σ 반등 · 갭 +15%", "익절 +4% $2.08 · 손절 -6% $1.88 · 최대 60분"])
        bf = dict(strategy="BF", tk="KYNB", px=2.0, t_detect=t, trigger=2.0, pole_pct=8.0, pb_bars=2)
        self.assertEqual(self.B.signal_text(bf).split("\n")[2], "익절 +5% $2.10 · 손절 -5% $1.90")

    def test_levels_and_hold_by_strategy(self):
        M = self.M
        self.assertEqual(M.levels_for({"signal_low": 2.0, "source": "BF"}, 2.40), (2.28, 2.52))
        self.assertEqual(M.levels_for({"source": "VW"}, 2.40), (2.26, 2.50))          # 2.40 x 0.94 = 2.256 · x 1.04 = 2.496
        self.assertEqual((M.hold_for({"source": "VW"}), M.hold_for({"source": "BF"}), M.hold_for({})), (60.0, 0.0, 0.0))
        self.assertEqual((M.exit_label("time", "", 60.0), M.exit_label("acct")), ("시간 청산 (60분)", "계좌 -5% 청산"))

    def test_fill_text_time_exit_only_for_vw(self):
        M = self.M
        now = M.datetime.now(M.timezone.utc)
        M.flatten_time = lambda n: now + M.timedelta(minutes=300)
        dead = now + M.timedelta(minutes=60)
        vw = M.fill_text("NXL", 2.40, 100, 100, 100, (2.26, 2.50), now.isoformat(), None, "VW", hold=60.0)
        self.assertTrue(vw.endswith(f"{dead.astimezone(M.KST):%H:%M} 시간 청산"))
        bf = M.fill_text("KYNB", 2.40, 100, 100, 100, (2.28, 2.52), now.isoformat(), None, "BF", hold=0.0)
        self.assertTrue(bf.endswith("전량 청산"))

    def test_half_and_half(self):
        self.assertEqual(self.B.account_plan(1000.0, {})["amount"], 500.0)
        held = {"KYNB": dict(status="OPEN", budget=500.0)}
        self.assertEqual(self.B.account_plan(500.0, held)["amount"], 500.0)          # 두 번째 = 남은 돈 (monitor 가 3% 남기고 주문)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
