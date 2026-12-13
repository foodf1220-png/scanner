# -*- coding: utf-8 -*-
"""
bf_live.py - Bull Flag V2 실시간 신호 (서버 bf-live.service, 평일 뉴욕 09:20 시작 ~ 장 마감 10분 전 종료)

[조건] V2 + 진입가 entry_price_ranges + 익절 tp_pct / 손절 sl_pct (bf_config.json, 실제 주문 % 는 서버 bot.env)
  검색기 (2분마다 전 종목): 장중 고가 >= 전일 종가 +10%, $0.5~20, 유통주식수 2,000만 주 미만, RVOL 3배(14거래일 같은 시각)
  1분 완성봉 상태 기계 (bf_core.detect): 깃대 5봉 +5% -> 눌림 1~4봉(되돌림 50%·VWAP 위·눌림 거래량 <= 깃대 60%) -> READY
  돌파 (매수 대기 종목 있으면 2초마다 토스 실시간 현재가, 토스 안 되면 5초마다 야후 1분봉 종가):
                entry_mode touch (2026-12-10~ 사용자 지정): 매수 기준가(직전 조정 음봉 고가)를 넘는 순간 매수 (+0.5% 이내)
                  close (12/03~12/09): 1분봉 안에서 기준가를 넘고 그 봉이 기준가 위에서 마감하면 다음 봉 첫 가격으로 매수 (+1.5% 이내)
                현재가 > 9EMA > VWAP, 진입가 entry_price_ranges (예 $1~3, $10~20), 신규 매수 시간 안, 깃대마다 1번
  -> state/fl_signal_queue.jsonl 에 strategy=BF 로 기록 -> 토스 자동매수 봇(bot.py)이 자동 승인
  -> monitor.py 가 즉시 시장가 매수, 손절·익절 조건주문, 60분 지나면·전량 청산 시각에 청산
  ※ 2026-12-12~ 사용자 '전에 Bull Flag 눌림 매수 +-5% 70/30 으로': 다시 실전 (live_orders true, 종가 확인 close, 70/30).
  ※ 2026-12-11 사용자: '실전은 A형으로만, Bull Flag 는 모의로'. bf_config live_orders false 면 BF 신호를 실전 신호 파일에
    안 쓰고 state/bf_signals.jsonl 에만 (주문 없음) -> (12/11 만) 🧪 🚩 깃발 +5 = Bull Flag 모의 (research: 기본 +5/-5, 12/12~ 꺼짐 - 실전과 중복) 와
    거래량 기록만. 장 마감 요약도 🧪 모의 텔레그램으로. 실전은 😊 반등 +4 (A 바닥 반등, vw_live.py, strategy=VW)
[모의] paper_price_ranges (예 $10~20) 돌파는 strategy=BF_PAPER 로만 기록 (bot.py 가 받지 않음 = 주문 없음).
       장 끝나면 그날 모의 신호를 백테스트와 같은 방식(bf_core.sim_signal)으로 채점 -> state/bf_paper_results.jsonl,
       요약은 strategy=BF_PAPER_RESULT 로 신호 파일에 남겨 bot.py 가 텔레그램으로 보냄
[거래량 기록] vol_shadow.enabled (2026-12-10~, 기록만 · 매매 판단은 그대로): 실전 신호마다 돌파봉 거래량 / 직전 20봉 평균을
       돌파봉 마감 약 5초 뒤 1분 갱신 때 재서 로그 + state/bf_vol_shadow.jsonl. 장 끝나면 다시 재고 채점해 실전 텔레그램 요약
[연구] research.enabled 면 bf_research.Research 가 가상 매매 (주문 없음): 실전 신호(BF) + 실전 범위 밖이지만
       research.price_ranges 안의 돌파(strategy=BF_RESEARCH, bot.py 가 받지 않음)
       -> 🧪 모의매매 텔레그램(알림설정.json)으로 가상 매수·청산·장 마감 요약
       2026-12-10~: 🔥 실전매매 공격형 = 실전 신호만 (price_ranges []) 익절 +15 / 손절 -4, 알림은 익절·손절·승률만
       2026-12-11~: 🚩 Bull Flag (모의) = 기본 +5/-5 (12/10 까지 실전 설정) + 공격형 +15/-4, 짧은 알림
       2026-12-11 오후~: 공격형 뺌 (사용자 '모의 매매에서 빼줘') -> 기본 +5/-5 하나만
[감시 알림] 2026-12-12 밤 사용자 '장시작하고 C자리든 Bull Flag든 감시 종목 생기면 바로바로 알람': 실전일 때 (live_orders)
       신호 파일에 strategy=NOTICE (src BF) -> bot.py 가 🔴 실전 텔레그램으로. 👀 감시 추가 = 검색에서 새로 들어온 종목 중
       지금 가격이 실전 진입가 범위 (예 $1~3, $10~20) 인 것만, 검색 한 번에 한 메시지. ⏳ 매수 대기 = 깃발이 완성돼 기준가가
       정해진 순간 (기준가가 실전 범위, 깃대마다 1번, 신규 매수 시간 안)
[실행] python bf_live.py          실시간 (서비스)
       python bf_live.py --check  최근 장으로 한 번 검색만 (신호 안 씀)
"""
import json
import logging
import os
import sys
import time
import traceback

import numpy as np
import pandas as pd

import bf_core as BC
import fl_core as FC
from bf_research import Research, send_paper
from fl_core import KST_S, MIN, clk, day_windows, iso, money, now_et, regular_1m, round_near
from toss_quote import TossQuote

