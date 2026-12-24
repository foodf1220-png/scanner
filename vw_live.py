# -*- coding: utf-8 -*-
"""
vw_live.py - VWAP 2.5σ 양봉 모의매매 (서버 vw-paper.service, 평일 뉴욕 09:22 시작 ~ 15:58 정리 뒤 종료)
2026-12-08 사용자 지정: C자리 모의(cz_live.py)를 끄고 이걸로 교체, 손익절 +6/-6. 판단은 vw_core (백테스트와 같은 코드)
[실전] 2026-12-11 사용자: 실전 매매를 Bull Flag → A 바닥 반등으로. vw_config live 조건 (2.5σ · σ 2% 이상) 맞는 A 신호를
       state/fl_signal_queue.jsonl 에 strategy=VW 로 씀 (모의보다 먼저, 모의 계좌 규칙과 무관) -> bot.py (ACCEPT_STRATEGY=VW)
       토스 시장가 자동매수 -> monitor.py 익절 +4 / 손절 -6 / 60분 시간 청산 (서버 bot.env TP_PCT·SL_PCT·MAX_HOLD_MIN).
       실전 계좌 규칙 (동시 2종목·48%·하루 -4%) 은 bot.py·monitor.py. bf_live.py (Bull Flag) 신호는 bot.py 가 이제 안 받음

[흐름]
  검색 (2분마다, 야후 전 종목): 시가 / 전일 종가 >= 1.10 (갭 +10%) · 현재가 $0.8 이상 보통주 -> 감시
  1분봉 마감마다 (6초 뒤): 감시 종목 1분봉 (야후) -> 방금 끝난 봉이 신호면 (종가 <= VWAP - 2.5σ, 양봉, $1·$100만, 09:51~15:00)
                         토스 현재가로 가상 매수 (= 다음 봉 시가). 버전마다 계좌 규칙 확인 (동시 3 · 종목당 3번 · -2% · 3연패 쉼)
                         가상 보유 종목은 그 봉 고가·저가로도 익절·손절 확인
  4초마다: 가상 보유 종목 토스 현재가 -> 익절·손절·시간 청산
  뉴욕 15:58: 남은 가상 포지션 정리 + 🧪 모의매매 텔레그램에 하루 요약 (전략마다 따로)
[두 전략] (12/08 사용자: 두 가지 나눠서 제목, 각각 누적 수익률·승률)
  😊 반등 (A 바닥 반등) = 위 VWAP 2.5σ 양봉 (VWPaper). 버전 +4 하나 (12/12~, 12/11 하루 실전이던 설정. +3 은 12/09~12/11 후 뺌)
  🚀 급등 +3 (B 급등 가는 차트, 12/08~12/11) = 뉴욕 10:00 봉 시작 직후 감시 종목 09:30~09:59 모양 5개 체크 만점이면 가상 매수
       (GoPaper, go_core). 12/12 사용자 '급등 바꿀꺼야' -> vw_config go.enabled false, 대신 ⚡ 실시간돌파매매
  ⚡ 실시간돌파매매 +7 (12/12~, RTPaper, rt_core) = 15초마다 +10% 종목 검색 -> 당일 고가를 찍고 2분 이상 쉰 종목이 2초마다 토스
       현재가로 고가를 넘으면 돌파 -> 8초 (실전 봇 신호→주문 딜레이) 뒤 토스 현재가로 가상 체결, 익절 +7 / 손절 -3,
       5분 안에 +4.5% (5% 부근) 못 가면 청산. 거래마다 딜레이 초·% 기록 (자세한 건 rt_core.py)
       -> 12/12 저녁 +3 · 5분 +2% · 최대 60분, 12/12 밤 '모의매매는 하지말고 신호만' -> rt.signal_only (돌파 알림·기록만)
  🎯 C자리 +10 (12/12~, CZPaper, czv1_core = 사용자 'C자리 자동매매 전략 V1.0') = 장 전 야후 '+30%' 검색으로 어제 급등 기억
       (state/cz1_memory.json, 장 마감 때 오늘 급등도 저장) -> 급등일 1분봉으로 급등 시작·고점·시간 -> 오늘 3분봉 마감마다
       급등폭 50% 아래 매집 구간에서 거래량 1.2배 + 양봉·직전 종가 이상 (매수세 버전은 + 봉 위쪽 마감) + 매집 시간 >= 급등 시간
       이면 현재가로 가상 매수 -> 손절 지지 저점 -1% (최대 -10%), +10% 닿은 뒤 3분봉 첫 음봉에 청산, 15:58 정리
[🔴 실전 C자리] 2026-12-12 밤 사용자 '실전매매 두가지로 (🚩 깃발 + 🎯 C자리) · 20% 비중 · 최대 5개'. vw_config cz.live 버전
       (기본 3시간) 이 사는 봉이면 fl_signal_queue.jsonl 에 strategy=CZ (손절 계산용 지지 저점 L 포함) -> bot.py 자동매수 ->
       monitor.py 가 실제 체결가로 손절 (지지 -1%, 최대 -10%) 토스 조건주문. 토스에 봉 API 가 없어서 '+10% 닿은 뒤 3분봉 첫 음봉'과
       '3시간 안에 +10% 못 가면 정리'는 이 프로그램이 야후 1분봉으로 보고 strategy=CZ_EXIT 를 씀 -> bot.py 가 표시 -> monitor.py 시장가 매도.
       +10% 기준은 신호 가격 (실제 체결가와 몇 센트 차이). 기록 state/cz1_live.json (재시작해도 이어서 추적)
       감시 알림 (12/12 밤 사용자 '감시 종목 생기면 바로바로 알람'): strategy=NOTICE (src CZ) -> bot.py 가 🔴 실전 텔레그램.
       👀 오늘 감시 = 장 전 기억 목록 (반값 · 지금 상태) 한 번, ⏳ 매집 구간 = 오늘 반값 아래로 처음 내려온 3분봉 (종목당 1번)
[기록] A: state/vw_state.json (열린 가상 포지션·오늘 신호, 재시작해도 이어감), state/vw_trades.jsonl (끝난 거래 + 신호 특징),
       state/vw_signals.jsonl (모든 신호 특징·버전별 결정) / B: state/go_state.json, go_trades.jsonl, go_signals.jsonl
       / ⚡: state/rt_state.json, rt_trades.jsonl, rt_signals.jsonl / 🎯: state/cz1_state.json, cz1_trades.jsonl, cz1_signals.jsonl
       logs/vw_live_YYYYMMDD.log (둘 다)
[실행] python vw_live.py          실시간 (서비스)
       python vw_live.py --check  최근 장으로 검색·판단 한 번 (알림·기록 없음)
"""
import collections
import json
import os
import sys
import time
import traceback

import pandas as pd

import czv1_core as CV
import fl_core as FC
import go_core as GC
import rt_core as RC
import vw_core as VC
from bf_research import WHY_KO, Research
from fl_core import KST_S, clk, day_windows, iso, money, now_et, round_near
from toss_quote import TossQuote

QUEUE = os.path.join(FC.STATE_DIR, "fl_signal_queue.jsonl")             # 실전 신호 파일 (bot.py 가 읽음, bf_live.py 와 같은 파일)
STATE_FILE = os.path.join(FC.STATE_DIR, "vw_state.json")
TRADES_FILE = os.path.join(FC.STATE_DIR, "vw_trades.jsonl")
SIGNALS_FILE = os.path.join(FC.STATE_DIR, "vw_signals.jsonl")
GO_STATE_FILE = os.path.join(FC.STATE_DIR, "go_state.json")             # B 급등 가는 차트 (12/08 추가) - A 와 따로 기록
GO_TRADES_FILE = os.path.join(FC.STATE_DIR, "go_trades.jsonl")
GO_SIGNALS_FILE = os.path.join(FC.STATE_DIR, "go_signals.jsonl")
RT_STATE_FILE = os.path.join(FC.STATE_DIR, "rt_state.json")             # ⚡ 실시간돌파매매 (12/12 추가, B 대신) - 따로 기록
RT_TRADES_FILE = os.path.join(FC.STATE_DIR, "rt_trades.jsonl")
RT_SIGNALS_FILE = os.path.join(FC.STATE_DIR, "rt_signals.jsonl")
CZ_STATE_FILE = os.path.join(FC.STATE_DIR, "cz1_state.json")            # 🎯 C자리 V1.0 (12/12 추가) - 따로 기록
CZ_TRADES_FILE = os.path.join(FC.STATE_DIR, "cz1_trades.jsonl")
CZ_SIGNALS_FILE = os.path.join(FC.STATE_DIR, "cz1_signals.jsonl")
CZ_MEMORY_FILE = os.path.join(FC.STATE_DIR, "cz1_memory.json")          # 날짜별 +30% 급등 종목 (다음날 감시용 기억)
CZ_LIVE_FILE = os.path.join(FC.STATE_DIR, "cz1_live.json")              # 🔴 실전 C자리 (12/12 밤~): 오늘 실전 신호 낸 종목 청산 추적
FEAT_KEYS = ("gap", "vwap", "sigma", "sigma_pct", "lower", "dist_sigma", "dollar_m", "bar_open", "bar_close")


def _pb():
    import pullback
    return pullback


def before(bars, t):
    """t 전에 끝난 봉만. 데이터 없는 종목은 regular_1m 이 빈 표 (RangeIndex) 를 줘서 서버 pandas 3 에서 시각 비교가
    TypeError -> 그 분 처리 전체가 멈췄음 (12/08 09:50~09:59, 놓친 신호는 없었음). 빈 표는 그대로 돌려줌"""
    return bars[bars.index < t] if len(bars) else bars


def features(sig, now, nth):
    f = dict(price=float(sig["px"]), nth=nth, et=f"{pd.Timestamp(now).tz_convert(FC.ET_S):%H:%M}",
             bar=f"{pd.Timestamp(sig['t']).tz_convert(FC.ET_S):%H:%M}")
    for k in FEAT_KEYS:
        if sig.get(k) is not None:
            f[k] = round(float(sig[k]), 6)
    return f


