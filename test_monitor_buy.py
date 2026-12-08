# -*- coding: utf-8 -*-
"""monitor.py 매수 수량 시험 (python test_monitor_buy.py) - 12/07 UPLD·HMR 422 insufficient-buying-power 재현.
70/30 두 번째 자리는 승인 금액 = 남은 예수금 전부 -> 예수금의 99.9% 시장가 주문 -> 토스 거절.
가짜 토스(urlopen 바꿔치기): 주문액 > 예수금 x (1 - 토스 여유분) 이면 422 (실제 요청 없음)"""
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
        self.assertIn("시장가 매수 주문 접수", self.sent[-1])
        self.assertNotIn("줄여", self.sent[-1])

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
        self.assertEqual((pos["status"], pos["order_qty"]), ("PENDING", 898))
        self.assertIn("927주 → 898주", self.sent[-1])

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


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