QUEUE = os.path.join(FC.STATE_DIR, "fl_signal_queue.jsonl")
BF_SIGNALS = os.path.join(FC.STATE_DIR, "bf_signals.jsonl")      # 12/11~ live_orders false: Bull Flag 신호는 여기만 (실전 신호 파일엔 안 씀)
PAPER_FILE = os.path.join(FC.STATE_DIR, "bf_paper_results.jsonl")
VOL_FILE = os.path.join(FC.STATE_DIR, "bf_vol_shadow.jsonl")
FLOAT_FILE = os.path.join(FC.HERE, "cache", "bf_float.json")
SCAN_SEC, HOT_SEC, TOSS_HOT_SEC = 120, 5, 2       # 돌파 확인: 야후 5초 / 토스 실시간 2초


def paper_outcome(bars, s, cfg, W):
    """모의 신호 하나를 백테스트와 같은 규칙으로 채점 (신호 봉 종가 -> 다음 봉부터 고가·저가, 60분·전량 청산 시각, 비용 반영)"""
    if bars is None or bars.empty:
        return None
    t = pd.Timestamp(s["t"]).tz_convert(bars.index.tz)
    j = int(bars.index.searchsorted(t))
    if j >= len(bars) or bars.index[j] != t:
        return None
    rec = dict(tk=s["tk"], day=str(W["open"].date()), t=s["t"], j=j, entry_raw=float(s["px"]), trigger=float(s["trigger"]))
    r = BC.sim_signal(bars, rec, cfg, W, cfg["tp_pct"], cfg["sl_pct"], max_hold=cfg["max_hold_min"])
    return dict(day=rec["day"], tk=s["tk"], t=s["t"], px=float(s["px"]), why=r["why"], net_pct=round(r["net_pct"], 2),
                mfe_pct=round(r["mfe_pct"], 2), hold_min=round(r["hold_min"]), exit_t=r["exit_t"])


def _pb():
    import pullback
    return pullback


