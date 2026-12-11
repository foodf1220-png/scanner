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
        self.assertEqual(self.B.signal_text(self.vw()), "📉 A 바닥 반등 · <b>CODX</b> $2.45 · 00:30\nVWAP 아래 2.6σ 반등 · 갭 +31%")
        bf = dict(strategy="BF", tk="MOBX", px=2.2, t_detect=self.vw()["t_detect"], trigger=2.19, pole_pct=6.5, pb_bars=1, L=2.1)
        self.assertEqual(self.B.signal_text(bf), "🚩 Bull Flag · <b>MOBX</b> $2.20 · 00:30\n기준가 $2.19 돌파 · 깃대 +6.5% · 눌림 1봉")
        self.assertEqual(self.B.strategy_line(), "실전 📉 A 바닥 반등 · 익절 +4% / 손절 -6% · 최대 60분")

    def test_auto_approve_one_line(self):
        urllib.request.urlopen = FakeToss(3445.35, 2.45).urlopen
        store.save_positions({})
        st = {"signals": {"1": self.vw()}}
        self.B.auto_approve(st, "1", 99)
        text, buttons = self.edits[-1]
        amount = round(3445.35 * 0.48, 2)
        self.assertEqual(text, "📉 A 바닥 반등 · <b>CODX</b> $2.45 · 00:30\nVWAP 아래 2.6σ 반등 · 갭 +31%\n"
                               f"🤖 자동 매수 <b>${amount:,.2f}</b> (계좌 48%) · 약 {int(amount // 2.45)}주 · 1/2종목")
        self.assertEqual(buttons, [[{"text": "❌ 승인 취소", "callback_data": "cancel:CODX"}]])
        self.assertEqual(store.load_positions()["CODX"]["status"], "APPROVED")
        store.save_positions({"AAA": {"status": "OPEN", "budget": 1600}, "BBB": {"status": "OPEN", "budget": 1600}})
        st["signals"]["2"] = self.vw("DDD")
        self.B.auto_approve(st, "2", 100)
        self.assertTrue(self.edits[-1][0].endswith("\n⏭ 안 삼 - 2종목 보유 중 (AAA, BBB)"))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