class VWPaper(Research):
    """VWAP 2.5σ 가상 매매: 버전마다 익절·손절·시간 청산·σ 기준이 다르고, 계좌 규칙은 버전마다 따로 (bf_research 의 기록·누적 그대로)"""

    def __init__(self, cfg, log=print, dry=False, state_file=STATE_FILE, trades_file=TRADES_FILE,
                 signals_file=SIGNALS_FILE, sender=None):
        super().__init__(cfg, log, dry, state_file, trades_file, signals_file, sender)
        self.A, self.P = cfg["account"], cfg["pattern"]
        self.title = cfg.get("title") or f"VWAP {self.P['sigma_k']:g}σ 양봉"      # 알림 맨 앞 전략 이름 (A 바닥 반등)

    def _writable(self, path, default):
        return not self.dry

    def exit_text(self, v):
        s = f"+{v['tp_pct']:g}/-{v['sl_pct']:g}" + (f" {v['hold_min']:g}분" if v.get("hold_min") else "")
        k = VC.sigma_of(v, self.P)
        if k != self.P["sigma_k"]:
            s += f" · {k:g}σ"
        if (v.get("filter") or {}).get("min_sigma_pct"):
            s += f" · σ {v['filter']['min_sigma_pct']:g}%↑"
        if (v.get("filter") or {}).get("before_et"):
            s += f" · 뉴욕 {v['filter']['before_et']} 전"
        return s

    def describe(self):
        return ", ".join(f"{v['id']} {self.exit_text(v)}" for v in self.variants)

    def fired(self):
        return {s["key"] for s in self.signals if s.get("key")}

    def reject(self, v, f):
        return VC.filter_reason(v, self.P, f)

    def today_rows(self, vid):
        return [r for r in self.history() if r["day"] == self.day and r["v"] == vid]

    def block(self, v, tk, now):
        return VC.account_block(self.A, now, tk, [p for p in self.open if p["v"] == v["id"]], self.today_rows(v["id"]))

    def feat(self, sig, now, n):
        return features(sig, now, n)

    def head(self, tk, px, src, n, f):
        return [f"🧪 {self.title} · {tk} {money(px)} ({src}) · 오늘 {n}번째",
                f"VWAP {self.P['sigma_k']:g}σ 양봉 · 갭 +{f.get('gap', 0):.0f}% · VWAP {money(f['vwap'])} · σ {f['sigma_pct']:.1f}% · "
                f"하단선 {money(f['lower'])}",
                f"신호 봉 뉴욕 {f['bar']} {money(f['bar_open'])} → {money(f['bar_close'])} (VWAP -{f['dist_sigma']:.1f}σ) · "
                f"거래대금 ${f['dollar_m']:.1f}M"]

    def on_signal(self, sig, now, src="토스"):
        tk = sig["tk"]
        n = self.nth.get(tk, 0) + 1
        self.nth[tk] = n
        f = self.feat(sig, now, n)
        px = f["price"]
        E = px * (1 + FC.slip_pct(px, self.c) / 100)
        bought, lines_v, decide = [], [], {}
        for v in self.variants:
            why = self.reject(v, f) or self.block(v, tk, now)
            if why:
                decide[v["id"]] = why
                lines_v.append(f"{self.label(v)}  - {why}")
                continue
            TP, SL = VC.levels(E, v)
            hold = float(v.get("hold_min") or 0)
            self.open.append(dict(v=v["id"], name=v["name"], tk=tk, t_in=iso(now), px=px, E=E, TP=TP, SL=SL, nth=n,
                                  hold=hold, live=False, src=src, feat=f))
            decide[v["id"]] = "매수"
            bought.append(v)
            dead = f" · {pd.Timestamp(now).tz_convert(FC.ET_S) + pd.Timedelta(minutes=hold):%H:%M} 시간 청산" if hold else ""
            lines_v.append(f"{self.label(v)}  매수 {money(E)} → 익절 {money(TP)} (+{v['tp_pct']:g}%) / 손절 {money(SL)} "
                           f"(-{v['sl_pct']:g}%){dead}")
        self.signals.append(dict(tk=tk, t=iso(now), px=px, key=sig.get("key"), bought=bool(bought)))
        self.append(self.signals_file, SIGNALS_FILE, dict(day=self.day, tk=tk, t=iso(now), **f, decide=decide))
        self.save()
        head = self.head(tk, px, src, n, f)
        if not bought:
            self.log(f"[{self.title}] {tk} 신호 - 가상 매수 없음 ({'; '.join(lines_v)})")
            return
        self.log(" | ".join(head + lines_v))                           # 자세한 신호 정보는 로그에 (알림은 짧게)
        self.send(self.buy_text(tk, E, self.open[-len(bought):]))

    # ───────── 청산 ─────────
    @staticmethod
    def _exit_check(p, px, now, flat):
        """(청산가, 이유) 또는 None. 순서는 백테스트와 같음: 정리 시각 -> 시간 청산 -> 손절 (이미 더 아래면 그 가격) -> 익절"""
        held = (pd.Timestamp(now) - pd.Timestamp(p["t_in"])).total_seconds() / 60
        if flat:
            return px, "flat"
        if p.get("hold") and held >= p["hold"]:
            return px, "time"
        if px <= p["SL"]:
            return min(px, p["SL"]), "sl"
        if px >= p["TP"]:
            return p["TP"], "tp"
        return None

    def _report(self, done, now):
        if not done:
            return
        self.save()
        for r in done:
            self.log(f"[{self.title}] {r['tk']} {r['v']} {WHY_KO[r['why']]} {r['ret']:+.2f}% · {money(r['E'])} → {money(r['X'])} · "
                     f"보유 {r['hold']:.0f}분")
        lines = [self.brief_exit(done)]
        for vid in dict.fromkeys(r["v"] for r in done):           # 이번 청산으로 그 버전 매매가 멈췄으면 알림
            v = next((x for x in self.variants if x["id"] == vid), None)
            why = v and VC.account_block(self.A, now, "\0", [], self.today_rows(vid))
            if why and ("쉼" in why or "끝" in why):
                lines.append("⏸ " + (f"{v['name']} " if self.multi() else "") + why)
        self.send("\n".join(lines))

    def tick(self, now, W, quote, force=False):
        """열린 가상 포지션 현재가 -> 손절·익절·시간 청산 (닿으면 그 가격에서 슬리피지만큼 낮게)"""
        if not self.open:
            return
        if not force and time.time() - self.last_tick < self.tick_sec:
            return
        self.last_tick = time.time()
        q = quote(sorted({p["tk"] for p in self.open}), W)
        for tk, (px, _) in q.items():
            self.last_px[tk] = px
        flat = now >= W["flat"]
        slip = lambda x: x * (1 - FC.slip_pct(x, self.c) / 100)
        done = []
        for p in list(self.open):
            px = q.get(p["tk"], (None, None))[0]
            if px is None and flat:
                px = self.last_px.get(p["tk"])
            if px is None:
                continue
            hit = self._exit_check(p, px, now, flat)
            if hit:
                done.append(self.close(p, slip(hit[0]), hit[1], now))
        self._report(done, now)

    def bar_check(self, now, bars_by_tk):
        """방금까지 끝난 1분봉 고가·저가로 익절·손절 확인 (몇 초 간격 현재가 사이에 닿은 것). 진입한 분의 봉부터, 시간 청산 시각 전 봉만.
        같은 봉에 둘 다면 손절 먼저, 진입 다음 봉부터는 시가가 밖이면 시가 (백테스트 vw_core.sim_exit 과 같음)"""
        slip = lambda x: x * (1 - FC.slip_pct(x, self.c) / 100)
        done = []
        for p in list(self.open):
            bars = bars_by_tk.get(p["tk"])
            if bars is None or not len(bars):
                continue
            t0 = pd.Timestamp(p["t_in"]).tz_convert(FC.ET_S).floor("min")
            dead = t0 + pd.Timedelta(minutes=p["hold"]) if p.get("hold") else None
            for t, b in bars[bars.index >= t0].iterrows():
                if dead is not None and t >= dead:
                    break
                X = None
                if t > t0 and b["Open"] <= p["SL"]:
                    X = (b["Open"], "sl")
                elif t > t0 and b["Open"] >= p["TP"]:
                    X = (b["Open"], "tp")
                elif b["Low"] <= p["SL"]:
                    X = (p["SL"], "sl")
                elif b["High"] >= p["TP"]:
                    X = (p["TP"], "tp")
                if X:
                    done.append(self.close(p, slip(X[0]), X[1], now))
                    self.log(f"[{self.title}] {p['tk']} {WHY_KO[X[1]]} - 뉴욕 {t:%H:%M} 1분봉 (고 {money(b['High'])} 저 {money(b['Low'])})")
                    break
        self._report(done, now)

    # ───────── 장 마감 ─────────
    def day_note(self):
        """하루 요약 제목 아래 한 줄 (A: 신호·매수 수 / B: 10시 점검 결과)"""
        if not self.signals:
            return ["오늘 신호 없음"]
        tks = collections.Counter(s["tk"] for s in self.signals)
        nb = sum(1 for s in self.signals if s.get("bought"))
        return [f"신호 {len(self.signals)}건 ({len(tks)}종목) · 매수 {nb}건"]

    def day_end(self, now, W, quote):
        self.tick(now, W, quote, force=True)
        for p in list(self.open):
            self.close(p, p["E"], "flat", now)
            self.log(f"[{self.title}] {p['tk']} 마감 가격 확인 불가 - 진입가로 정리")
        self.save()
        self.send(self.brief_day_end(self.day_note()))


class GoPaper(VWPaper):
    """B 급등 가는 차트: 뉴욕 10:00 에 첫 30분 모양 5개 체크 (go_core) 만점이면 가상 매수. 청산·계좌 규칙·누적은 A 와 같은 코드,
    기록은 따로 (state/go_*)"""

    def __init__(self, cfg, log=print, dry=False, state_file=GO_STATE_FILE, trades_file=GO_TRADES_FILE,
                 signals_file=GO_SIGNALS_FILE, sender=None):
        g = cfg.get("go") or {}
        sub = dict(cfg, title=g.get("title") or "가는 차트", research=dict(cfg["research"], variants=g["variants"]))
        super().__init__(sub, log, dry, state_file, trades_file, signals_file, sender)
        self.G = GC.go_cfg(cfg)
        self.note = None                                                  # 10시 점검 결과 (하루 요약용)

    def feat(self, sig, now, n):
        f = dict(price=float(sig["px"]), nth=n, et=f"{pd.Timestamp(now).tz_convert(FC.ET_S):%H:%M}",
                 bar=f"{pd.Timestamp(sig['t_last']).tz_convert(FC.ET_S):%H:%M}", gap=round(float(sig["gap"]), 3))
        for k in ("score", "hi_min", "above_pct", "range_pos", "pm_high", "pm_gap_pct", "close", "open", "vwap", "dollar_m"):
            if sig.get(k) is not None:
                f[k] = round(float(sig[k]), 6)
        f["checks"] = list(sig["checks"])
        f["lows"] = [round(float(x), 6) for x in sig["lows"]]
        return f

    def head(self, tk, px, src, n, f):
        s = dict(f, checks=f["checks"], lows=f["lows"], pm_gap_pct=f.get("pm_gap_pct"))
        return ([f"🧪 {self.title} · {tk} {money(px)} ({src})",
                 f"뉴욕 10시 점수 {f['score']:.0f}/5 · 갭 +{f['gap']:.0f}% · 시가 {money(f['open'])} → 09:59 {money(f['close'])} "
                 f"({(f['close'] / f['open'] - 1) * 100:+.1f}%) · 거래대금 ${f['dollar_m']:.1f}M"]
                + [f"  {x}" for x in GC.check_text(s)])

    def day_note(self):
        return [self.note] if self.note else []


