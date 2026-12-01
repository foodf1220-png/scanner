# -*- coding: utf-8 -*-
"""
toss_token.py - 토스 토큰을 프로그램끼리 공유 (bot.py · monitor.py · bf_live 의 toss_quote.py)

토스는 새 토큰을 발급하면 이전 토큰을 무효로 만듦 (401 token-revoked, 2026-11-30 확인).
세 프로그램이 각자 발급하면 서로의 토큰을 끊어서 주문·조회가 실패함 -> 토큰 하나를 파일에 두고 같이 씀.
  get(issue)           파일의 토큰이 MAX_AGE(기본 10분) 안이면 그대로, 아니면 issue() 로 새로 발급해 파일에 저장
  get(issue, bad=tok)  tok 으로 401 이 났을 때: 파일에 다른(더 새) 토큰이 있으면 그걸 쓰고, 같으면 새로 발급
파일: TOSS_TOKEN_CACHE (기본 ~/.toss_token.json, 권한 600). 파일 잠금(flock)으로 동시에 두 곳이 발급하지 않게 함
토큰 내용은 로그·화면에 출력하지 않음
"""
import json
import os
import time

try:
    import fcntl
except ImportError:                                   # 윈도(PC 시험)는 잠금 없이
    fcntl = None

CACHE = os.environ.get("TOSS_TOKEN_CACHE") or os.path.expanduser("~/.toss_token.json")
MAX_AGE = float(os.environ.get("TOSS_TOKEN_MAX_AGE", "600"))


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if d.get("token") else None
    except (OSError, ValueError):
        return None


def _write(path, token, t):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"token": token, "t": t}, f)
    os.replace(tmp, path)


def get(issue, bad=None, path=None, max_age=None, now=None):
    """공유 토큰. issue() = 토스에 새 토큰 발급 (POST /oauth2/token) 하는 함수"""
    path = path or CACHE
    max_age = MAX_AGE if max_age is None else max_age
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_EX)
        c = _read(path)
        t = time.time() if now is None else now
        if c and c["token"] != bad and t - float(c.get("t", 0)) < max_age:
            return c["token"]
        token = issue()
        _write(path, token, t)
        return token
    finally:
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
