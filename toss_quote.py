# -*- coding: utf-8 -*-
"""
toss_quote.py - 토스 실시간 현재가 (bf_live.py 돌파 확인용, toss_api_docs.md 6. 현재가 조회)

  GET /api/v1/prices?symbols={SYMBOL}  (헤더: Authorization)  ->  result[0].lastPrice
  키: 환경변수 TOSS_CLIENT_ID / TOSS_CLIENT_SECRET, 없으면 서버 bot.env (TOSS_ENV_FILE) 에서 그 두 줄만 읽음
  토스는 등록된 서버 고정 IP 에서만 응답 -> PC 에서는 키가 없어 꺼짐 (bf_live 는 야후 1분봉으로 대신 확인)
  토큰: toss/toss_token.py 로 bot.py·monitor.py 와 같은 토큰을 씀 (각자 발급하면 서로 401 token-revoked, 11/30)
"""
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "toss"))
import toss_token  # noqa: E402

BASE = "https://openapi.tossinvest.com"
ENV_FILE = os.environ.get("TOSS_ENV_FILE", "/home/ubuntu/bot.env")
TIMEOUT = 4


def _keys():
    cid, sec = os.environ.get("TOSS_CLIENT_ID"), os.environ.get("TOSS_CLIENT_SECRET")
    if (not cid or not sec) and os.path.exists(ENV_FILE):
        try:
            for line in open(ENV_FILE, encoding="utf-8"):
                k, _, v = line.strip().partition("=")
                v = v.strip().strip('"').strip("'")
                if k.strip() == "TOSS_CLIENT_ID" and not cid:
                    cid = v
                elif k.strip() == "TOSS_CLIENT_SECRET" and not sec:
                    sec = v
        except OSError:
            pass
    return cid, sec


def _json(resp):
    data = resp.read()
    if (resp.headers.get("Content-Encoding") or "").lower() == "gzip" or data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)              # 토스는 오류 응답을 gzip 으로 보냄
        except OSError:
            pass
    return json.loads(data) if data else {}


class TossQuote:
    def __init__(self, token_cache=None):
        self._cid, self._sec = _keys()
        self.token_cache = token_cache                # None = toss_token 기본 파일 (~/.toss_token.json)
        self.pause_until = 0.0                        # 요청 제한(429) 등으로 잠시 쉬는 중이면 그 시각까지 야후 사용

    @property
    def enabled(self):
        return bool(self._cid and self._sec)

    def available(self):
        return self.enabled and time.time() >= self.pause_until

    def _issue(self):
        data = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": self._cid,
                                       "client_secret": self._sec}).encode()
        req = urllib.request.Request(f"{BASE}/oauth2/token", data=data, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return _json(r)["access_token"]

    def _get_token(self, bad=None):
        """매번 공유 파일의 토큰 (다른 프로그램이 새로 받았으면 바로 그걸 씀). bad = 401 난 토큰"""
        return toss_token.get(self._issue, bad=bad, path=self.token_cache)

    def price(self, symbol):
        """토스 현재가 (float). 실패하면 예외 (키·토큰 내용은 메시지에 넣지 않음)"""
        tok = None
        for attempt in (0, 1):
            tok = self._get_token(bad=tok if attempt else None)
            req = urllib.request.Request(f"{BASE}/api/v1/prices?symbols={urllib.parse.quote(symbol)}")
            req.add_header("Authorization", f"Bearer {tok}")
            try:
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    return float(_json(r)["result"][0]["lastPrice"])
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:    # 토큰 무효 -> 공유 파일의 더 새 토큰 또는 새로 발급해 한 번 더
                    continue
                if e.code == 429:
                    self.pause_until = time.time() + 30
                code = ""
                try:
                    code = (_json(e).get("error") or {}).get("code") or ""
                except Exception:
                    pass
                raise RuntimeError(f"토스 현재가 HTTP {e.code} {code}".strip()) from None
        raise RuntimeError("토스 현재가: 토큰 재발급 후에도 401")

    def prices(self, symbols):
        """여러 종목 한 번에 {종목: (현재가, 시세 시각 epoch초 또는 None)} (같은 현재가 조회에 symbols=A,B,C - 12/12 서버에서
        3종목 0.8초, 토스에 없는 종목은 결과에서 빠짐 확인). ⚡ 실시간돌파매매가 2초마다 씀. price() 는 그대로 (실전 bf_live)"""
        symbols = [s for s in dict.fromkeys(symbols) if s]
        if not symbols:
            return {}
        tok = None
        for attempt in (0, 1):
            tok = self._get_token(bad=tok if attempt else None)
            req = urllib.request.Request(f"{BASE}/api/v1/prices?symbols={urllib.parse.quote(','.join(symbols), safe=',')}")
            req.add_header("Authorization", f"Bearer {tok}")
            try:
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    out = {}
                    for x in _json(r).get("result") or []:
                        try:
                            out[x["symbol"]] = (float(x["lastPrice"]), _epoch(x.get("timestamp")))
                        except (KeyError, TypeError, ValueError):
                            continue
                    return out
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    continue
                if e.code == 429:
                    self.pause_until = time.time() + 30
                raise RuntimeError(f"토스 현재가(여러 종목) HTTP {e.code}") from None
        raise RuntimeError("토스 현재가(여러 종목): 토큰 재발급 후에도 401")


def _epoch(s):
    """토스 시세 시각 '2026-12-12T09:59:50.000+09:00' -> epoch 초 (없거나 이상하면 None)"""
    if not s:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