class RTPaper(VWPaper):
    """⚡ 실시간돌파매매 (12/12~): 돌파·딜레이 체결은 VWLive.rt_hot, 청산 = 익절·손절 + 5분 규칙 (rt_core.early_exit).
    계좌 규칙·누적·알림 모양은 A 와 같은 코드, 기록은 따로 (state/rt_*).
    signal_only (12/12 밤 사용자 '모의매매는 하지말고 신호만'): 돌파 때 🧪 알림 + 기록만 (alert), 가상 매수·청산·누적 없음"""

    def __init__(self, cfg, log=print, dry=False, state_file=RT_STATE_FILE, trades_file=RT_TRADES_FILE,
                 signals_file=RT_SIGNALS_FILE, sender=None):
        r = cfg.get("rt") or {}
        sub = dict(cfg, title=r.get("title") or RC.RT_DEFAULTS["title"], research=dict(cfg["research"], variants=r["variants"]))
        super().__init__(sub, log, dry, state_file, trades_file, signals_file, sender)
        self.R = RC.rt_cfg(cfg)
        self.signal_only = bool(self.R.get("signal_only"))
        self.tick_sec = float(self.R["poll_sec"])
        self.chased = 0                                                   # 오늘 '너무 뛰어서 추격 안 함' 수 (하루 요약용)

    def start_day(self, d):
        super().start_day(d)
        self.chased = 0

    def describe(self):
        if self.signal_only:
            return f"신호만 (모의 매매 없음 · 종목당 하루 {self.R['max_signals_per_ticker']:g}번)"
        return super().describe()

    # ───────── 신호만 ─────────
    def alert(self, sig, now):
        """돌파 신호 알림 + 기록 (state/rt_signals.jsonl). 종목당 하루 max_signals_per_ticker 번까지. 보냈으면 True"""
        tk, R = sig["tk"], self.R
        if self.nth.get(tk, 0) >= R["max_signals_per_ticker"]:
            self.log(f"[{self.title}] {tk} 돌파 {money(sig['sig_px'])} - 오늘 이 종목 신호 {R['max_signals_per_ticker']:g}번 다 보내서 알림 안 함")
            return False
        n = self.nth.get(tk, 0) + 1
        self.nth[tk] = n
        px = float(sig["sig_px"])
        t_hod = pd.Timestamp(sig["t_hod"]).tz_convert(FC.ET_S)
        f = dict(px=px, level=round(float(sig["level"]), 6), t_hod=f"{t_hod:%H:%M}", nth=n,
                 et=f"{pd.Timestamp(now).tz_convert(FC.ET_S):%H:%M:%S}")
        for k in ("age_s", "chg", "dollar_m"):
            if sig.get(k) is not None:
                f[k] = round(float(sig[k]), 3)
        self.signals.append(dict(tk=tk, t=iso(now), px=px, key=sig.get("key"), bought=False, chg=f.get("chg")))
        self.append(self.signals_file, RT_SIGNALS_FILE, dict(day=self.day, tk=tk, t=iso(now), **f))
        self.save()
        self.log(f"⚡ [{self.title}] {tk} 돌파 신호 {money(f['level'])} → {money(px)} (토스 시세 {f.get('age_s', '?')}초 전) · 오늘 {n}번째")
        self.send(f"🧪 {self.title} · {tk} 돌파 {money(px)}\n"
                  f"당일 고가 {money(f['level'])} (뉴욕 {f['t_hod']}) 넘음"
                  + (f" · 전일 대비 +{f['chg']:.0f}%" if f.get("chg") is not None else "")
                  + (f" · 거래대금 ${f['dollar_m']:.1f}M" if f.get("dollar_m") is not None else "")
                  + (f" · 오늘 {n}번째" if n > 1 else ""))
        return True

    def signal_summary(self):
        """장 마감 한 번: 오늘 신호 목록 (뉴욕 / 한국 시각)"""
        head = f"🧪 {self.title} · {pd.Timestamp(self.day):%m/%d} 신호 정리"
        if not self.signals:
            return head + "\n오늘 돌파 신호 없음" + (f" (너무 뛰어 알림 안 함 {self.chased}건)" if self.chased else "")
        tks = {s["tk"] for s in self.signals}
        lines = [head, f"돌파 신호 {len(self.signals)}건 ({len(tks)}종목)" + (f" · 너무 뛰어 알림 안 함 {self.chased}건" if self.chased else "")]
        for s in self.signals[:40]:
            t = pd.Timestamp(s["t"])
            lines.append(f"{t.tz_convert(FC.ET_S):%H:%M} ({t.tz_convert(FC.KST_S):%H:%M}) {s['tk']} {money(s['px'])}"
                         + (f" +{s['chg']:.0f}%" if s.get("chg") is not None else ""))
        if len(self.signals) > 40:
            lines.append(f"… 외 {len(self.signals) - 40}건")
        return "\n".join(lines)

    def day_end(self, now, W, quote):
        if not self.signal_only:
            return super().day_end(now, W, quote)
        self.save()
        self.send(self.signal_summary())

    def rule_tail(self, v, short=False):
        """익절·손절 밖의 청산 규칙 글: '5분 안에 +4.5% 못 가면 청산' · '최대 30분' (없으면 빈 목록)"""
        R, out = self.R, []
        if R.get("early_min"):
            out.append(f"{R['early_min']:g}분 안 +{R['early_need_pct']:g}%" if short
                       else f"{R['early_min']:g}분 안에 +{R['early_need_pct']:g}% 못 가면 청산")
        if v.get("hold_min"):
            out.append(f"최대 {v['hold_min']:g}분")
        return out

    def exit_text(self, v):
        return " · ".join([f"+{v['tp_pct']:g}/-{v['sl_pct']:g}"] + self.rule_tail(v, short=True))

    def reject(self, v, f):
        return None

    def feat(self, sig, now, n):
        px = float(sig["px"])
        E = px * (1 + FC.slip_pct(px, self.c) / 100)
        f = dict(price=px, nth=n, et=f"{pd.Timestamp(now).tz_convert(FC.ET_S):%H:%M:%S}", bar=f"{pd.Timestamp(now).tz_convert(FC.ET_S):%H:%M}",
                 level=round(float(sig["level"]), 6), t_hod=f"{pd.Timestamp(sig['t_hod']).tz_convert(FC.ET_S):%H:%M}",
                 sig_px=round(float(sig["sig_px"]), 6), t_sig=iso(sig["t_sig"]),
                 delay_s=round((pd.Timestamp(now) - pd.Timestamp(sig["t_sig"])).total_seconds(), 1),
                 fill_pct=round((E / float(sig["sig_px"]) - 1) * 100, 3))
        for k in ("age_s", "fill_age_s", "chg", "dollar_m"):
            if sig.get(k) is not None:
                f[k] = round(float(sig[k]), 3)
        return f

    def head(self, tk, px, src, n, f):
        return [f"🧪 {self.title} · {tk} {money(px)} ({src}) · 오늘 {n}번째",
                f"돌파 기준가 {money(f['level'])} (당일 고가 뉴욕 {f['t_hod']}) · 신호 {money(f['sig_px'])} → {f['delay_s']:.0f}초 뒤 "
                f"{money(px)} (슬리피지 포함 {f['fill_pct']:+.2f}%) · 토스 시세 지연 신호 {f.get('age_s', '?')}초 / 체결 "
                f"{f.get('fill_age_s', '?')}초 · 전일 대비 +{f.get('chg', 0):.0f}% · 거래대금 ${f.get('dollar_m', 0):.1f}M"]

    def buy_text(self, tk, E, ps):
        """🧪 제목 · 종목 매수 $체결가 / 익절 · 손절 · 5분 규칙 / 돌파 기준가 · 신호가 → 딜레이 뒤 체결가 (%)"""
        p = ps[0]
        v = next(x for x in self.variants if x["id"] == p["v"])
        f = p["feat"]
        return "\n".join([f"🧪 {self.title} · {tk} 매수 {money(E)}",
                          " · ".join([f"익절 {money(p['TP'])} (+{v['tp_pct']:g}%)", f"손절 {money(p['SL'])} (-{v['sl_pct']:g}%)"]
                                     + self.rule_tail(v)),
                          f"돌파 {money(f['level'])} · 신호 {money(f['sig_px'])} → {f['delay_s']:.0f}초 뒤 체결 {money(E)} "
                          f"({f['fill_pct']:+.1f}%)"])

    def _exit_check(self, p, px, now, flat):
        """정리 시각 -> 손절 (이미 더 아래면 그 가격) -> 익절 -> 5분 규칙 -> 최대 보유. 최고가 (peak) 는 진입 뒤 현재가로 갱신"""
        if flat:
            return px, "flat"
        p["peak"] = max(p.get("peak", p["E"]), px)
        if px <= p["SL"]:
            return min(px, p["SL"]), "sl"
        if px >= p["TP"]:
            return p["TP"], "tp"
        v = next((x for x in self.variants if x["id"] == p["v"]), {})
        if RC.early_exit(p, now, self.R) or RC.hold_exit(p, now, float(v.get("hold_min") or 0)):
            return px, "time"
        return None

    def bar_check(self, now, bars_by_tk):
        """끝난 1분봉 고가·저가로 익절·손절 (2초 사이에 닿은 것). 진입한 분의 봉은 진입 전 가격이 섞여 있어 안 봄 (그 분은 2초 현재가로).
        5분 규칙용 최고가도 진입 뒤 봉 (5분 안에 끝난 봉) 고가로 갱신"""
        slip = lambda x: x * (1 - FC.slip_pct(x, self.c) / 100)
        done = []
        for p in list(self.open):
            bars = bars_by_tk.get(p["tk"])
            if bars is None or not len(bars):
                continue
            t_in = pd.Timestamp(p["t_in"]).tz_convert(FC.ET_S)
            t0, dead = t_in.floor("min"), t_in + pd.Timedelta(minutes=float(self.R["early_min"]))
            for t, b in bars[bars.index > t0].iterrows():
                X = None
                if b["Open"] <= p["SL"]:
                    X = (b["Open"], "sl")
                elif b["Open"] >= p["TP"]:
                    X = (b["Open"], "tp")
                elif b["Low"] <= p["SL"]:
                    X = (p["SL"], "sl")
                elif b["High"] >= p["TP"]:
                    X = (p["TP"], "tp")
                if X:
                    done.append(self.close(p, slip(X[0]), X[1], now))
                    self.log(f"[{self.title}] {p['tk']} {WHY_KO[X[1]]} - 뉴욕 {t:%H:%M} 1분봉 (고 {money(b['High'])} 저 {money(b['Low'])})")
                    break
                if t + FC.MIN <= dead:
                    p["peak"] = max(p.get("peak", p["E"]), float(b["High"]))
        self._report(done, now)

    def day_note(self):
        """돌파·매수 수 + 체결 딜레이 평균 (초 · 신호가 대비 %)"""
        if not self.signals and not self.chased:
            return ["오늘 돌파 없음"]
        tks = {s["tk"] for s in self.signals}
        nb = sum(1 for s in self.signals if s.get("bought"))
        line = f"돌파 {len(self.signals)}건 ({len(tks)}종목) · 매수 {nb}건" + (f" · 너무 뛰어 추격 안 함 {self.chased}건" if self.chased else "")
        rows = [r for r in self.history() if r["day"] == self.day] + list(self.open)
        fs = [r["feat"] for r in rows if (r.get("feat") or {}).get("delay_s") is not None]
        out = [line]
        if fs:
            out.append(f"체결 딜레이 평균 {sum(f['delay_s'] for f in fs) / len(fs):.0f}초 · 신호가 대비 "
                       f"{sum(f['fill_pct'] for f in fs) / len(fs):+.2f}% (슬리피지 포함)")
        return out