class BFLive:
    def __init__(self, cfg, check=False):
        self.c, self.check = cfg, check
        self.ranges = [(float(a), float(b)) for a, b in (cfg.get("entry_price_ranges")
                                                          or [[cfg["entry_min_price"], cfg["entry_max_price"]]])]   # 실전 진입가
        self.paper = [(float(a), float(b)) for a, b in (cfg.get("paper_price_ranges") or [])]   # 모의만 (주문 없음)
        self.toss = TossQuote()
        self.toss_err_t = 0.0
        self.cands, self.ready, self.fired, self.uni = {}, {}, set(), {}
        self.watch = {}                                                # 종가 확인 모드: 종목 -> 이번 분 돌파 여부·마지막 가격
        self.floats = json.load(open(FLOAT_FILE, encoding="utf-8")) if os.path.exists(FLOAT_FILE) else {}
        self.logf = None
        self.last_min = None
        self.next_scan = None
        self.research = Research(cfg, self.log, dry=check) if (cfg.get("research") or {}).get("enabled") else None
        self.rsch = self.research.ranges if self.research else []     # 연구판 모의만 보는 진입가 범위 (실전 밖 포함)
        self.loop_n = 0
        self._qqq = None                                               # (받은 시각, QQQ 정규장 1분봉) - 연구판 시장 필터
        self.vol_pend = []                                             # 거래량 기록: 돌파봉 거래량을 아직 안 잰 실전 신호
        self.paper_send = send_paper                                   # 🧪 모의 텔레그램 (실전 아닐 때 장 마감 요약)
        self.queue = QUEUE
        self.watch_noticed, self.ready_noticed = set(), set()          # 🔴 감시 알림 보낸 종목 / 깃대 (12/12 밤~)

    @staticmethod
    def rng_text(rs):
        return ", ".join(f"${a:g}~{b:g}" for a, b in rs)

    def in_live(self, p):
        return any(a <= p < b for a, b in self.ranges)

    def quote(self, tks, W):
        """현재가 {종목: (가격, 출처)} - 토스 실시간 (서버), 안 되는 종목만 야후 1분봉 마지막 종가"""
        out = {}
        if self.toss.available():
            for tk in tks:
                try:
                    out[tk] = (self.toss.price(tk), "토스")
                except Exception as e:
                    if time.time() - self.toss_err_t > 60:             # 오류 로그는 1분에 한 번만
                        self.toss_err_t = time.time()
                        self.log(f"{tk} 토스 현재가 실패 → 야후로 확인: {type(e).__name__}: {e}")
                    if not self.toss.available():
                        break
        rest = [tk for tk in tks if tk not in out]
        if rest:
            data = _pb().download(rest, period="1d", interval="1m", prepost=False)
            for tk in rest:
                bars = regular_1m(data.get(tk), W)
                if not bars.empty:
                    out[tk] = (float(bars["Close"].iat[-1]), "야후")
        return out

    def log(self, msg):
        n = now_et()
        line = f"[{n:%H:%M:%S}ET {n.tz_convert(KST_S):%H:%M}KST] {msg}"
        print(line, flush=True)
        if self.logf:
            self.logf.write(line + "\n")
            self.logf.flush()

    def float_of(self, tk):
        f = self.floats.get(tk) or {}
        return f.get("float") or f.get("shares")

    def fetch_floats(self, tks, limit=40):
        import yfinance as yf
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
        n = 0
        for tk in tks:
            if tk in self.floats or n >= limit:
                continue
            n += 1
            try:
                i = yf.Ticker(tk).info
                self.floats[tk] = dict(float=i.get("floatShares"), shares=i.get("sharesOutstanding"))
            except Exception:
                pass
            time.sleep(0.3)
        if n:
            os.makedirs(os.path.dirname(FLOAT_FILE), exist_ok=True)
            json.dump(self.floats, open(FLOAT_FILE, "w"))

    def scan(self, now, W):
        cfg, pb = self.c, _pb()
        try:
            quotes, _ = pb.screen_all()
        except Exception as e:
            self.log(f"전 종목 검색 실패 ({type(e).__name__}) - 기존 후보로 계속")
            return
        d = W["open"].date()
        found, px_now = [], {}
        for x in quotes:
            s = x.get("symbol")
            if s not in self.uni or pb.epoch_date(x.get("regularMarketTime")) != d:
                continue
            hi, lo, pc = x.get("regularMarketDayHigh"), x.get("regularMarketDayLow"), x.get("regularMarketPreviousClose")
            if hi and lo and pc and hi >= pc * (1 + cfg["min_change_pct"] / 100) and hi >= cfg["min_price"] and lo <= cfg["max_price"]:
                found.append((s, pc))
                px_now[s] = x.get("regularMarketPrice")
        new = [(s, pc) for s, pc in found if s not in self.cands]
        if not new:
            return
        self.fetch_floats([s for s, _ in new])
        keep = [(s, pc) for s, pc in new if (self.float_of(s) or 9e18) < cfg["max_float"]]
        try:
            self.watch_notice([(s, pc, px_now.get(s)) for s, pc in keep], now)
        except Exception as e:
            self.log(f"감시 알림 오류 (매매와 무관): {type(e).__name__}: {e}")
        for s, _ in new:
            if (self.float_of(s) or 9e18) >= cfg["max_float"]:
                self.cands[s] = None                       # 유통주식 초과·정보 없음: 다시 보지 않음 (정보 생기면 다음 날)
        if not keep:
            return
        tks = [s for s, _ in keep]
        h5 = pb.download(tks, period="1mo", interval="5m", prepost=False)
        daily = pb.download(tks, period="2mo", interval="1d")
        for s, pc in keep:
            dctx = FC.daily_context(daily.get(s), d, cfg)
            self.cands[s] = dict(pc=pc, h5=h5.get(s), prof=FC.rvol_profile(h5.get(s), d, cfg),
                                 adv=(dctx or {}).get("adv"), name=self.uni.get(s, ""))
        self.log(f"감시 추가 {len(keep)}종목 (유통 {cfg['max_float'] / 1e6:g}백만 미만): {', '.join(tks[:12])}"
                 + (" …" if len(tks) > 12 else "") + f" | 감시 {sum(1 for v in self.cands.values() if v)}종목")

    def minute(self, now, W, period="1d"):
        """1분봉 마감마다: 후보 전체 상태 기계 -> READY 목록 (매수 기준가)"""
        cfg = self.c
        live = [s for s, v in self.cands.items() if v]
        if not live:
            self.ready = {}
            return
        data = _pb().download(live, period=period, interval="1m", prepost=False)
        cut = now - pd.Timedelta(seconds=5)
        ready = {}
        for tk in live:
            v = self.cands[tk]
            try:                                                   # 한 종목 오류가 전체를 멈추지 않게
                bars = regular_1m(data.get(tk), W)
                if bars.empty:                                     # 1분봉을 못 받은 종목 (빈 표는 시각 계산 불가)
                    continue
                done = bars[bars.index + MIN <= cut]
                if len(done) < 3:
                    continue
                F = FC.build_frame(done, W, v["pc"], v["prof"], v["adv"], cfg)
                m5 = BC.m5_context(F, v["h5"], W["open"].date())
                _, _, (state, P) = BC.detect(F, cfg, W, tk, self.float_of(tk), m5, return_state=True)
            except Exception as e:
                self.log(f"{tk} 처리 오류 (건너뜀): {type(e).__name__}: {e}")
                continue
            if state != "READY":
                continue
            key = f"{tk}|{iso(F.index[P['si']])}"
            if key in self.fired:
                continue
            if not P["pb_vol"] <= cfg["pb_vol_ratio"] * P["pole_vol"]:     # V2 눌림 거래량
                continue
            trig = P["trigger"]
            if not any(a * 0.99 <= trig < b for a, b in self.ranges + self.paper + self.rsch):
                continue
            ready[tk] = dict(P, key=key, ema=float(F["ema"].iat[-1]), vwap=float(F["vwap"].iat[-1]),
                             dollar=float((done["Close"] * done["Volume"]).sum()),
                             chg=float(F["chg"].iat[-1]), rvol=float(F["rvol"].iat[-1]) if F["rvol"].iat[-1] == F["rvol"].iat[-1] else None,
                             t_start=iso(F.index[P["si"]]), last=float(done["Close"].iat[-1]))
        if set(ready) != set(self.ready):
            self.log(f"매수 대기(READY) {len(ready)}: " + ", ".join(f"{tk} 기준가 ${r['trigger']:.4g}" for tk, r in ready.items()))
        self.ready = ready
        try:
            self.ready_notice(ready, now, W)
        except Exception as e:
            self.log(f"매수 대기 알림 오류 (매매와 무관): {type(e).__name__}: {e}")
        if self.vol_pend:
            try:
                self.vol_check(data, now, W)
            except Exception as e:
                self.log(f"[거래량 기록] 오류 (매매와 무관): {type(e).__name__}: {e}")

    # ───────── 🔴 감시 알림 (12/12 밤~) ─────────
    def notice(self, kind, tk, text, now):
        """실전 텔레그램 알림 한 줄 -> 신호 파일 strategy=NOTICE (bot.py 가 보냄). 모의·점검 모드면 로그만"""
        self.log(f"🔴 [알림] {text.splitlines()[0]}")
        if self.check or not self.is_live():
            return
        os.makedirs(os.path.dirname(self.queue), exist_ok=True)
        with open(self.queue, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(strategy="NOTICE", src="BF", kind=kind, tk=tk, t_detect=iso(now), text=text),
                               ensure_ascii=False) + "\n")

    def watch_notice(self, rows, now):
        """👀 감시 추가: 이번 검색에 새로 들어온 종목 [(종목, 전일 종가, 현재가)] 중 지금 가격이 실전 진입가 범위인 것만 한 메시지"""
        rows = [(s, pc, px) for s, pc, px in rows if px and self.in_live(px) and s not in self.watch_noticed]
        if not rows:
            return
        self.watch_noticed.update(s for s, _, _ in rows)
        lines = [f"• <b>{s}</b> {money(px)} · 오늘 {(px / pc - 1) * 100:+.0f}%" for s, pc, px in rows]
        self.notice("watch", ",".join(s for s, _, _ in rows),
                    f"👀 🚩 깃발 감시 +{len(rows)} (오늘 {len(self.watch_noticed)}종목)\n" + "\n".join(lines)
                    + "\n깃대 +5% → 1~5봉 눌림 → 기준가 돌파하면 매수", now)

    def ready_notice(self, ready, now, W):
        """⏳ 매수 대기: 깃발이 완성돼 기준가가 정해진 순간 (기준가가 실전 범위, 깃대마다 1번, 신규 매수 시간 안)"""
        if not (W["buy_start"] <= now <= W["buy_end"]):
            return
        close = self.c.get("entry_mode", "touch") == "close"
        for tk, r in ready.items():
            T = float(r["trigger"])
            if r["key"] in self.ready_noticed or not any(a * 0.99 <= T < b for a, b in self.ranges):
                continue
            self.ready_noticed.add(r["key"])
            how = (f"1분봉이 기준가 위에서 끝나면 매수 (+{float(self.c.get('close_chase_pct', 1.5)):g}% 넘게 뛰면 안 삼)" if close
                   else f"기준가 넘는 순간 매수 (+{float(self.c['max_chase_pct']):g}% 넘게 뛰면 안 삼)")
            self.notice("ready", tk, f"⏳ 🚩 깃발 매수 대기 · <b>{tk}</b> 기준가 {money(T)}\n"
                                     f"지금 {money(r['last'])} · 깃대 +{(r['high'] / r['start'] - 1) * 100:.1f}% · 눌림 {len(r['pb'])}봉"
                                     f" · 오늘 {r['chg']:+.0f}%\n{how}", now)

    def vol_cfg(self):
        vs = dict(enabled=False, min_ratio=0.4, lookback=20, min_prev=5)
        vs.update(self.c.get("vol_shadow") or {})
        return vs

    def vol_write(self, rec):
        os.makedirs(os.path.dirname(VOL_FILE), exist_ok=True)
        with open(VOL_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def vol_check(self, data, now, W):
        """1분 갱신 때 받은 1분봉으로 실전 신호의 돌파봉 거래량 배수를 잼 (기록만). 돌파봉이 끝나기 전이면 다음 갱신에,
        야후 1분봉에 돌파봉이 3번 연속 없으면 '없음'으로 기록"""
        vs, keep = self.vol_cfg(), []
        for p in self.vol_pend:
            tb = pd.Timestamp(p["t_brk"]).tz_convert(FC.ET_S)
            if tb + MIN > now - pd.Timedelta(seconds=3):
                keep.append(p)
                continue
            bars = regular_1m(data.get(p["tk"]), W)
            j = int(bars.index.searchsorted(tb)) if not bars.empty else 0
            if bars.empty or j >= len(bars) or bars.index[j] != tb:
                p["tries"] = p.get("tries", 0) + 1
                if p["tries"] < 3:
                    keep.append(p)
                else:
                    self.vol_write(dict(p, kind="live", ratio=None, t_meas=iso(now), note="야후 1분봉에 돌파봉 없음"))
                    self.log(f"📊 [거래량 기록] {p['tk']} 돌파봉 거래량 못 잼 (야후 1분봉에 {tb:%H:%M} 봉 없음)")
                continue
            vol = bars["Volume"].to_numpy(float)
            r = BC.vol_ratio(vol, j, int(vs["lookback"]), int(vs["min_prev"]))
            mr = float(vs["min_ratio"])
            self.vol_write(dict(p, kind="live", ratio=None if r is None else round(r, 3), vol=float(vol[j]),
                                n_prev=int(min(j, vs["lookback"])), t_meas=iso(now), block=bool(r is not None and r < mr)))
            if r is None:
                self.log(f"📊 [거래량 기록] {p['tk']} 돌파봉 거래량 계산 불가 (장 초반, 직전 봉 {j}개) - 필터였어도 통과 (기록만)")
            else:
                self.log(f"📊 [거래량 기록] {p['tk']} 돌파봉 거래량 {r:.2f}배 (직전 {min(j, int(vs['lookback']))}봉 평균 대비) → "
                         + (f"기준 {mr:g}배 미만: 필터였다면 안 샀을 신호" if r < mr else f"기준 {mr:g}배 이상: 필터였어도 삼")
                         + " (기록만 · 매매는 그대로)")
        self.vol_pend = keep

    def hot(self, now, W):
        """2초(토스)·5초(야후)마다 READY 종목 현재가 확인 (깃대마다 1번). entry_mode:
        touch = 기준가를 넘는 순간 매수 (기준가 +max_chase_pct% 이내)
        close = 종가 확인 (2026-12-03 사용자 지정): 1분봉 안에서 기준가를 넘고 그 봉이 기준가 위에서 끝나면
                다음 봉 첫 확인 가격으로 매수 (기준가 +close_chase_pct% 넘게 뛰었으면 포기). 봉이 기준가 아래로 끝나면 가짜 돌파
                봉 마감 가격 = 그 분의 마지막 확인 가격"""
        if not (W["buy_start"] <= now <= W["buy_end"]):
            return
        close = self.c.get("entry_mode", "touch") == "close"
        for tk in [tk for tk, w in self.watch.items() if tk not in self.ready and not w["broke"]]:
            self.watch.pop(tk)                                         # 매수 대기에서 빠졌고 돌파 중도 아님
        pend = [tk for tk in self.watch if tk not in self.ready] if close else []   # 돌파 봉 마감을 기다리는 종목
        if not self.ready and not pend:
            return
        self.loop_n += 1
        Rof = lambda tk: self.ready.get(tk) or self.watch[tk]["R"]
        near_live = lambda R: any(a * 0.99 <= R["trigger"] < b for a, b in self.ranges + self.paper)
        tks = list(self.ready) + pend
        main = [tk for tk in tks if near_live(Rof(tk))]
        extra = [tk for tk in tks if tk not in main]                   # 연구판 모의만: 토스 호출을 아끼려고 한 번 걸러 확인
        px = self.quote(main + (extra if self.loop_n % 2 == 0 else []), W)
        m = now.floor("min")
        for tk in tks:
            if tk not in px:
                continue
            p, src = px[tk]
            R = Rof(tk)
            if close:
                self.hot_close(tk, R, p, src, now, m, W)
            elif p > R["trigger"]:
                self.fired.add(R["key"])
                self.ready.pop(tk, None)
                self.decide(tk, R, p, src, now, W, self.c["max_chase_pct"])

    def hot_close(self, tk, R, p, src, now, m, W):
        """종가 확인 매수: 분마다 '기준가를 넘었나 / 마지막 가격' 을 모았다가 분이 바뀌면 판정"""
        T = R["trigger"]
        w = self.watch.get(tk)
        if w is None or w["key"] != R["key"]:
            self.watch[tk] = dict(R=R, key=R["key"], min=m, last=p, broke=p > T)
            return
        if m <= w["min"]:
            w["last"] = p
            w["broke"] = w["broke"] or p > T
            return
        if not w["broke"]:                                             # 지난 봉은 돌파 없음 -> 새 봉 추적
            w.update(R=R, min=m, last=p, broke=p > T)
            return
        self.watch.pop(tk)
        self.fired.add(w["key"])
        self.ready.pop(tk, None)
        T = w["R"]["trigger"]
        if w["last"] <= T:
            self.log(f"{tk} 가짜 돌파: 기준가 ${T:.4g} 를 넘었다가 봉 마감 ${w['last']:.4g} (기준가 아래) - 안 삼")
            return
        self.decide(tk, w["R"], p, src, now, W, float(self.c.get("close_chase_pct", 1.5)),
                    extra=dict(entry_mode="close", close_px=round(w["last"], 6), t_brk=iso(w["min"])), note=f"종가 확인 ${w['last']:.4g}")

    def decide(self, tk, R, p, src, now, W, chase_pct, extra=None, note=""):
        """돌파 확정 뒤 공통 확인: 추격 한도, 진입가 범위, 현재가 > 9EMA > VWAP -> 신호"""
        T = R["trigger"]
        paper = not self.in_live(p) and any(a <= p < b for a, b in self.paper)
        rs = not self.in_live(p) and not paper and any(a <= p < b for a, b in self.rsch)
        why = None
        if p > T * (1 + chase_pct / 100):
            why = f"기준가 +{chase_pct:g}% 초과 ({src} ${p:.4g} / 기준가 ${T:.4g}{', ' + note if note else ''}) - 추격 안 함"
        elif not self.in_live(p) and not paper and not rs:
            why = f"진입가 ${p:.4g} 가 {self.rng_text(self.ranges)} 밖"
        elif not (p > R["ema"] > R["vwap"]):
            why = f"현재가 > 9EMA > VWAP 아님 (현재가 {p:.4g}, EMA {R['ema']:.4g}, VWAP {R['vwap']:.4g})"
        if why:
            self.log(f"{tk} 돌파 탈락: {why}")
            return
        self.emit(tk, R, p, now, paper=paper, src=src, research=rs, W=W, extra=extra, note=note)

    def qqq_ret(self, now, W):
        """나스닥(QQQ) 장 초반 흐름 %: 뉴욕 10:00 전이면 시가 대비 지금, 이후면 첫 30분 (시가 -> 09:59 봉 종가).
        야후 1분봉을 1분에 한 번만 받음. 못 받으면 None"""
        if self._qqq is None or time.time() - self._qqq[0] > 60:
            try:
                bars = regular_1m(_pb().download(["QQQ"], period="1d", interval="1m", prepost=False).get("QQQ"), W)
            except Exception as e:
                self.log(f"[연구] QQQ 1분봉 실패: {type(e).__name__}")
                bars = None
            self._qqq = (time.time(), bars)
        bars = self._qqq[1]
        if bars is None or bars.empty or bars.index[0] != W["open"]:
            return None
        o = float(bars["Open"].iat[0])
        cut = W["open"] + pd.Timedelta(minutes=30)
        first = bars[bars.index < cut]
        c = float(first["Close"].iat[-1]) if now >= cut and len(first) else float(bars["Close"].iat[-1])
        return round((c / o - 1) * 100, 3)

    def emit(self, tk, R, p, now, paper=False, src="", research=False, W=None, extra=None, note=""):
        strat = "BF_PAPER" if paper else "BF_RESEARCH" if research else "BF"     # BF 만 실전 주문 (bot.py ACCEPT_STRATEGY)
        rec = dict(strategy=strat, tk=tk, px_src=src, name=(self.cands.get(tk) or {}).get("name", ""), mode="BF",
                   t=iso(now.floor("min")), t_sig=iso(now), t_detect=iso(now), px=round(p, 6), L=float(R["pb_low"]),
                   SL=round_near(p * (1 - self.c["sl_pct"] / 100)), TP=round_near(p * (1 + self.c["tp_pct"] / 100)),
                   sl_pct=self.c["sl_pct"], tp_pct=self.c["tp_pct"], chg=round(R["chg"], 2),
                   rvol=round(R["rvol"], 2) if R.get("rvol") else None, score=None, spread_pct=None, block=None,
                   trigger=float(R["trigger"]), pole_start=float(R["start"]), pole_high=float(R["high"]),
                   pole_pct=round((R["high"] / R["start"] - 1) * 100, 2), retr=round(float(R["retr"]), 1),
                   pb_bars=len(R["pb"]), entry_mode=self.c.get("entry_mode", "touch"))
        rec.update(extra or {})
        tag = '📝 [모의 · 주문 없음] ' if paper else '🧪 [연구 모의 · 주문 없음] ' if research else '🚩 '
        self.log(f"{tag}{tk} Bull Flag 돌파 신호 {src} ${p:.4g} (기준가 ${R['trigger']:.4g}{', ' + note if note else ''}, "
                 f"깃대 +{rec['pole_pct']:.1f}%, 되돌림 {rec['retr']:.0f}%, 눌림 {rec['pb_bars']}봉)")
        if self.check:
            return
        path = self.sig_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if strat == "BF" and self.vol_cfg()["enabled"]:               # 거래량 기록 (실전 신호만, 기록만)
            self.vol_pend.append(dict(day=rec["t"][:10], tk=tk, t=rec["t"], t_brk=rec.get("t_brk") or rec["t"], px=rec["px"]))
        if self.research and not paper:                            # 연구판 가상 매매 (실전 신호 기록 뒤, 실패해도 실전과 무관)
            try:
                W = W or day_windows(now.date(), self.c)
                feat = dict(rec, mins=round((now - W["open"]).total_seconds() / 60, 1),
                            dollar_m=round(float(R.get("dollar") or 0) / 1e6, 3) if R.get("dollar") is not None else None,
                            vwap_ext=round((p / float(R["vwap"]) - 1) * 100, 2) if R.get("vwap") else None,
                            qqq=self.qqq_ret(now, W))
                self.research.on_signal(feat, now)
            except Exception as e:
                self.log(f"[연구] 신호 처리 오류: {type(e).__name__}: {e}")

    def run(self):
        from scanner import load_universe
        cfg = self.c
        now = now_et()
        d = now.date()
        os.makedirs(FC.LOGS, exist_ok=True)
        self.logf = open(os.path.join(FC.LOGS, f"bf_live_{d:%Y%m%d}.log"), "a", encoding="utf-8")
        W = day_windows(d, cfg)
        if W is None:
            self.log(f"{d} 미국 휴장일 - 종료")
            return
        if self.research:
            self.research.start_day(d)
        if now >= W["flat"]:
            self.log("오늘 장이 끝났습니다 - 종료")
            if self.research and self.research.open:              # 청산 전에 재시작돼 남은 가상 포지션 정리·요약
                self.research.day_end(now, W, self.quote)
            return
        self.uni = load_universe()
        tq = "?"
        if self.toss.enabled:
            try:
                tq = f"OK (SPY ${self.toss.price('SPY'):.2f})"
            except Exception as e:
                tq = f"실패 → 야후 사용 ({type(e).__name__}: {e})"
        self.log(f"Bull Flag V2 실시간 신호 시작 | 진입 {self.rng_text(self.ranges)}"
                 + (f" (모의 {self.rng_text(self.paper)})" if self.paper else "")
                 + f" · 익절 +{cfg['tp_pct']:g}% / 손절 -{cfg['sl_pct']:g}% | 신규 {clk(W['buy_start'])}~{clk(W['buy_end'])}"
                 + (f" | 진입 종가 확인 (기준가 +{cfg.get('close_chase_pct', 1.5):g}% 이내)" if cfg.get("entry_mode") == "close"
                    else f" | 진입 돌파 순간 (기준가 +{cfg['max_chase_pct']:g}% 이내)")
                 + f" · 조정봉 {cfg.get('pb_min_bars', 1)}~{cfg['pb_max_bars']}개 | "
                 f"돌파 확인 " + (f"토스 실시간 {TOSS_HOT_SEC}초 - {tq}" if self.toss.enabled else f"야후 {HOT_SEC}초 (토스 키 없음)")
                 + f" | 유통주식 캐시 {len(self.floats)}종목"
                 + (" | 연구판 모의 " + self.research.describe() if self.research else ""))
        start = W["open"] + MIN + pd.Timedelta(seconds=5)
        while now_et() < start:
            time.sleep(min(30, max(1, (start - now_et()).total_seconds())))
        while True:
            now = now_et()
            if now >= W["flat"]:
                self.log(f"전량 청산 시각 {clk(W['flat'])} - 신호 종료 (청산은 monitor.py)")
                if self.research:
                    try:
                        self.research.day_end(now, W, self.quote)
                    except Exception as e:
                        self.log(f"[연구] 장 마감 정리 오류: {type(e).__name__}: {e}")
                        traceback.print_exc()
                vol_on = self.vol_cfg()["enabled"]
                if self.paper or vol_on:
                    time.sleep(75)                                 # 청산 시각 1분봉까지 받은 뒤 채점
                if self.paper:
                    try:
                        self.paper_review(W)
                    except Exception as e:
                        self.log(f"모의 채점 오류: {type(e).__name__}: {e}")
                        traceback.print_exc()
                if vol_on:
                    try:
                        self.vol_review(W)
                    except Exception as e:
                        self.log(f"[거래량 기록] 장 마감 정리 오류: {type(e).__name__}: {e}")
                        traceback.print_exc()
                break
            bar = (now - pd.Timedelta(seconds=5)).floor("min")
            steps = []                                             # 검색·1분 갱신·돌파 확인을 따로: 하나가 실패해도 나머지는 돎
            if now <= W["buy_end"] and (self.next_scan is None or now >= self.next_scan):
                self.next_scan = now + pd.Timedelta(seconds=SCAN_SEC)
                steps.append(("검색", lambda: self.scan(now, W)))
            if bar != self.last_min and now <= W["buy_end"]:
                self.last_min = bar
                steps.append(("1분 갱신", lambda: self.minute(now, W)))
            steps.append(("돌파 확인", lambda: self.hot(now, W)))
            if self.research and self.research.open:
                steps.append(("연구 모의", lambda: self.research.tick(now, W, self.quote)))
            for name, fn in steps:
                try:
                    fn()
                except Exception as e:
                    self.log(f"{name} 오류 (다음 주기에 다시): {type(e).__name__}: {e}")
                    traceback.print_exc()
            busy = self.ready or (self.research and self.research.open)
            gap = TOSS_HOT_SEC if (busy and self.toss.available()) else HOT_SEC
            time.sleep(max(1.0, gap - (now_et() - now).total_seconds()))

    # ───────── 실전 / 모의 구분 (12/11~ Bull Flag 는 모의) ─────────
    def is_live(self):
        return bool(self.c.get("live_orders", True))

    def sig_file(self):
        """Bull Flag 신호 기록: 실전이면 실전 신호 파일 (bot.py 가 주문), 아니면 state/bf_signals.jsonl (주문 없음)"""
        return QUEUE if self.is_live() else BF_SIGNALS

    def report(self, d, text):
        """장 마감 요약: 실전이면 신호 파일 BF_PAPER_RESULT (bot.py 가 🔴 실전 텔레그램), 아니면 🧪 모의 텔레그램"""
        self.log(text)
        if self.check:
            return
        if not self.is_live():
            return self.paper_send(text, self.log)
        now = now_et()
        with open(QUEUE, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(strategy="BF_PAPER_RESULT", tk="-", day=d, t=iso(now), t_detect=iso(now), text=text),
                               ensure_ascii=False) + "\n")

    def paper_review(self, W):
        """오늘 모의(BF_PAPER) 신호 채점 -> state/bf_paper_results.jsonl + 텔레그램 요약 (report)"""
        d = str(W["open"].date())
        sigs = []
        path = self.sig_file()
        if os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                try:
                    s = json.loads(line)
                except Exception:
                    continue
                if s.get("strategy") == "BF_PAPER" and str(s.get("t", ""))[:10] == d:
                    sigs.append(s)
        rows = []
        if sigs:
            data = _pb().download(sorted({s["tk"] for s in sigs}), period="1d", interval="1m", prepost=False)
            for s in sigs:
                r = paper_outcome(regular_1m(data.get(s["tk"]), W), s, self.c, W)
                if r:
                    rows.append(r)
                else:
                    self.log(f"모의 채점 불가 (1분봉 없음): {s['tk']} {s['t']}")
        hist = {}
        if os.path.exists(PAPER_FILE):
            for line in open(PAPER_FILE, encoding="utf-8"):
                try:
                    x = json.loads(line)
                    hist[(x["day"], x["tk"], x["t"])] = x
                except Exception:
                    continue
        new = [r for r in rows if (r["day"], r["tk"], r["t"]) not in hist]
        if new:
            os.makedirs(os.path.dirname(PAPER_FILE), exist_ok=True)
            with open(PAPER_FILE, "a", encoding="utf-8") as f:
                for r in new:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        for r in rows:
            hist[(r["day"], r["tk"], r["t"])] = r
        rng = ", ".join(f"${a:g}~{b:g}" for a, b in self.paper)
        k = lambda xs: (f"승률 {sum(x['net_pct'] > 0 for x in xs) / len(xs) * 100:.0f}% · "
                        f"평균 {sum(x['net_pct'] for x in xs) / len(xs):+.2f}%") if xs else "-"
        lines = [f"📝 {rng} 모의 결과 · {d[5:].replace('-', '/')}",
                 f"오늘 {len(rows)}건" + (f": {k(rows)}" if rows else " - 신호 없음")]
        for r in rows:
            lines.append(f"· {pd.Timestamp(r['t']).tz_convert(FC.ET_S):%H:%M} {r['tk']} ${r['px']:.2f} → {r['why']} "
                         f"{r['net_pct']:+.1f}% ({r['hold_min']}분)")
        allr = list(hist.values())
        lines.append(f"누적 {len(allr)}건 ({len({x['day'] for x in allr})}일): {k(allr)}")
        self.report(d, "\n".join(lines))

    def vol_review(self, W):
        """장 마감 뒤: 오늘 실전 신호(BF)마다 다 받은 1분봉으로 돌파봉 거래량을 다시 재고 백테스트 방식(토스 수수료 0.1%,
        익절 시장가)으로 채점 -> state/bf_vol_shadow.jsonl (kind final) + 실전 텔레그램 요약 (BF_PAPER_RESULT, bot.py 가 보냄).
        '필터였다면 안 샀을 신호' 판정은 장중에 잰 값(kind live, 실제로 거른다면 보이는 값), 없으면 장 끝 값"""
        vs = self.vol_cfg()
        mr = float(vs["min_ratio"])
        d = str(W["open"].date())
        def read(path):
            out = []
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        try:
                            out.append(json.loads(line))
                        except Exception:
                            continue
            return out
        sigs = [s for s in read(self.sig_file()) if s.get("strategy") == "BF" and str(s.get("t", ""))[:10] == d]
        hist = read(VOL_FILE)
        live = {(x["tk"], x["t"]): x for x in hist if x.get("kind") == "live"}
        if not sigs:
            self.log("[거래량 기록] 오늘 Bull Flag 신호 없음 - 요약 안 보냄")
            return
        data = _pb().download(sorted({s["tk"] for s in sigs}), period="1d", interval="1m", prepost=False)
        cfgx = dict(self.c, fee_pct=0.1)
        rows = []
        for s in sigs:
            bars = regular_1m(data.get(s["tk"]), W)
            t = pd.Timestamp(s["t"]).tz_convert(FC.ET_S)
            tb = pd.Timestamp(s["t_brk"]).tz_convert(FC.ET_S) if s.get("t_brk") else (
                t - MIN if s.get("entry_mode") == "close" else t)
            fin, res = None, None
            if not bars.empty:
                jb = int(bars.index.searchsorted(tb))
                if jb < len(bars) and bars.index[jb] == tb:
                    fin = BC.vol_ratio(bars["Volume"].to_numpy(float), jb, int(vs["lookback"]), int(vs["min_prev"]))
                j = int(bars.index.searchsorted(t))
                if j < len(bars) and bars.index[j] == t:
                    rec = dict(tk=s["tk"], day=d, t=s["t"], j=j, entry_raw=float(s["px"]), trigger=float(s["trigger"]))
                    res = BC.sim_signal(bars, rec, cfgx, W, self.c["tp_pct"], self.c["sl_pct"], max_hold=self.c["max_hold_min"],
                                        tp_market=True)
            lv = live.get((s["tk"], s["t"]))
            r_live = lv.get("ratio") if lv else None
            r = r_live if r_live is not None else fin
            row = dict(day=d, kind="final", tk=s["tk"], t=s["t"], t_brk=iso(tb), px=float(s["px"]), ratio_live=r_live,
                       ratio_final=None if fin is None else round(fin, 3), ratio=None if r is None else round(r, 3),
                       block=bool(r is not None and r < mr), why=res["why"] if res else None,
                       net_pct=round(res["net_pct"], 2) if res else None)
            rows.append(row)
            self.vol_write(row)
        fin_all = {(x["tk"], x["t"]): x for x in hist if x.get("kind") == "final"}
        fin_all.update({(x["tk"], x["t"]): x for x in rows})
        allr = [x for x in fin_all.values() if x.get("net_pct") is not None]
        avg = lambda xs: (f"{len(xs)}건 승률 {sum(x['net_pct'] > 0 for x in xs) / len(xs) * 100:.0f}% "
                          f"평균 {sum(x['net_pct'] for x in xs) / len(xs):+.1f}%") if xs else "0건"
        lines = [f"{'' if self.is_live() else '🧪 '}📊 Bull Flag 돌파 거래량 · {d[5:].replace('-', '/')} (기록만, 기준 {mr:g}배)"]
        for x in rows:                                              # 12/11 가독성: 신호마다 한 줄
            rr = "계산 불가" if x["ratio"] is None else f"{x['ratio']:.2f}배"
            out = f"{x['why']} {x['net_pct']:+.1f}%" if x["net_pct"] is not None else "채점 불가"
            lines.append(f"{pd.Timestamp(x['t']).tz_convert(FC.ET_S):%H:%M} {x['tk']} {rr} {'❌' if x['block'] else '✅'} → {out}")
        lines.append(f"누적 {len({x['day'] for x in allr})}일: ✅ {avg([x for x in allr if not x['block']])} / "
                     f"❌ {avg([x for x in allr if x['block']])}")
        self.report(d, "\n".join(lines))

    def check_once(self):
        """최근 장(장 전이면 어제 장)으로 검색·상태 기계 한 번 - 신호 파일에는 안 씀"""
        from scanner import load_universe
        pb = _pb()
        spy = pb.download(["SPY"], period="5d", interval="1m", prepost=False).get("SPY")
        d = spy.dropna(subset=["Close"]).index[-1].tz_convert("America/New_York").date()
        W = day_windows(d, self.c)
        self.uni = load_universe()
        now = min(now_et(), W["flat"])
        self.scan(now, W)
        live = [s for s, v in self.cands.items() if v]
        print(f"[점검] {d} 장 | 감시 후보 {len(live)}종목 (유통주식 초과·정보 없음 {sum(1 for v in self.cands.values() if not v)})")
        self.minute(now, W, period="5d")
        print(f"[점검] 마지막 시점 매수 대기(READY): {len(self.ready)}종목 {list(self.ready)[:10]}")


def main():
    cfg = BC.load_config()
    if "--check" in sys.argv:
        BFLive(cfg, check=True).check_once()
    else:
        BFLive(cfg).run()


if __name__ == "__main__":
    main()
