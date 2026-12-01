# -*- coding: utf-8 -*-
"""토스 토큰 공유 시험 (python test_toss_token.py) - 11/30 401 token-revoked 재현: 다른 프로그램이 새 토큰을 받으면
기존 토큰은 무효. 가짜 토스 서버(urlopen 바꿔치기)로 bot.py · monitor.py · toss_quote.py 를 확인 (실제 요청 없음)"""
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
                  POSITIONS_LOCK=os.path.join(TMP, "pos.lock"), TOSS_TOKEN_CACHE=os.path.join(TMP, "tok.json"))
import toss_token  # noqa: E402

toss_token.CACHE = os.environ["TOSS_TOKEN_CACHE"]


class FakeToss:
    """토스처럼: 마지막으로 발급한 토큰만 유효. /oauth2/token 은 새 토큰 발급, 나머지는 토큰 검사 후 응답"""

    def __init__(self):
        self.n, self.valid, self.log = 0, None, []

    def issue(self):
        self.n += 1
        self.valid = f"T{self.n}"
        return self.valid

    def urlopen(self, req, timeout=None):
        url = req.full_url
        if url.endswith("/oauth2/token"):
            self.log.append(("token",))
            return self.resp({"access_token": self.issue()})
        tok = (req.get_header("Authorization") or "").replace("Bearer ", "")
        self.log.append((req.get_method(), url.split(".com")[1], tok))
        if tok != self.valid:
            body = json.dumps({"error": {"code": "token-revoked", "message": "새로 발급된 토큰으로 대체"}}).encode()
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(body))
        if "/prices" in url:
            return self.resp({"result": [{"lastPrice": "1.23"}]})
        if "/orders" in url:
            return self.resp({"result": {"orderId": "O1"}})
        return self.resp({"result": {"ok": True}})

    @staticmethod
    def resp(d):
        class R(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return R(json.dumps(d).encode())


class Base(unittest.TestCase):
    def setUp(self):
        for f in ("tok.json", "tok.json.lock"):
            p = os.path.join(TMP, f)
            if os.path.exists(p):
                os.remove(p)
        self.T = FakeToss()
        self._orig = urllib.request.urlopen
        urllib.request.urlopen = self.T.urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig

    def other_program_issues(self):
        """다른 프로그램이 공유 파일을 안 쓰고 새로 발급한 상황 (= 예전 코드, 11/30)"""
        return self.T.issue()


class Cache(Base):
    def test_reuse_within_max_age(self):
        a = toss_token.get(self.T.issue, now=1000)
        b = toss_token.get(self.T.issue, now=1300)
        self.assertEqual((a, b, self.T.n), ("T1", "T1", 1))

    def test_reissue_after_max_age(self):
        toss_token.get(self.T.issue, now=1000)
        self.assertEqual(toss_token.get(self.T.issue, now=1000 + 601), "T2")

    def test_bad_token_uses_newer_cache_without_issuing(self):
        old = toss_token.get(self.T.issue, now=1000)
        new = toss_token.get(self.T.issue, bad="T1", now=1001)        # 내가 401 -> 새로 발급 (T2)
        self.assertEqual(new, "T2")
        again = toss_token.get(self.T.issue, bad=old, now=1002)       # 다른 프로그램도 T1 로 401 -> 파일의 T2 사용
        self.assertEqual((again, self.T.n), ("T2", 2))

    def test_file_permission_and_no_token_in_other_files(self):
        toss_token.get(self.T.issue)
        with open(toss_token.CACHE, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["token"], "T1")
        if os.name == "posix":
            self.assertEqual(os.stat(toss_token.CACHE).st_mode & 0o777, 0o600)


class Monitor(Base):
    def setUp(self):
        super().setUp()
        import monitor
        self.M = importlib.reload(monitor)

    def test_order_retries_once_after_revoked(self):
        tok = self.M.toss_get_token()                                   # 이번 실행 시작 때 받은 토큰 T1
        self.other_program_issues()                                     # 다른 곳이 T2 발급 (파일은 아직 T1) -> T1 무효
        r = self.M.place_market_buy(tok, "ACC", "TSQ", 58)
        self.assertEqual(r["result"]["orderId"], "O1")
        posts = [x for x in self.T.log if x[0] == "POST"]
        self.assertEqual(len(posts), 2)                                 # 401 한 번 + 성공 한 번 (주문 중복 없음)

    def test_shared_token_picked_up_without_new_issue(self):
        tok = self.M.toss_get_token()                                   # T1
        new = toss_token.get(self.T.issue, bad=tok)                     # bf_live 가 401 받고 T2 발급해 파일에 저장
        self.assertEqual(new, "T2")
        n = self.T.n
        self.assertEqual(self.M.get_current_price(tok, "TSQ"), 1.23)
        self.assertEqual(self.T.n, n)                                   # monitor 는 새로 발급하지 않고 파일의 T2 사용

    def test_non_401_error_not_retried(self):
        self.M.toss_get_token()
        calls = []

        def boom(req, timeout=None):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 422, "x", {}, io.BytesIO(b"{}"))
        urllib.request.urlopen = boom
        with self.assertRaises(urllib.error.HTTPError):
            self.M.place_market_buy("T1", "ACC", "TSQ", 1)
        self.assertEqual(len(calls), 1)


class Bot(Base):
    def setUp(self):
        super().setUp()
        import bot
        self.B = importlib.reload(bot)

    def test_bot_get_retries_after_revoked(self):
        tok = self.B.toss_get_token()
        self.other_program_issues()
        self.assertEqual(self.B.get_price(tok, "TSQ"), 1.23)


class Quote(Base):
    def test_quote_shares_token_with_monitor(self):
        sys.path.insert(0, HERE)
        import toss_quote
        q = toss_quote.TossQuote(token_cache=toss_token.CACHE)
        self.assertEqual(q.price("TSQ"), 1.23)                          # T1 발급
        import monitor
        M = importlib.reload(monitor)
        M.toss_get_token()                                              # monitor 는 파일의 T1 그대로 (새 발급 없음)
        self.assertEqual(self.T.n, 1)
        for _ in range(5):
            q.price("TSQ")
            M.get_current_price("T1", "TSQ")
        self.assertEqual(self.T.n, 1)                                   # 번갈아 써도 서로 끊지 않음
        self.assertFalse(any(x[0] != "token" and x[2] != "T1" for x in self.T.log))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