class CZPaper(VWPaper):
    """🎯 C자리 V1.0 (12/12~ 사용자 스펙): 전날 +30% 급등 종목을 기억 (state/cz1_memory.json) -> 오늘 3분봉으로
    급등폭 50% 아래 매집 구간에서 거래량 증가 + 가격 상승(하락 멈춤) 이면 가상 매수 -> 손절 = 지지 저점 -1% (최대 -10%),
    +10% 닿은 뒤 3분봉 첫 음봉에 청산. 판단은 czv1_core (백테스트 czv1_backtest 와 같은 함수). 버전 = 가격 조건 (pa) 만 다름"""

    def __init__(self, cfg, log=print, dry=False, state_file=CZ_STATE_FILE, trades_file=CZ_TRADES_FILE,
                 signals_file=CZ_SIGNALS_FILE, sender=None, memory_file=CZ_MEMORY_FILE):
        c = cfg.get("cz") or {}
        sub = dict(cfg, title=c.get("title") or CV.CV_DEFAULTS["title"], research=dict(cfg["research"], variants=c["variants"]))
        super().__init__(sub, log, dry, state_file, trades_file, signals_file, sender)
        self.P = CV.cv_cfg(cfg)
        self.memory_file = memory_file
        self.mem = {}                                                      # 오늘 감시: {종목: dict(info, post_d, chg, dollar)}
        self.mem_day, self.mem_src = None, ""

    BASE_KEYS = ("pa", "entry", "base_hold_min", "base_near_pct", "base_green")

    def pv(self, v):
        """버전 설정 = 공통 cz + 버전의 진입 방식 (pa · 12/16 매집 entry/base_*)"""
        return {**self.P, **{k: v[k] for k in self.BASE_KEYS if k in v}}

    def entry_text(self, P):
        """진입 조건 한 줄: 매집 (지지 N분 버팀 · 지지 +x% 안 · 양봉) / 예전 (거래량 x배 양봉 · 매집 x배)"""
        if P.get("entry") == "base":
            near = P.get("base_near_pct")
            return (f"반값 아래 지지 {float(P.get('base_hold_min', 30)):g}분 버팀" + (f" · 지지 +{float(near):g}% 안" if near is not None else "")
                    + (" 양봉" if P.get("base_green", True) else "") + " 매수 (거래량 안 기다림)")
        return (f"{'매수세 (봉 위쪽 마감)' if P.get('pa') == 'buy' else '양봉·직전 종가 이상'} · 거래량 {P['vol_mult']:g}배 · "
                f"매집 {P['time_ratio_min']:g}배")

    def arm_of(self, v):
        """버전의 익절 기준 % (12/23 '매집 넓게 +20': 버전 arm_pct, 없으면 공통 +10)"""
        return float((v or {}).get("arm_pct") or self.P["arm_pct"])

    @staticmethod
    def fixed_tp(v):
        """12/23~ exit "tp" 버전: 익절가 닿으면 바로 청산 (음봉 안 기다림)"""
        return (v or {}).get("exit") == "tp"

    def need_pct(self, v):
        return float(v.get("arm_within_pct") or v.get("arm_pct") or self.P["arm_pct"])

    @staticmethod
    def v_end(v, W):
        """버전의 새 매수 마감 (12/16 '예전 실전 + 뉴욕 13시 마감 적용'): buy_end_et 있으면 min(공통 마감, 뉴욕 그 시각).
        13시 뒤 매수는 15:30 정리 전에 +10% 갈 시간이 모자람 (백테스트 11건 중 1승 · +10% 닿은 것 0)"""
        e = v.get("buy_end_et") if v else None
        if not e:
            return W["buy_end"]
        return min(W["buy_end"], W["open"].normalize() + pd.Timedelta(minutes=VC._hm(e)))

    def exit_text(self, v):
        P = self.P
        lim = float(v.get("arm_within_min") or 0)
        ex = f"+{self.arm_of(v):g}% 익절" if self.fixed_tp(v) else f"+{self.arm_of(v):g}% 뒤 3분봉 첫 음봉"
        return (("어제 급등만 · " if v.get("prev_only") else "")
                + f"{self.entry_text(self.pv(v))} · {ex} · 손절 지지 -{P['sl_buffer_pct']:g}% (최대 -{P['max_risk_pct']:g}%)"
                + (f" · {lim / 60:g}시간 안에 +{self.need_pct(v):g}% 못 가면 정리" if lim
                   else " · 시간 제한 없음 (마감까지 기다림)" if v.get("entry") == "base" else "")
                + (f" · 새 매수 뉴욕 {v['buy_end_et']} 까지" if v.get("buy_end_et") else ""))

    def describe(self):
        return ", ".join(f"{v['name']} {self.exit_text(v)}" for v in self.variants)

    # ───────── 기억 (전날 급등) ─────────
    def load_memory(self, day):
        try:
            with open(self.memory_file, encoding="utf-8") as f:
                return (json.load(f) or {}).get(str(day))
        except (OSError, ValueError):
            return None

    def save_memory(self, day, mem):
        if self.dry:
            return
        allm = {}
        try:
            with open(self.memory_file, encoding="utf-8") as f:
                allm = json.load(f) or {}
        except (OSError, ValueError):
            allm = {}
        allm[str(day)] = mem
        allm = dict(sorted(allm.items())[-20:])                            # 최근 10 거래일 (날짜 + '날짜 pre' 프리장 급등)
        os.makedirs(os.path.dirname(self.memory_file), exist_ok=True)
        tmp = self.memory_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(allm, f, ensure_ascii=False)
        os.replace(tmp, self.memory_file)

    def n_pre(self):
        return sum(1 for m in self.mem.values() if m.get("src") == "pre")

    def pre_head(self):
        """프리장 급등 종목이 있으면 ' · 오늘 프리장 +30% 급등 N' (없으면 빈 문자열 - 예전 문구 그대로)"""
        n = self.n_pre()
        return f" · 오늘 프리장 +{CV.pre_cfg(self.P)['surge_min_pct']:g}% 급등 {n}종목" if n else ""

    @staticmethod
    def surge_word(m):
        return "오늘 프리장" if m.get("src") == "pre" else "어제"

    def watch_text(self):
        head = f"🧪 {self.title} · 오늘 감시 (어제 +{self.P['surge_min_pct']:g}% 급등 {len(self.mem) - self.n_pre()}종목{self.pre_head()})"
        if not self.mem:
            return head + "\n어제 조건 맞는 급등 없음 - 오늘 C자리 매매 없음"
        rows = []
        for tk, m in sorted(self.mem.items(), key=lambda a: -a[1]["dollar"]):
            i = m["info"]
            rows.append(f"{tk} {'프리장 ' if m.get('src') == 'pre' else ''}+{m['chg']:.0f}% · 급등 {money(i['S'])}→{money(i['H'])} "
                        f"({i['Ts']:.0f}분) · 반값 {money(CV.half(i, self.P))}")
        return head + "\n" + "\n".join(rows)

    # ───────── 신호·매수 (3분봉 마감마다) ─────────
    def entered(self, vid, tk):
        return (sum(1 for r in self.today_rows(vid) if r["tk"] == tk)
                + sum(1 for p in self.open if p["v"] == vid and p["tk"] == tk))

    def check_bar(self, tk, post, W, t_bar):
        """고점 뒤 3분봉 (급등일 + 오늘 끝난 봉, 마지막 = t_bar) -> 이번 봉에 사는 버전 [(v, 특징)] (없으면 [])"""
        m = self.mem.get(tk)
        if m is None or not len(post) or post.index[-1] != t_bar or t_bar < W["open"]:
            return []
        P, bm = self.P, pd.Timedelta(minutes=self.P["bar_min"])
        t_end = t_bar + bm
        if t_bar < W["buy_start"] or t_end > W["buy_end"]:
            return []
        B = CV.arrays(post)
        z = CV.run_zone(B, m["info"], P)
        k = len(post) - 1
        today = post.index >= W["open"]
        cum = float((B["c"][today] * B["v"][today]).sum())
        out = []
        for v in self.variants:
            if self.entered(v["id"], tk) >= P["max_entries_per_ticker"] or t_end > self.v_end(v, W):
                continue
            if v.get("prev_only") and m.get("src") == "pre":                   # 12/23 '매집 넓게 +20': 어제 급등 종목만
                continue
            why = CV.entry_check(z, k, B, t_end, W, cum, self.pv(v))
            if why is None:
                n = int(P["vol_avg_bars"])
                h, l, c = B["h"][k], B["l"][k], B["c"][k]
                avg = float(B["v"][max(0, k - n):k].mean()) if k > 0 else 0.0
                f = dict(bar=f"{t_bar:%H:%M}", L=round(z.L, 6), M=round(z.M, 6), S=m["info"]["S"], H=m["info"]["H"],
                         Ts=m["info"]["Ts"], Ta=round(CV.trade_min(z.tL, t_end, m["info"], W), 1),
                         tL=f"{pd.Timestamp(z.tL).tz_convert(FC.ET_S):%m/%d %H:%M}",
                         volx=round(B["v"][k] / avg, 2) if avg > 0 else None,      # 매집 진입은 프리장 (거래량 0) 봉 뒤라 없을 수 있음
                         close_pos=round((c - l) / (h - l), 2) if h > l else None, bar_close=c, chg_d=m["chg"],
                         pre=m.get("src") == "pre", entry=self.pv(v).get("entry") or "vol",
                         near=round((c / z.L - 1) * 100, 2) if z.L else None)
                f["ratio"] = round(f["Ta"] / m["info"]["Ts"], 2)
                out.append((v, f))
        return out

    def buy(self, tk, hits, px, src, now):
        """같은 봉에서 산 버전들을 한 알림으로. 손절 = 지지 저점 -1% (체결가 -10% 보다 멀면 -10%)"""
        n = self.nth.get(tk, 0) + 1
        self.nth[tk] = n
        E = px * (1 + FC.slip_pct(px, self.c) / 100)
        f = dict(hits[0][1], price=px, nth=n, et=f"{pd.Timestamp(now).tz_convert(FC.ET_S):%H:%M:%S}")
        SL = round_near(CV.stop_of(E, f["L"], self.P))
        arm = round_near(E * (1 + self.P["arm_pct"] / 100))
        bought, decide, lims, exits = [], {}, set(), []
        for v, _ in hits:
            why = self.block(v, tk, now)
            if why:
                decide[v["id"]] = why
                continue
            lim = float(v.get("arm_within_min") or 0)                       # 12/12 밤: N분 안에 +10% 못 가면 정리 (버전 비교)
            extra = dict(arm_by=iso(pd.Timestamp(now) + pd.Timedelta(minutes=lim)), reached=False,
                         need=round_near(E * (1 + self.need_pct(v) / 100))) if lim else {}
            if lim:
                lims.add((lim, self.need_pct(v)))
            TP = round_near(E * (1 + self.arm_of(v) / 100))
            if self.fixed_tp(v):
                extra["exit"] = "tp"
            self.open.append(dict(v=v["id"], name=v["name"], tk=tk, t_in=iso(now), px=px, E=E, TP=TP, SL=SL, nth=n, hold=0.0,
                                  live=False, src=src, feat=f, armed=False, **extra))
            decide[v["id"]] = "매수"
            bought.append(v)
            line = (f"+{self.arm_of(v):g}% {money(TP)} 닿으면 바로 익절" if self.fixed_tp(v)
                    else f"+{self.arm_of(v):g}% {money(TP)} 닿은 뒤 3분봉 첫 음봉에 청산")
            if line not in [x for _, x in exits]:
                exits.append((v["name"], line))
        self.signals.append(dict(tk=tk, t=iso(now), px=px, key=f"{tk}|{f['bar']}", bought=bool(bought)))
        self.append(self.signals_file, CZ_SIGNALS_FILE, dict(day=self.day, tk=tk, t=iso(now), **f, decide=decide))
        self.save()
        if not bought:
            self.log(f"[{self.title}] {tk} 신호 - 계좌 규칙으로 안 삼 ({decide})")
            return
        names = "·".join(v["name"] for v in bought)
        self.log(f"[{self.title}] {tk} 매수 {money(E)} ({src}) · {names} · {f}")
        self.send(f"🧪 {self.title} · {tk} 매수 {money(E)}" + (f" ({names})" if self.multi() else "") + "\n"
                  f"손절 {money(SL)} ({(SL / E - 1) * 100:+.1f}%, 지지 {money(f['L'])} 아래) · "
                  + (exits[0][1] if len(exits) == 1 else " / ".join(f"{nm}: {x}" for nm, x in exits)) + "\n"
                  + f"{'오늘 프리장' if f.get('pre') else '어제'} {money(f['S'])}→{money(f['H'])} 급등 ({f['Ts']:.0f}분) · 반값 {money(f['M'])} · "
                  + (f"지지 {f['Ta']:.0f}분 버팀 · 지지 +{f['near']:.1f}% 에서 매집 매수" if f.get("entry") == "base"
                     else f"매집 {f['Ta']:.0f}분 ({f['ratio']:.1f}배) · 거래량 {f['volx'] or 0:.1f}배")
                  + "".join(f"\n{lim / 60:g}시간 버전: 뉴욕 {pd.Timestamp(now).tz_convert(FC.ET_S) + pd.Timedelta(minutes=lim):%H:%M} 까지 "
                            f"+{pct:g}% 못 가면 정리" for lim, pct in sorted(lims)))

    # ───────── 청산 ─────────
    def time_due(self, p, t):
        """N분 버전: 마감 시각 지났는데 +10% 에 한 번도 못 닿았나 (백테스트 exit_sim 과 같은 순서: 시간 -> 손절 -> 닿음)"""
        return bool(p.get("arm_by")) and not p.get("reached") and pd.Timestamp(t) >= pd.Timestamp(p["arm_by"])

    def reach(self, p, px):
        if p.get("arm_by") and not p.get("reached") and px >= p["need"]:
            p["reached"] = True
            self.save()

    def _exit_check(self, p, px, now, flat):
        """정리 시각 -> (N분 버전) 시간 정리 -> 손절 (지지 붕괴) -> +10% 닿으면 '익절 감시' 시작 (청산은 3분봉 마감 때 bar_exit)"""
        if flat:
            return px, "flat"
        self.reach(p, px)
        if self.time_due(p, now):
            return px, "time"
        if px <= p["SL"]:
            return min(px, p["SL"]), "sl"
        if p.get("exit") == "tp":                                           # 12/23 고정 익절: 닿으면 익절가에 청산 (백테스트 exit_sim 'tp')
            return (p["TP"], "tp") if px >= p["TP"] else None
        if not p.get("armed") and px >= p["TP"]:
            self.arm(p, now, px)
        return None

    def arm(self, p, now, px):
        p["armed"], p["t_arm"] = True, iso(now)
        self.log(f"[{self.title}] {p['tk']} +{self.P['arm_pct']:g}% 닿음 ({money(px)}) - 이제 3분봉 첫 음봉에 청산")
        self.save()

    def bar_check(self, now, bars_by_tk):
        """끝난 1분봉 (진입한 분 다음부터) 저가·고가로 손절·+10% 닿음 확인 (토스 4초 사이)"""
        slip = lambda x: x * (1 - FC.slip_pct(x, self.c) / 100)
        done = []
        for p in list(self.open):
            bars = bars_by_tk.get(p["tk"])
            if bars is None or not len(bars):
                continue
            t0 = pd.Timestamp(p["t_in"]).tz_convert(FC.ET_S).floor("min")
            for t, b in bars[bars.index > t0].iterrows():
                if self.time_due(p, t):                                     # 현재가 확인이 끊겼던 경우: 마감 시각 뒤 첫 봉 시가
                    done.append(self.close(p, slip(float(b["Open"])), "time", now))
                    self.log(f"[{self.title}] {p['tk']} {p['name']} 시간 정리 - 뉴욕 {t:%H:%M} 1분봉 시가 {money(b['Open'])}")
                    break
                if b["Low"] <= p["SL"]:
                    X = min(float(b["Open"]), p["SL"])
                    done.append(self.close(p, slip(X), "sl", now))
                    self.log(f"[{self.title}] {p['tk']} 손절 - 뉴욕 {t:%H:%M} 1분봉 저가 {money(b['Low'])}")
                    break
                self.reach(p, float(b["High"]))
                if p.get("exit") == "tp":
                    if b["High"] >= p["TP"]:
                        done.append(self.close(p, slip(p["TP"]), "tp", now))                # 백테스트처럼 익절가 (갭 위로 열려도)
                        self.log(f"[{self.title}] {p['tk']} {p['name']} 익절 - 뉴욕 {t:%H:%M} 1분봉 고가 {money(b['High'])}")
                        break
                    continue
                if not p.get("armed") and b["High"] >= p["TP"]:
                    self.arm(p, t, float(b["High"]))
        self._report(done, now)

    def bar_exit(self, now, bars3_by_tk, t_bar, quote, W):
        """3분봉 t_bar 마감: +10% 닿은 포지션이 그 봉 (닿은 봉부터) 음봉이면 지금 가격으로 청산"""
        slip = lambda x: x * (1 - FC.slip_pct(x, self.c) / 100)
        hits = []
        for p in self.open:
            if not p.get("armed"):
                continue
            b = bars3_by_tk.get(p["tk"])
            if b is None or t_bar not in b.index:
                continue
            if t_bar < pd.Timestamp(p["t_arm"]).tz_convert(FC.ET_S).floor(f"{self.P['bar_min']}min"):
                continue
            B = CV.arrays(b[b.index <= t_bar])
            if CV.reversal(self.P["exit"], len(B["t"]) - 1, B, CV.ema_of(B["c"], int(self.P["ema_len"]))):
                hits.append(p)
        if not hits:
            return
        q = quote(sorted({p["tk"] for p in hits}), W)
        done = []
        for p in hits:
            px = q.get(p["tk"], (None, None))[0]
            if px is None:
                continue
            X = slip(px)
            done.append(self.close(p, X, "tp" if X > p["E"] else "sl", now))
            self.log(f"[{self.title}] {p['tk']} 3분봉 음봉 (뉴욕 {t_bar:%H:%M}) - 청산 {money(px)}")
        self._report(done, now)

    def day_note(self):
        tks = sorted(tk for tk, m in self.mem.items() if m.get("src") != "pre")
        pre = sorted(tk for tk, m in self.mem.items() if m.get("src") == "pre")
        head = (f"어제 +{self.P['surge_min_pct']:g}% 급등 기억 {len(tks)}종목" + (f" ({', '.join(tks[:10])})" if tks else "")
                + (f" · 오늘 프리장 급등 {len(pre)}종목 ({', '.join(pre[:10])})" if pre else ""))
        nb = sum(1 for s in self.signals if s.get("bought"))
        return [head, f"C자리 신호 {len(self.signals)}건 · 매수 {nb}건" if self.signals else "오늘 C자리 신호 없음"]


class VWLive:
    def __init__(self, cfg, check=False):
        self.c, self.P, self.check = cfg, cfg["pattern"], check
        self.toss = TossQuote()
        self.toss_err_t = 0.0
        self.paper = VWPaper(cfg, self.log, dry=check)
        self.go = GoPaper(cfg, self.log, dry=check) if (cfg.get("go") or {}).get("enabled") else None
        self.go_done = False                                                # 오늘 10시 점검 끝났는지
        self.rt = RTPaper(cfg, self.log, dry=check) if (cfg.get("rt") or {}).get("enabled") else None   # ⚡ (12/12~)
        self.rt_watch, self.rt_arm, self.rt_pend, self.rt_fired = {}, {}, [], set()
        self.rt_next_scan, self.rt_err_t = None, 0.0
        self.cz = CZPaper(cfg, self.log, dry=check) if (cfg.get("cz") or {}).get("enabled") else None   # 🎯 C자리 V1.0 (12/12~)
        self.cz_last_bar = None
        czl = (cfg.get("cz") or {}).get("live") or {}
        self.cz_live = czl if (self.cz and czl.get("enabled")) else None   # 🔴 실전 C자리 (12/12 밤~)
        self.cz_live_file, self.cz_lv, self.cz_lv_day = CZ_LIVE_FILE, {}, None
        self.cz_zone_seen = set()                                           # ⏳ 매집 구간 알림 보냈거나 장 전부터 구간 안인 종목
        self.live = cfg["live"] if (cfg.get("live") or {}).get("enabled") else None   # 실전 A (12/11~)
        self.queue = QUEUE
        self.kmin = min([self.P["sigma_k"]] + [VC.sigma_of(v, self.P) for v in self.paper.variants]
                        + ([VC.sigma_of(self.live, self.P)] if self.live else []))
        self.uni, self.cands = {}, {}
        self.seen, self.fired = {}, set()
        self.logf = None
        self.next_scan = None
        self.last_min = None

    def log(self, msg):
        n = now_et()
        line = f"[{n:%H:%M:%S}ET {n.tz_convert(KST_S):%H:%M}KST] {msg}"
        print(line, flush=True)
        if self.logf:
            self.logf.write(line + "\n")
            self.logf.flush()

    def quote(self, tks, W):
        """현재가 {종목: (가격, 출처)} - 토스 (서버), 안 되는 종목만 야후 1분봉 마지막 종가"""
        out = {}
        if self.toss.available():
            for tk in tks:
                try:
                    out[tk] = (self.toss.price(tk), "토스")
                except Exception as e:
                    if time.time() - self.toss_err_t > 60:
                        self.toss_err_t = time.time()
                        self.log(f"{tk} 토스 현재가 실패 → 야후로 확인: {type(e).__name__}: {e}")
                    if not self.toss.available():
                        break
        rest = [tk for tk in tks if tk not in out]
        if rest:
            data = _pb().download(rest, period="1d", interval="1m", prepost=False)
            for tk in rest:
                bars = FC.regular_1m(data.get(tk), W)
                if not bars.empty:
                    out[tk] = (float(bars["Close"].iat[-1]), "야후")
        return out

    # ───────── 검색 ─────────
    def scan(self, now, W):
        pb = _pb()
        try:
            quotes, _ = pb.screen_all()
        except Exception as e:
            self.log(f"전 종목 검색 실패 ({type(e).__name__}) - 기존 감시 종목으로 계속")
            return []
        d, g = W["open"].date(), 1 + self.P["gap_min_pct"] / 100
        new = []
        for x in quotes:
            s = x.get("symbol")
            if s not in self.uni or s in self.cands or pb.epoch_date(x.get("regularMarketTime")) != d:
                continue
            o, pc, px = x.get("regularMarketOpen"), x.get("regularMarketPreviousClose"), x.get("regularMarketPrice") or 0
            if o and pc and pc > 0 and o / pc >= g and px >= self.P["min_price"] * 0.8:
                self.cands[s] = dict(gap=(o / pc - 1) * 100, pc=pc)
                new.append(s)
        if new:
            self.log(f"감시 추가 {len(new)}종목: " + ", ".join(f"{s} +{self.cands[s]['gap']:.0f}%" for s in new[:15])
                     + (" …" if len(new) > 15 else "") + f" | 감시 {len(self.cands)}종목")
        return new

    # ───────── 실전 신호 (12/11~) ─────────
    def live_signal(self, sig, now, src):
        """live 조건 (σ 배수·σ 하한, vw_core.filter_reason = 모의·백테스트와 같은 판단) 맞으면 실전 신호 파일에 strategy=VW 한 줄
        -> bot.py 가 받아 토스 자동매수. 모의 계좌 규칙과 무관 (실전 계좌 규칙은 bot.py·monitor.py). 쓴 기록 (안 맞으면 None)"""
        L = self.live
        if not L:
            return None
        tk, px = sig["tk"], float(sig["px"])
        f = features(sig, now, 0)
        why = VC.filter_reason(L, self.P, f)
        if why:
            self.log(f"[실전] {tk} 신호 - 실전 조건 아님 ({why}), 주문 신호 안 냄")
            return None
        pc = (self.cands.get(tk) or {}).get("pc")
        rec = dict(strategy=L.get("strategy", "VW"), tk=tk, px_src=src, name="", mode="VW", title=L.get("name", ""),
                   t=iso(now.floor("min")), t_sig=iso(now), t_detect=iso(now), bar=f["bar"], key=sig.get("key"), px=round(px, 6),
                   SL=round_near(px * (1 - L["sl_pct"] / 100)), TP=round_near(px * (1 + L["tp_pct"] / 100)),
                   sl_pct=float(L["sl_pct"]), tp_pct=float(L["tp_pct"]), hold_min=float(L.get("hold_min") or 0),
                   chg=round((px / pc - 1) * 100, 2) if pc else None, gap=round(float(sig.get("gap") or 0), 2),
                   vwap=round(float(sig["vwap"]), 6), sigma_pct=round(float(sig["sigma_pct"]), 3),
                   dist_sigma=round(float(sig["dist_sigma"]), 3), dollar_m=round(float(sig["dollar_m"]), 3),
                   rvol=None, score=None, block=None)
        self.log(f"🔴 [실전] {tk} A 신호 → 봇 ({src} ${px:.4g}, VWAP -{rec['dist_sigma']:.1f}σ · σ {rec['sigma_pct']:.1f}% · "
                 f"익절 ${rec['TP']} / 손절 ${rec['SL']} / {rec['hold_min']:g}분)")
        self.queue_write(rec)
        return rec

    def queue_write(self, rec):
        """실전 신호 파일에 한 줄 (--check · 시험은 self.check 라 안 씀)"""
        if self.check:
            return
        os.makedirs(os.path.dirname(self.queue), exist_ok=True)
        with open(self.queue, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ───────── 🔴 실전 C자리 (12/12 밤~) ─────────
    def cz_live_variant(self):
        L = self.cz_live
        return next((v for v in self.cz.variants if v["id"] == L.get("variant")), None) if L else None

    def cz_live_load(self, day):
        """오늘 실전 신호 낸 종목 (재시작해도 같은 종목 다시 안 사고, 청산 추적 이어감)"""
        self.cz_lv_day, self.cz_lv, self.cz_zone_seen = str(day), {}, set()
        try:
            with open(self.cz_live_file, encoding="utf-8") as f:
                d = json.load(f) or {}
        except (OSError, ValueError):
            return
        if d.get("day") == str(day):
            self.cz_lv = d.get("pos") or {}
            self.cz_zone_seen = set(d.get("zone") or [])

    def cz_live_save(self):
        if self.check:
            return
        os.makedirs(os.path.dirname(self.cz_live_file), exist_ok=True)
        tmp = self.cz_live_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(day=self.cz_lv_day, pos=self.cz_lv, zone=sorted(self.cz_zone_seen)), f, ensure_ascii=False)
        os.replace(tmp, self.cz_live_file)

    def notice(self, src, kind, tk, text, now):
        """🔴 실전 텔레그램 알림 (감시·매수 대기) -> 신호 파일 strategy=NOTICE, bot.py 가 보냄 (받는 전략만)"""
        self.log(f"🔴 [알림] {text.splitlines()[0]}")
        self.queue_write(dict(strategy="NOTICE", src=src, kind=kind, tk=tk, t_detect=iso(now), text=text))

    def cz_zone_state(self, tk, post):
        """(지지 저점 L, 반값 M, 깨진 이유) - 고점 뒤 3분봉 전체로 (모의·백테스트와 같은 Zone)"""
        m, P = self.cz.mem[tk], self.cz.P
        if post is None or not len(post):
            return None, CV.half(m["info"], P), None
        z = CV.run_zone(CV.arrays(post), m["info"], P)
        return z.L, z.M, z.dead

    def cz_buy_hours(self, W):
        """실전 버전 새 매수 시간 (12/16~ 기본 3시간 = 뉴욕 13:00 마감)"""
        return f"한국 {W['buy_start'].tz_convert(KST_S):%H:%M}~{self.cz.v_end(self.cz_live_variant(), W).tz_convert(KST_S):%H:%M}"

    def cz_watch_notice(self, now, W):
        """👀 장 전 한 번: 오늘 C자리 감시 목록 (어제 급등 · 반값 · 지금 매집 구간인지). 이미 구간 안인 종목은 ⏳ 알림 안 함"""
        cz, P = self.cz, self.cz.P
        R = CV.pre_cfg(P)
        if not cz.mem:
            return self.notice("CZ", "watch", "-", f"👀 🎯 C자리 오늘 감시 없음\n어제 +{P['surge_min_pct']:g}% 넘게 급등한 종목 중 "
                                                   f"조건 (${P['min_price']:g} 이상 · 거래대금 ${P['surge_min_dollar'] / 1e6:g}M) 맞는 게 없어요"
                                                   + (f"\n오늘 프리장 +{R['surge_min_pct']:g}% 급등도 없어요" if R["enabled"] else ""), now)
        rows, alive = [], 0
        for tk, m in sorted(cz.mem.items(), key=lambda a: (a[1].get("src") == "pre", -a[1]["dollar"])):
            L, M, dead = self.cz_zone_state(tk, m["post_d"])
            if dead:
                st = f"감시 끝 ({dead.split(' (')[0]})"
            elif L is not None and L <= M:
                st, alive = f"이미 매집 구간 (지지 {money(L)})", alive + 1
                self.cz_zone_seen.add(tk)
            else:
                st, alive = "아직 반값 위", alive + 1
            paper = m.get("src") == "pre" and not R["live"]
            rows.append(f"• <b>{tk}</b> {cz.surge_word(m)} +{m['chg']:.0f}% · 반값 {money(M)} · {st}" + (" · 모의만" if paper else ""))
        self.cz_live_save()
        src = (f"어제 +{P['surge_min_pct']:g}% 급등" + (f" · 오늘 프리장 +{R['surge_min_pct']:g}% 급등" if cz.n_pre() else ""))
        pre_line = ""
        if cz.n_pre():
            if not R["live"]:
                pre_line = "\n프리장 급등 종목은 실전 매수 꺼둠 (백테스트 손해) - 알림·모의만"
            elif not self.cz_base():
                pre_line = f"\n프리장 급등 종목은 {self.cz_pre_wait(W)} (프리장 거래량을 몰라 정규장 봉으로 비교)"
        self.notice("CZ", "watch", ",".join(cz.mem), f"👀 🎯 C자리 오늘 감시 {alive}종목 ({src})\n"
                    + "\n".join(rows) + f"\n{self.cz_rule_line()} ({self.cz_buy_hours(W)})"
                    + pre_line, now)

    def cz_live_pv(self):
        v = self.cz_live_variant()
        return self.cz.pv(v) if v else self.cz.P

    def cz_base(self):
        """실전 버전이 12/16 매집 진입인가"""
        return self.cz_live_pv().get("entry") == "base"

    def cz_rule_line(self):
        """알림에 쓰는 실전 매수 조건 한 줄"""
        P = self.cz_live_pv()
        if self.cz_base():
            near = P.get("base_near_pct")
            return (f"반값 아래 지지 {float(P.get('base_hold_min', 30)):g}분 버티고 "
                    + (f"지지 +{float(near):g}% 안에서 " if near is not None else "") + ("양봉이면 " if P.get("base_green", True) else "")
                    + f"매수 · 손절 지지 -{P['sl_buffer_pct']:g}%")
        return f"반값 아래에서 거래량 {P['vol_mult']:g}배 양봉 나오면 매수"

    def cz_pre_wait(self, W):
        """프리장 급등 종목 첫 매수 가능 시각: 거래량 평균 낼 정규장 봉 (vol_avg_bars) 이 다 쌓인 봉이 끝날 때 (매집 진입은 개장부터)"""
        P = self.cz.P
        if self.cz_base():
            return f"한국 {W['buy_start'].tz_convert(KST_S):%H:%M} 부터"
        t = W["open"] + pd.Timedelta(minutes=(int(P["vol_avg_bars"]) + 1) * P["bar_min"])
        return f"한국 {t.tz_convert(KST_S):%H:%M} 부터"

    def cz_zone_notice(self, tk, post, now, W):
        """⏳ 오늘 3분봉으로 반값 아래에 처음 들어온 종목 (패턴 살아 있음) - 종목당 하루 1번"""
        if tk in self.cz_zone_seen:
            return
        L, M, dead = self.cz_zone_state(tk, post)
        if dead or L is None or L > M:
            return
        self.cz_zone_seen.add(tk)
        self.cz_live_save()
        lv = self.cz_live_variant()
        end = self.cz.v_end(lv, W)
        if now > end:                                                       # 12/16~ 실전 새 매수 마감 (뉴욕 13:00) 지남 -> 알림 안 함
            return
        till = f" · 한국 {end.tz_convert(KST_S):%H:%M} 까지" if lv and lv.get("buy_end_et") else ""
        m, P = self.cz.mem[tk], self.cz.P
        pre = m.get("src") == "pre"
        live = not pre or CV.pre_cfg(P)["live"]
        head = (f"⏳ 🎯 C자리 매집 구간 · <b>{tk}</b> {money(float(post['Close'].iat[-1]))}\n"
                f"{self.cz.surge_word(m)} +{m['chg']:.0f}% 급등의 반값 {money(M)} 아래로 내려옴 · 지지 {money(L)}\n")
        if self.cz_base():
            LP = self.cz_live_pv()
            near = LP.get("base_near_pct")
            body = (f"지지 안 깨고 {float(LP.get('base_hold_min', 30)):g}분 버티고 "
                    + (f"{money(L * (1 + float(near) / 100))} (지지 +{float(near):g}%) 아래에서 " if near is not None else "")
                    + ("양봉이면 " if LP.get("base_green", True) else "")
                    + (f"매수 · 손절 지지 -{P['sl_buffer_pct']:g}% · 2차 상승까지 기다림" if live else "모의 매수만 (프리장 급등은 실전 매수 꺼둠)"))
        else:
            body = (f"지지 안 깨고 {m['info']['Ts']:.0f}분 넘게 버틴 뒤 거래량 {P['vol_mult']:g}배 양봉 나오면 "
                    + (f"매수 (손절 지지 -{P['sl_buffer_pct']:g}%" + (f" · {self.cz_pre_wait(W)}" if pre else "") + till + ")"
                       if live else "모의 매수만 (프리장 급등은 실전 매수 꺼둠)"))
        self.notice("CZ", "zone", tk, head + body, now)

    def cz_live_signal(self, tk, f, px, src, now):
        """실전 버전 (cz.live.variant) 이 사는 봉 -> strategy=CZ 한 줄 (종목당 하루 한 번). 손절은 monitor.py 가 실제 체결가로
        max(지지 L -1%, 체결가 -10%) 다시 계산 (plan). 청산 판단 (+10% 뒤 음봉 · 3시간) 은 cz_live_track"""
        if tk in self.cz_lv:
            return None
        L, P, v = self.cz_live, self.cz.P, self.cz_live_variant()
        if f.get("pre") and not CV.pre_cfg(P)["live"]:
            self.log(f"🔴 [실전 C자리] {tk} 프리장 급등 신호 - 실전 꺼짐 (cz.pre.live), 모의만")
            return None
        lim = float(v.get("arm_within_min") or 0)
        arm, need, tp = self.cz.arm_of(v), self.cz.need_pct(v), self.cz.fixed_tp(v)     # 12/24~ 버전별 (+20 고정 익절)
        SL = round_near(CV.stop_of(px, f["L"], P))
        plan = dict(kind="cz", L=f["L"], sl_buffer_pct=P["sl_buffer_pct"], max_risk_pct=P["max_risk_pct"],
                    arm_pct=arm, arm_within_min=lim, need_pct=need, bar_min=P["bar_min"])
        if tp:                                                          # monitor.py 가 체결가 +20% 익절 조건주문
            plan.update(exit="tp", tp_pct=arm)
        rec = dict(strategy=L.get("strategy", "CZ"), tk=tk, px=round(px, 6), px_src=src, title=L.get("name") or self.cz.title,
                   t_detect=iso(now), bar=f["bar"], key=f"{tk}|{f['bar']}", L=f["L"], SL=SL, M=f["M"], S=f["S"], H=f["H"],
                   chg_d=f["chg_d"], surge="pre" if f.get("pre") else "prev", volx=f["volx"], ratio=f["ratio"], Ta=f["Ta"], variant=v["id"],
                   entry=f.get("entry") or "vol", near=f.get("near"), plan=plan, block=None)
        self.cz_lv[tk] = dict(t_in=iso(now), px=px, arm=round_near(px * (1 + arm / 100)), tp=tp,
                              need=round_near(px * (1 + need / 100)), lim=lim, need_pct=need,
                              arm_by=iso(now + pd.Timedelta(minutes=lim)) if lim else None,
                              reached=False, armed=False, t_arm=None, done=None)
        how = "익절 (토스 조건주문)" if tp else "뒤 3분봉 음봉"
        self.log(f"🔴 [실전 C자리] {tk} 신호 → 봇 ({src} {money(px)}, {v['name']}, 손절 {money(SL)} · +{arm:g}% "
                 f"{money(self.cz_lv[tk]['arm'])} {how}" + (f" · {lim / 60:g}시간" if lim else "") + ")")
        self.queue_write(rec)
        self.cz_live_save()
        return rec

    def cz_live_exit(self, tk, x, kind, why, now):
        x["done"] = kind
        self.log(f"🔴 [실전 C자리] {tk} 청산 요청 → 봇 ({why})")
        self.queue_write(dict(strategy="CZ_EXIT", tk=tk, kind=kind, why=why, t_detect=iso(now), t_in=x["t_in"]))

    def cz_live_track(self, now, one_min, bars3, t_bar):
        """3분봉 마감마다 실전 C자리 청산 판단 (모의 CZPaper 와 같은 순서). 진입한 분 다음 1분봉부터 고가로 +10% 닿음 확인
        (3시간 버전: 마감 시각 뒤 봉은 안 셈) -> 마감까지 못 닿았으면 cz_time / 닿은 봉부터 3분봉 음봉이면 cz_red.
        손절·장 마감 청산은 monitor.py (토스 조건주문·시각). 실제 포지션이 없으면 (손절됨·안 삼) bot.py 가 요청을 무시"""
        P, bm = self.cz.P, f"{self.cz.P['bar_min']}min"
        changed = False
        for tk, x in self.cz_lv.items():
            if x.get("done"):
                continue
            b1 = one_min.get(tk)
            if b1 is not None and len(b1):
                t0 = pd.Timestamp(x["t_in"]).tz_convert(FC.ET_S).floor("min")
                for t, b in b1[b1.index > t0].iterrows():
                    if x.get("arm_by") and not x["reached"] and t >= pd.Timestamp(x["arm_by"]):
                        break
                    if not x["reached"] and b["High"] >= x["need"]:
                        x["reached"], changed = True, True
                    if not x.get("tp") and not x["armed"] and b["High"] >= x["arm"]:    # 고정 익절은 음봉 청산 없음
                        x["armed"], x["t_arm"], changed = True, iso(t), True
                        self.log(f"🔴 [실전 C자리] {tk} +{P['arm_pct']:g}% 닿음 (뉴욕 {t:%H:%M} 고가 {money(b['High'])}) - 3분봉 첫 음봉에 청산 요청")
            if x.get("arm_by") and not x["reached"] and now >= pd.Timestamp(x["arm_by"]):
                self.cz_live_exit(tk, x, "cz_time", f"{x['lim'] / 60:g}시간 안에 +{x['need_pct']:g}% 못 감", now)
                changed = True
                continue
            b = bars3.get(tk)
            if x.get("tp") or not x["armed"] or b is None or t_bar not in b.index or t_bar < pd.Timestamp(x["t_arm"]).tz_convert(FC.ET_S).floor(bm):
                continue
            B = CV.arrays(b[b.index <= t_bar])
            if CV.reversal(P["exit"], len(B["t"]) - 1, B, CV.ema_of(B["c"], int(P["ema_len"]))):
                self.cz_live_exit(tk, x, "cz_red", f"+{P['arm_pct']:g}% 뒤 3분봉 음봉 (뉴욕 {t_bar:%H:%M})", now)
                changed = True
        if changed:
            self.cz_live_save()

    # ───────── 1분봉 마감 ─────────
    def papers(self):
        return [self.paper] + ([self.go] if self.go else []) + ([self.rt] if self.rt else []) + ([self.cz] if self.cz else [])

    # ───────── ⚡ 실시간돌파매매 (12/12~) ─────────
    def rt_scan(self, now, W):
        """야후 '+10% 이상' 검색 (한 번, 0.3초) -> 감시 (rt_core.scan_filter)"""
        pb = _pb()
        yf = pb._yf()
        R = self.rt.R
        q = yf.EquityQuery("and", [yf.EquityQuery("gte", ["percentchange", R["chg_min_pct"]]),
                                   yf.EquityQuery("is-in", ["exchange", *pb.EXCHANGES])])
        quotes = yf.screen(q, sortField="percentchange", sortAsc=False, size=250).get("quotes", [])
        got = RC.scan_filter(quotes, self.uni, W["open"].date(), R, pb.epoch_date)
        new = [s for s in got if s not in self.rt_watch]
        for s, x in got.items():
            self.rt_watch[s] = x
        if new:
            self.log(f"[{self.rt.title}] 감시 추가 {len(new)}종목: " + ", ".join(f"{s} +{got[s]['chg']:.0f}%" for s in new[:15])
                     + (" …" if len(new) > 15 else "") + f" | 감시 {len(self.rt_watch)}종목")
        return new

    def rt_arm_update(self, bars_by):
        """1분봉 마감마다: 감시 종목 당일 고가가 2봉 이상 전이면 돌파 준비 (기준가), 아니면 해제"""
        for tk in self.rt_watch:
            lv = RC.arm_level(bars_by.get(tk), self.rt.R)
            key = f"{tk}|{lv['t_hod']:%H:%M}" if lv else None
            if lv and key not in self.rt_fired:
                self.rt_arm[tk] = dict(lv, key=key)
            else:
                self.rt_arm.pop(tk, None)

    def rt_quotes(self, tks):
        """토스 여러 종목 현재가 한 번에 {종목: (가격, 시세 시각)}. 안 되면 빈 dict (1분에 한 번만 로그)"""
        if not tks or not self.toss.available():
            return {}
        try:
            return self.toss.prices(sorted(tks))
        except Exception as e:
            if time.time() - self.rt_err_t > 60:
                self.rt_err_t = time.time()
                self.log(f"[{self.rt.title}] 토스 현재가 실패: {type(e).__name__}: {e}")
            return {}

    def rt_hot(self, now, W):
        """2초마다: 토스 현재가 (돌파 준비 · 체결 대기 · 가상 보유 종목 한 번에) -> 보유 청산 확인 -> 딜레이 지난 대기 체결 -> 새 돌파"""
        rt, R = self.rt, self.rt.R
        tks = set(self.rt_arm) | {x["tk"] for x in self.rt_pend} | {p["tk"] for p in rt.open}
        if not tks:
            return
        q = self.rt_quotes(tks)
        if not q:
            return
        now_s = pd.Timestamp(now).timestamp()
        age = lambda tk: round(now_s - q[tk][1], 1) if q[tk][1] else None
        if rt.open:
            rt.tick(now, W, lambda ts, W: {tk: (q[tk][0], "토스") for tk in ts if tk in q}, force=True)
        for x in [x for x in self.rt_pend if now >= x["due"]]:           # 딜레이 지남 -> 그때 토스 현재가로 가상 체결
            if x["tk"] not in q:
                continue
            self.rt_pend.remove(x)
            if now >= W["flat"]:
                continue
            sig = dict(x, px=q[x["tk"]][0], fill_age_s=age(x["tk"]))
            rt.on_signal(sig, now, "토스")
        if not (W["buy_start"] <= now <= W["buy_end"]):
            return
        for tk, a in list(self.rt_arm.items()):
            if tk not in q:
                continue
            px = q[tk][0]
            hit = RC.breakout(px, a["level"], R)
            if not hit:
                continue
            self.rt_arm.pop(tk)
            self.rt_fired.add(a["key"])
            w = self.rt_watch.get(tk) or {}
            chg = (px / w["pc"] - 1) * 100 if w.get("pc") else None
            ag = age(tk)
            if chg is not None and chg < R["chg_min_pct"]:
                self.log(f"[{rt.title}] {tk} 기준가 {money(a['level'])} 돌파 {money(px)} - 전일 대비 +{chg:.1f}% (+{R['chg_min_pct']:g}% 이상만)")
                continue
            if ag is not None and ag > R["max_quote_age_sec"]:
                self.log(f"[{rt.title}] {tk} 돌파 {money(px)} - 토스 시세가 {ag:.0f}초 전 것이라 안 삼")
                continue
            if hit == "chase":
                rt.chased += 1
                self.log(f"[{rt.title}] {tk} 기준가 {money(a['level'])} → {money(px)} ({(px / a['level'] - 1) * 100:+.1f}%) - "
                         f"+{R['max_chase_pct']:g}% 넘게 뛰어 " + ("알림 안 함" if rt.signal_only else "추격 안 함"))
                continue
            if rt.signal_only:                                              # 신호만: 알림 + 기록, 가상 체결 없음
                rt.alert(dict(tk=tk, key=a["key"], level=a["level"], t_hod=a["t_hod"], sig_px=px, age_s=ag, chg=chg,
                              dollar_m=w.get("dollar_m")), now)
                continue
            due = now + pd.Timedelta(seconds=float(R["entry_delay_sec"]))
            self.rt_pend.append(dict(tk=tk, key=a["key"], level=a["level"], t_hod=a["t_hod"], sig_px=px, t_sig=now, due=due,
                                     age_s=ag, chg=chg, dollar_m=w.get("dollar_m")))
            self.log(f"⚡ [{rt.title}] {tk} 돌파 {money(a['level'])} → {money(px)} (토스 시세 {ag}초 전) · "
                     f"{R['entry_delay_sec']:g}초 뒤 그 가격으로 가상 체결")

    # ───────── 🎯 C자리 V1.0 ─────────
    def cz_screen(self, day):
        """야후 '+30% 이상' 검색 한 번 -> 그 날 급등 (장 전이면 전날 장, 마감 무렵이면 오늘)"""
        pb, P = _pb(), self.cz.P
        yf = pb._yf()
        q = yf.EquityQuery("and", [yf.EquityQuery("gte", ["percentchange", P["surge_min_pct"]]),
                                   yf.EquityQuery("is-in", ["exchange", *pb.EXCHANGES])])
        quotes = yf.screen(q, sortField="percentchange", sortAsc=False, size=250).get("quotes", [])
        return CV.memory_from_quotes(quotes, self.uni, day, P, pb.epoch_date)

    def cz_prepare(self, now, W):
        """하루 한 번: 전날 +30% 급등 기억 (장 전 야후 검색 > 기억 파일 > 일봉) + 급등일 1분봉으로 급등폭·시간·고점 뒤 3분봉"""
        cz, P = self.cz, self.cz.P
        if self.cz_live:
            self.cz_live_load(W["open"].date())
        D = CV.prev_trading_day(W["open"].date(), lambda d: FC.market_hours(d, self.c))
        mem, src = None, ""
        if now < W["open"]:
            try:
                mem, src = self.cz_screen(D), "장 전 야후 검색"
                cz.save_memory(D, mem)
            except Exception as e:
                self.log(f"[{cz.title}] 장 전 검색 실패 ({type(e).__name__}: {e}) - 기억 파일로")
        if mem is None:
            mem, src = cz.load_memory(D), "기억 파일"
        if mem is None:
            daily = _pb().download(sorted(self.uni), chunk=100, period="5d", interval="1d")
            mem, src = CV.memory_from_daily(daily, D, P), "일봉"
            cz.save_memory(D, mem)
        W_d = day_windows(D, self.c)
        data = _pb().download(sorted(mem), period="5d", interval="1m", prepost=False) if mem else {}
        cz.mem, cz.mem_day, cz.mem_src = {}, str(D), src
        for tk, x in mem.items():
            d1 = FC.regular_1m(data.get(tk), W_d)
            if d1.empty:
                self.log(f"[{cz.title}] {tk} 급등일 1분봉 없음 - 감시 안 함")
                continue
            if abs(float(d1["Close"].iat[-1]) / x["close"] - 1) > 0.10:
                self.log(f"[{cz.title}] {tk} 종가 {money(x['close'])} 와 1분봉 마지막 {money(d1['Close'].iat[-1])} "
                         f"({clk(d1.index[-1])}) 이 10% 넘게 다름 (분할 또는 1분봉 빠짐 - 급등 고점 모름) - 감시 안 함 (백테스트와 같음)")
                continue
            info = CV.surge_info(d1, x["pc"], W_d)
            cz.mem[tk] = dict(info=info, post_d=CV.post_peak_bars(d1, info, P), chg=x["chg"], dollar=x["dollar"])
        self.log(f"[{cz.title}] {D} +{P['surge_min_pct']:g}% 급등 {len(mem)}종목 ({src}) -> 오늘 감시 {len(cz.mem)}종목: "
                 + ", ".join(f"{tk} +{m['chg']:.0f}%" for tk, m in cz.mem.items()))
        if CV.pre_cfg(P)["enabled"]:
            try:
                self.cz_pre_add(now, W)
            except Exception as e:
                self.log(f"[{cz.title}] 프리장 급등 찾기 오류 ({type(e).__name__}: {e}) - 어제 급등만 감시")
        if now < W["open"]:                                                 # 재시작 때는 다시 안 보냄
            cz.send(cz.watch_text())
            if self.cz_live:                                                # 🔴 실전 텔레그램 감시 목록 (12/12 밤~)
                try:
                    self.cz_watch_notice(now, W)
                except Exception as e:
                    self.log(f"🔴 [실전 C자리] 감시 목록 알림 오류: {type(e).__name__}: {e}")

    def cz_pre_quotes(self, W):
        """프리장 급등 후보 {종목: 전날 종가} - 야후 전 종목 시세 (약 20초). 장 전: 프리장 현재가 >= 전날 종가 +prefilter_pct %
        (프리장 고가는 시세에 없어서 1분봉으로 다시 확인). 장 중 (재시작): 오늘 시가·프리장 가격 +prefilter_pct % 또는 오늘 고가 +15%"""
        pb, R = _pb(), CV.pre_cfg(self.cz.P)
        quotes, _ = pb.screen_all()
        T = W["open"].date()
        D = CV.prev_trading_day(T, lambda d: FC.market_hours(d, self.c))
        g = 1 + R["prefilter_pct"] / 100
        out = {}
        for x in quotes:
            s = x.get("symbol")
            if s not in self.uni:
                continue
            d = pb.epoch_date(x.get("regularMarketTime"))
            pre_px = x.get("preMarketPrice") or 0
            if d == T:                                                      # 오늘 장 열림: 전날 종가 = previousClose
                pc = x.get("regularMarketPreviousClose") or 0
                ok = pc > 0 and (max(x.get("regularMarketOpen") or 0, pre_px) >= pc * g or (x.get("regularMarketDayHigh") or 0) >= pc * 1.15)
            elif d == D:                                                    # 장 전: 마지막 정규장 = 전날 -> 그 값이 전날 종가
                pc = x.get("regularMarketPrice") or 0
                ok = pc > 0 and pre_px >= pc * g
            else:
                continue
            if ok:
                out[s] = float(pc)
        return out

    def cz_pre_add(self, now, W):
        """🎯 프리장 급등 (12/13~): 오늘 프리장 고가가 전날 종가 +surge_min_pct % 이상인 종목도 감시에 추가 (어제 급등 종목은 그대로).
        장 전 = 전 종목 시세로 후보 -> 프리장 포함 1분봉으로 고가 확인 -> 기억 파일 '날짜 pre' (재시작하면 그 종목만 다시 계산)"""
        cz, P = self.cz, self.cz.P
        R = CV.pre_cfg(P)
        T = W["open"].date()
        key = f"{T} pre"
        saved = cz.load_memory(key) if now >= W["open"] else None
        if saved is not None:
            cands, src = {tk: float(x["pc"]) for tk, x in saved.items()}, "기억 파일"
        else:
            cands, src = self.cz_pre_quotes(W), ("장 전 전 종목 시세" if now < W["open"] else "장 중 전 종목 시세")
        cands = {tk: pc for tk, pc in cands.items() if tk not in cz.mem}
        data = _pb().download(sorted(cands), chunk=50, period="5d", interval="1m", prepost=True) if cands else {}
        got = {}
        for tk, pc in cands.items():
            pre = CV.premarket_1m(data.get(tk), W)
            info = CV.pre_surge_info(pre, pc, W, R["surge_min_pct"])
            if info is None or info["H"] < P["min_price"]:
                continue
            chg = round((info["H"] / pc - 1) * 100, 1)
            got[tk] = dict(pc=pc, chg=chg)
            cz.mem[tk] = dict(info=info, post_d=CV.pre_post_bars(pre, info, P), chg=chg, dollar=0.0, src="pre")
        if saved is None:
            cz.save_memory(key, got)
        self.log(f"[{cz.title}] 오늘 프리장 +{R['surge_min_pct']:g}% 급등 {len(got)}종목 ({src}, 후보 {len(cands)}) "
                 f"-> 감시 추가{' (실전도)' if R['live'] else ' (모의만)'}: " + ", ".join(f"{tk} +{x['chg']:.0f}%" for tk, x in got.items()))

    def cz_step(self, now, W):
        """3분봉 마감마다 (bar_grace 초 뒤): 감시 종목 오늘 1분봉 -> 3분봉 -> 보유 청산 (음봉) -> 신호면 가상 매수"""
        cz, P = self.cz, self.cz.P
        bm = pd.Timedelta(minutes=P["bar_min"])
        grace = pd.Timedelta(seconds=float(self.c.get("bar_grace_sec", 6)))
        t_bar = (now - grace).floor(f"{P['bar_min']}min") - bm                 # 방금 끝난 봉 시작 시각
        if t_bar < W["open"] or t_bar == self.cz_last_bar or not cz.mem:
            return
        self.cz_last_bar = t_bar
        tks = sorted(cz.mem)
        data = _pb().download(tks, period="1d", interval="1m", prepost=False)
        bars3, one_min = {}, {}
        for tk in tks:
            one_min[tk] = before(FC.regular_1m(data.get(tk), W), t_bar + bm)
            bt = CV.to_bars(one_min[tk], P["bar_min"])
            bars3[tk] = pd.concat([cz.mem[tk]["post_d"], bt]) if len(bt) else cz.mem[tk]["post_d"]
        if self.cz_lv:
            try:
                self.cz_live_track(now, one_min, bars3, t_bar)
            except Exception as e:
                self.log(f"🔴 [실전 C자리] 청산 추적 오류: {type(e).__name__}: {e}")
                traceback.print_exc()
        cz.bar_exit(now, bars3, t_bar, self.quote, W)
        if now >= W["flat"]:
            return
        lv = self.cz_live_variant()
        for tk in tks:
            if self.cz_live:                                                # ⏳ 오늘 처음 반값 아래 (🔴 알림, 종목당 1번)
                try:
                    self.cz_zone_notice(tk, bars3[tk], now, W)
                except Exception as e:
                    self.log(f"🔴 [실전 C자리] {tk} 매집 구간 알림 오류: {type(e).__name__}: {e}")
            hits = cz.check_bar(tk, bars3[tk], W, t_bar)
            if hits:
                q = self.quote([tk], W)
                if tk not in q:
                    self.log(f"[{cz.title}] {tk} 신호 - 현재가 없음, 안 삼")
                    continue
                f = next((f for v, f in hits if lv and v["id"] == lv["id"]), None)
                if f is not None:                                           # 실전 먼저 (모의 알림·기록보다 빨리 봇에 전달)
                    try:
                        self.cz_live_signal(tk, f, q[tk][0], q[tk][1], now)
                    except Exception as e:
                        self.log(f"🔴 [실전 C자리] {tk} 신호 기록 오류: {type(e).__name__}: {e}")
                        traceback.print_exc()
                cz.buy(tk, hits, q[tk][0], q[tk][1], now)

    def go_time(self, W):
        return W["open"].normalize() + pd.Timedelta(minutes=VC._hm(self.go.G["check_et"]))

    def go_check(self, now, W):
        """B: 10:00 봉 시작 직후 감시 종목 (갭 +10%) 의 09:30~09:59 1분봉 + 프리마켓 고가 -> 5개 체크 만점이면 가상 매수 (거래대금 큰 순서)"""
        G, tks = self.go.G, sorted(self.cands)
        if not tks:
            self.go.note = "10시 점검: 갭 +10% 감시 종목 없음"
            self.log(f"[{self.go.title}] {self.go.note}")
            return
        data = _pb().download(tks, chunk=50, period="1d", interval="1m", prepost=True)
        cur = now.floor("min")
        cnt, hits, lines = collections.Counter(), [], []
        for tk in tks:
            bars, pmh = GC.split_pre(data.get(tk), W)
            s = GC.score(before(bars, cur), pmh, G, W)
            why = GC.passes(s, self.cands[tk]["gap"], G)
            if s:
                cnt[s["score"]] += 1
                lines.append(f"{tk} {s['score']}점")
            if why is None:
                hits.append((tk, s))
        self.go.note = (f"10시 점검: 감시 {len(tks)}종목 · " + " ".join(f"{k}점 {cnt[k]}" for k in range(5, -1, -1) if cnt[k])
                        + f" · 매수 조건 맞음 {len(hits)}")
        self.log(f"[{self.go.title}] {self.go.note} | " + ", ".join(lines[:40]))
        if not hits:
            return
        hits.sort(key=lambda x: -x[1]["dollar_m"])
        px = self.quote([tk for tk, _ in hits], W)
        for tk, s in hits:
            if tk not in px:
                self.log(f"{tk} 가는 차트 - 현재가 없음, 안 삼")
                continue
            p, src = px[tk]
            self.go.on_signal(dict(s, tk=tk, key=f"{tk}|GO", px=p, gap=self.cands[tk]["gap"]), now, src)

    def go_step(self, now, W):
        """B: 10:00 봉 시작 뒤 첫 1분봉 처리 때 한 번. 90초 넘게 늦으면 (재시작 등) 안 삼"""
        if not self.go or self.go_done or now < self.go_time(W):
            return
        self.go_done = True
        if now - self.go_time(W) > pd.Timedelta(seconds=float(self.c.get("fresh_sec", 90))):
            self.go.note = f"10시 점검 못 함 (뉴욕 {now.tz_convert(FC.ET_S):%H:%M} 에 시작 - 늦어서 안 삼)"
            self.log(f"[{self.go.title}] {self.go.note}")
            return
        try:
            self.go_check(now, W)
        except Exception as e:
            self.log(f"가는 차트 10시 점검 오류: {type(e).__name__}: {e}")
            traceback.print_exc()

    def minute(self, now, W):
        """감시 종목 + 가상 보유 종목 1분봉 -> 방금 끝난 봉 신호면 가상 매수, 보유 종목은 봉 고가·저가로 청산 확인"""
        held = {p["tk"] for x in self.papers() for p in x.open}
        live_buy = now <= W["buy_end"] + pd.Timedelta(minutes=2)
        tks = sorted(set(self.cands if live_buy else []) | set(self.rt_watch if (self.rt and live_buy) else []) | held)
        if not tks:
            self.go_step(now, W)
            return
        t0 = time.time()
        data = _pb().download(tks, chunk=50, period="1d", interval="1m", prepost=False)
        cur = now.floor("min")
        fresh = pd.Timedelta(seconds=float(self.c.get("fresh_sec", 90)))
        bars_by, buys, late = {}, [], collections.Counter()
        for tk in tks:
            bars = before(FC.regular_1m(data.get(tk), W), cur)        # 끝난 봉만 (진행 중인 봉 제외)
            bars_by[tk] = bars
            if tk not in self.cands or bars.empty:
                continue
            D = VC.day_arrays(bars)
            last = self.seen.get(tk)
            for i in range(D["n"]):
                if last is not None and D["t"][i] <= last:
                    continue
                s = VC.signal_at(D, i, self.P, self.kmin)
                if not s:
                    continue
                key = f"{tk}|{D['t'][i]:%H:%M}"
                if key in self.fired:
                    continue
                self.fired.add(key)
                if D["t"][i] > W["buy_end"]:
                    continue
                if D["t"][i] + FC.MIN < now - fresh:
                    late[tk] += 1
                    continue
                buys.append((tk, s, key))
            self.seen[tk] = D["t"][-1]
        if late:
            self.log("지나간 봉 신호 (늦게 봐서 안 삼): " + ", ".join(f"{tk} {n}건" for tk, n in late.items()))
        if self.rt:
            self.rt_arm_update(bars_by)
        for x in self.papers():
            if x.open:
                x.bar_check(now, bars_by)
        self.go_step(now, W)
        if buys and now < W["flat"]:
            px = self.quote([tk for tk, _, _ in buys], W)
            sigs = [(dict(s, tk=tk, key=key, px=px[tk][0], gap=self.cands[tk]["gap"]), px[tk][1]) for tk, s, key in buys if tk in px]
            for tk in [tk for tk, _, _ in buys if tk not in px]:
                self.log(f"{tk} 신호 - 현재가 없음, 안 삼")
            for sig, src in sigs:                                       # 실전 먼저 (모의 알림·기록보다 빨리 봇에 전달)
                try:
                    self.live_signal(sig, now, src)
                except Exception as e:
                    self.log(f"[실전] {sig['tk']} 신호 기록 오류: {type(e).__name__}: {e}")
                    traceback.print_exc()
            if self.paper.open:                                         # 이번 분에 끝난 것 먼저 정리 (빈자리·연패 판단이 백테스트와 같게)
                self.paper.tick(now, W, self.quote, force=True)
            for sig, src in sigs:
                self.paper.on_signal(sig, now, src)
        dt = time.time() - t0
        if dt > 20:
            self.log(f"1분봉 처리 {dt:.0f}초 ({len(tks)}종목) - 느림")

    # ───────── 실행 ─────────
    def run(self):
        from scanner import load_universe
        cfg = self.c
        now = now_et()
        d = now.date()
        os.makedirs(FC.LOGS, exist_ok=True)
        self.logf = open(os.path.join(FC.LOGS, f"vw_live_{d:%Y%m%d}.log"), "a", encoding="utf-8")
        W = day_windows(d, cfg)
        if W is None:
            self.log(f"{d} 미국 휴장일 - 종료")
            return
        for x in self.papers():
            x.start_day(d)
        self.fired |= self.paper.fired()
        if self.go and self.go.signals:                                     # 재시작: 오늘 10시 점검은 이미 함
            self.go_done = True
        if self.rt:
            self.rt_fired |= self.rt.fired()
        if now >= W["flat"]:
            self.log("오늘 장이 끝났습니다 - 종료")
            for x in self.papers():
                if x.open:
                    x.day_end(now, W, self.quote)
            return
        self.uni = load_universe()
        if self.cz:
            try:
                self.cz_prepare(now, W)
            except Exception as e:
                self.log(f"{self.cz.title} 기억 준비 오류: {type(e).__name__}: {e}")
                traceback.print_exc()
        tq = "?"
        if self.toss.enabled:
            try:
                tq = f"OK (SPY ${self.toss.price('SPY'):.2f})"
            except Exception as e:
                tq = f"실패 → 야후 사용 ({type(e).__name__}: {e})"
        P, A = self.P, self.paper.A
        self.log(f"모의 시작 (주문 없음) | {self.paper.title}: 신호 봉 {clk(W['buy_start'])}~{clk(W['buy_end'])} · 정리 {clk(W['flat'])} · "
                 f"갭 +{P['gap_min_pct']:g}% · ${P['min_price']:g} 이상 · 거래대금 ${P['min_dollar_vol'] / 1e6:g}M · "
                 f"종가 <= VWAP - {P['sigma_k']:g}σ · 양봉 · 버전 {self.paper.describe()} | "
                 + (f"{self.go.title}: {clk(self.go_time(W))} 5개 체크 {self.go.G['score_min']}점 이상 · 버전 {self.go.describe()} | "
                    if self.go else "")
                 + (f"{self.rt.title}: {self.rt.R['scan_sec']:g}초마다 +{self.rt.R['chg_min_pct']:g}% 검색 · 당일 고가 "
                    f"{self.rt.R['base_bars']}봉 쉬고 돌파 (토스 {self.rt.R['poll_sec']:g}초, 추격 +{self.rt.R['max_chase_pct']:g}%까지) · "
                    + ("" if self.rt.signal_only else f"{self.rt.R['entry_delay_sec']:g}초 딜레이 체결 · ")
                    + f"{self.rt.describe()} | " if self.rt else "")
                 + (f"{self.cz.title}: 어제 +{self.cz.P['surge_min_pct']:g}% 급등 {len(self.cz.mem) - self.cz.n_pre()}종목"
                    f"{self.cz.pre_head()} 3분봉 감시 · "
                    f"{self.cz.describe()} | " if self.cz else "") +
                 f"계좌 (전략마다 따로) 동시 {A['max_positions']} · "
                 f"종목당 {A['max_entries_per_ticker']}번 · -{A['day_stop_pct']:g}% · {A['loss_streak']}연패 {A['rest_min']}분 쉼 | "
                 + (f"현재가 토스 - {tq}" if self.toss.enabled else "현재가 야후 (토스 키 없음)"))
        L = self.live
        self.log(f"🔴 실전 A: {VC.sigma_of(L, P):g}σ · {self.paper.exit_text(L)} 신호를 {self.queue} 에 strategy={L.get('strategy', 'VW')} "
                 f"(주문·실전 계좌 규칙은 bot.py·monitor.py)" if L else "실전 A 신호 없음 (vw_config live 꺼짐)")
        if self.cz_live:
            v = self.cz_live_variant()
            self.log(f"🔴 실전 C자리: {v['name'] if v else '버전 없음!'} · {self.cz.exit_text(v) if v else ''} 신호를 strategy="
                     f"{self.cz_live.get('strategy', 'CZ')} 로, 청산 요청 (음봉·시간) 을 CZ_EXIT 로 {self.queue} 에"
                     + (f" | 오늘 이미 신호 낸 종목 {', '.join(self.cz_lv)}" if self.cz_lv else ""))
        start = W["open"] + pd.Timedelta(minutes=1)
        while now_et() < start:
            time.sleep(min(30, max(1, (start - now_et()).total_seconds())))
        grace = pd.Timedelta(seconds=float(cfg.get("bar_grace_sec", 6)))
        while True:
            now = now_et()
            if now >= W["flat"]:
                self.log(f"정리 시각 {clk(W['flat'])} - 가상 포지션 정리·요약 후 종료")
                if self.cz:
                    try:                                                    # 내일 C자리 감시용 (내일 장 전 검색이 안 될 때 씀)
                        mem = self.cz_screen(W["open"].date())
                        self.cz.save_memory(W["open"].date(), mem)
                        self.log(f"[{self.cz.title}] 오늘 +{self.cz.P['surge_min_pct']:g}% 급등 {len(mem)}종목 기억: {', '.join(mem)}")
                    except Exception as e:
                        self.log(f"[{self.cz.title}] 오늘 급등 기억 실패: {type(e).__name__}: {e}")
                for x in self.papers():                                     # A, B 따로 요약
                    try:
                        x.day_end(now, W, self.quote)
                    except Exception as e:
                        self.log(f"{x.title} 장 마감 정리 오류: {type(e).__name__}: {e}")
                        traceback.print_exc()
                break
            steps = []
            if self.rt and now <= W["buy_end"] and (self.rt_next_scan is None or now >= self.rt_next_scan):
                self.rt_next_scan = now + pd.Timedelta(seconds=float(self.rt.R["scan_sec"]))
                steps.append((f"{self.rt.title} 검색", lambda: self.rt_scan(now, W)))
            if self.rt:
                steps.append((f"{self.rt.title} 현재가", lambda: self.rt_hot(now, W)))
            if self.cz and self.cz.mem:
                steps.append((f"{self.cz.title} 3분봉", lambda: self.cz_step(now, W)))
            if now <= W["buy_end"] and (self.next_scan is None or now >= self.next_scan):
                self.next_scan = now + pd.Timedelta(seconds=float(cfg.get("scan_sec", 120)))
                steps.append(("검색", lambda: self.scan(now, W)))
            m = (now - grace).floor("min")
            if m != self.last_min and now >= W["buy_start"] - pd.Timedelta(minutes=1):
                self.last_min = m
                steps.append(("1분봉", lambda: self.minute(now, W)))
            for x in self.papers():
                if x.open and x is not self.rt:                                 # ⚡ 는 rt_hot 에서 (2초, 여러 종목 한 번에)
                    steps.append((f"{x.title} 가상 청산 확인", lambda x=x: x.tick(now, W, self.quote)))
            for name, fn in steps:
                try:
                    fn()
                except Exception as e:
                    self.log(f"{name} 오류 (다음 주기에 다시): {type(e).__name__}: {e}")
                    traceback.print_exc()
            loop = min(float(cfg.get("tick_sec", 4)), float(self.rt.R["poll_sec"]) if self.rt else 99.0)
            time.sleep(max(0.5, loop - (now_et() - now).total_seconds()))

    def check_once(self):
        """최근 장(장 전이면 어제 장)으로 검색 -> 종목마다 그날 신호 (백테스트와 같은 판단). 알림·기록 없음"""
        from scanner import load_universe
        pb = _pb()
        spy = pb.download(["SPY"], period="5d", interval="1m", prepost=False).get("SPY")
        d = spy.dropna(subset=["Close"]).index[-1].tz_convert(FC.ET_S).date()
        W = day_windows(d, self.c)
        self.uni = load_universe()
        now = min(now_et(), W["flat"])
        new = self.scan(now, W)
        print(f"[점검] {d} 장 | 갭 +{self.P['gap_min_pct']:g}% 감시 후보 {len(new)}종목")
        data = pb.download(new, chunk=50, period="5d", interval="1m", prepost=False) if new else {}
        n = 0
        for tk in new:
            D = VC.day_arrays(FC.regular_1m(data.get(tk), W))
            for s in VC.scan_day(D, self.P, self.kmin):
                if s["t"] > W["buy_end"]:
                    continue
                n += 1
                f = dict(dist_sigma=s["dist_sigma"], sigma_pct=s["sigma_pct"])
                buy = [v["id"] for v in self.paper.variants if self.paper.reject(v, f) is None]
                print(f"  {s['t']:%H:%M} {tk:6s} 종가 {money(s['bar_close'])} VWAP {money(s['vwap'])} -{s['dist_sigma']:.1f}σ "
                      f"σ {s['sigma_pct']:.1f}% 거래대금 ${s['dollar_m']:.1f}M -> 버전 {buy or '없음'} (계좌 규칙 전)")
        print(f"[점검] 신호 {n}건 (실시간이었다면 위 시각 다음 분에 가상 매수)")
        if self.go and new:
            G = self.go.G
            pre = pb.download(new, chunk=50, period="5d", interval="1m", prepost=True)
            print(f"[점검] {self.go.title} - {clk(self.go_time(W))} 점수 (3점 이상만 표시)")
            hits = 0
            for tk in new:
                raw = pre.get(tk)
                if raw is not None and len(raw):
                    t = (raw.index if raw.index.tz is not None else raw.index.tz_localize("UTC")).tz_convert(FC.ET_S)
                    raw = raw[t.date == d]
                bars, pmh = GC.split_pre(raw, W)
                s = GC.score(before(bars, self.go_time(W)), pmh, G, W)
                why = GC.passes(s, self.cands[tk]["gap"], G)
                hits += why is None
                if s and s["score"] >= 3:
                    print(f"  {tk:6s} {s['score']}점 -> {'가상 매수' if why is None else why} | " + " ".join(GC.check_text(s)))
            print(f"[점검] 가는 차트 매수 조건 맞음 {hits}종목")


def main():
    cfg = VC.load_config()
    if "--check" in sys.argv:
        VWLive(cfg, check=True).check_once()
    else:
        VWLive(cfg).run()


if __name__ == "__main__":
    main()
