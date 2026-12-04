# -*- coding: utf-8 -*-
"""
cz_live.py - C자리 모의매매 (서버 cz-paper.service, 평일 뉴욕 09:22 시작 ~ 한국 05:30 전량 청산 뒤 종료). 실제 주문 없음
2026-12-04 사용자 지정: 기존 Bull Flag 연구판 모의(bf_live 안 bf_research 4버전)를 없애고 이걸로 교체.
실전(bf_live.py -> bot.py -> monitor.py)과 따로 도는 프로그램 -> 오류·지연이 실전에 영향 없음

[흐름]
  검색 (2분마다, 야후 전 종목): 장중 고가 / 저가 또는 고가 / 전일 종가 >= 1.3 보통주 -> 감시 (5분봉 5일치)
  5분봉 마감마다: 감시 종목 전부 cz_core.live_state -> 지지 확인 신호 (방금 끝난 봉) 는 바로 가상 매수,
                  224 터치·회복 준비 종목 (224선 가격) 을 기억
  4초마다: 224선 근처(+-3%) 종목만 토스 현재가 (한 번에 최대 4종목) -> 터치 (현재가 <= 224선) / 회복 (현재가 >= 224선) 이면 가상 매수
          가상 보유 종목 현재가 -> 익절·손절 (bf_research.Research.tick, 토스 조건주문처럼 닿으면 그 가격 - 슬리피지)
  한국 05:30: 남은 가상 포지션 청산 + 🧪 모의매매 텔레그램에 하루 요약
[기록] state/cz_state.json (열린 가상 포지션·오늘 신호, 재시작해도 이어감), state/cz_trades.jsonl (끝난 거래 + 신호 특징),
       state/cz_signals.jsonl (모든 신호 특징·버전별 결정), logs/cz_live_YYYYMMDD.log
[실행] python cz_live.py          실시간 (서비스)
       python cz_live.py --check  최근 장으로 검색·판단 한 번 (알림·기록 없음)
"""
import collections
import os
import sys
import time
import traceback

import numpy as np
import pandas as pd

import cz_core as CZ
import fl_core as FC
from bf_research import Research
from fl_core import KST_S, clk, day_windows, iso, money, now_et, round_near
from toss_quote import TossQuote

STATE_FILE = os.path.join(FC.STATE_DIR, "cz_state.json")
TRADES_FILE = os.path.join(FC.STATE_DIR, "cz_trades.jsonl")
SIGNALS_FILE = os.path.join(FC.STATE_DIR, "cz_signals.jsonl")
BAR = pd.Timedelta(minutes=5)
FEAT_KEYS = ("price", "kind", "et", "depth", "surge", "H", "L0", "Lpb", "level", "vol_boom", "vol_dry", "surge_vol",
             "pb_vol", "prev_vol", "cum_vol", "t_peak", "min_ratio")


def _pb():
    import pullback
    return pullback


def features(sig, now, nth):
    f = dict(price=float(sig["px"]), et=f"{pd.Timestamp(now).tz_convert(FC.ET_S):%H:%M}", nth=nth)
    for k in FEAT_KEYS:
        if k in sig and k not in f:
            x = sig[k]
            f[k] = (None if x != x else round(float(x), 6)) if isinstance(x, (float, np.floating)) else (
                bool(x) if isinstance(x, (bool, np.bool_)) else x)
    return f


def exit_text(v):
    return f"{'전고점' if v.get('tp_mode') == 'high' else '+' + format(v['tp_pct'], 'g')}/-{v['sl_pct']:g}"


class CZPaper(Research):
    """C자리 가상 매매: 신호 종류(kind)·조정폭·거래량 조건으로 버전별 매수, 익절은 % 또는 전고점 (bf_research 의 청산·기록·누적 그대로)"""

    def __init__(self, cfg, log=print, dry=False, state_file=STATE_FILE, trades_file=TRADES_FILE,
                 signals_file=SIGNALS_FILE, sender=None):
        super().__init__(cfg, log, dry, state_file, trades_file, signals_file, sender)

    def _writable(self, path, default):
        return not self.dry

    def describe(self):
        return ", ".join(f"{self.label(v)} {exit_text(v)}" for v in self.variants)

    def fired(self):
        """오늘 이미 처리한 (종목|고점|종류) - 재시작해도 같은 고점에서 다시 안 삼"""
        return {s["key"] for s in self.signals if s.get("key")}

    @staticmethod
    def reject(v, f):
        flt = v.get("filter") or {}
        if flt.get("kind") and f["kind"] != flt["kind"]:
            return "다른 진입 방식"
        lo, hi = flt.get("depth_min", 0), flt.get("depth_max", 100)
        if not (lo <= f["depth"] < hi):
            return f"조정폭 -{f['depth']:.0f}% ({lo:g}~{hi:g}%만)"
        if flt.get("vol") and not (f.get("vol_boom") and f.get("vol_dry")):
            return "거래량 조건 미달 (폭발 " + ("✓" if f.get("vol_boom") else "✗") + " · 감소 " + ("✓" if f.get("vol_dry") else "✗") + ")"
        return None

    @staticmethod
    def tp_of(v, E, H):
        if v.get("tp_mode") == "high":
            return round_near(max(H, E * 1.02))
        return round_near(E * (1 + v["tp_pct"] / 100))

    def on_signal(self, sig, now, src="토스"):
        tk, kind = sig["tk"], sig["kind"]
        n = self.nth.get(tk, 0) + 1
        self.nth[tk] = n
        f = features(sig, now, n)
        px = f["price"]
        self.signals.append(dict(tk=tk, t=iso(now), px=px, kind=kind, key=sig.get("key")))
        E = px * (1 + FC.slip_pct(px, self.c) / 100)
        bought, lines_v, decide = [], [], {}
        for v in self.variants:
            why = self.reject(v, f)
            if why == "다른 진입 방식":
                decide[v["id"]] = why
                continue
            if why is None and any(p["v"] == v["id"] and p["tk"] == tk for p in self.open):
                why = "이미 가상 보유 중"
            if why:
                decide[v["id"]] = why
                lines_v.append(f"{self.label(v)}  - {why}")
                continue
            TP, SL = self.tp_of(v, E, f["H"]), round_near(E * (1 - v["sl_pct"] / 100))
            self.open.append(dict(v=v["id"], name=v["name"], tk=tk, t_in=iso(now), px=px, E=E, TP=TP, SL=SL, nth=n,
                                  live=False, src=src, feat=f))
            decide[v["id"]] = "매수"
            bought.append(v)
            tp_txt = "전고점" if v.get("tp_mode") == "high" else f"+{v['tp_pct']:g}%"
            lines_v.append(f"{self.label(v)}  매수 {money(E)} → 익절 {money(TP)} ({tp_txt}) / 손절 {money(SL)} (-{v['sl_pct']:g}%)")
        self.append(self.signals_file, SIGNALS_FILE, dict(day=self.day, tk=tk, t=iso(now), **f, decide=decide))
        self.save()
        if not bought:
            self.log(f"[C자리] {tk} {CZ.KIND_KO[kind]} 신호 - 가상 매수 없음 ({'; '.join(lines_v) or '해당 버전 없음'})")
            return
        ok = lambda b: "✓" if b else "✗"
        lines = [f"🧪 C자리 {CZ.KIND_KO[kind]} · {tk} {money(px)} ({src}) · 오늘 {n}번째" + (" (재진입)" if n >= 2 else ""),
                 f"고점 {money(f['H'])} (급등 +{f['surge']:.0f}%) → 조정 -{f['depth']:.0f}% · 224선 {money(f['level'])} · 뉴욕 {f['et']}",
                 f"거래량 폭발 {ok(f.get('vol_boom'))} · 감소 {ok(f.get('vol_dry'))}"] + lines_v
        lines += ["(가상 매매 · 실제 주문 없음)", ""] + self.cum_lines()
        self.send("\n".join(lines))

    def day_end(self, now, W, quote):
        self.tick(now, W, quote, force=True)
        for p in list(self.open):                        # 가격을 끝까지 못 받은 것: 진입가로 정리 (따로 표시)
            self.close(p, p["E"], "flat", now)
            self.log(f"[C자리] {p['tk']} 마감 가격 확인 불가 - 진입가로 정리")
        self.save()
        hist = self.history()
        today = [r for r in hist if r["day"] == self.day]
        days = sorted({r["day"] for r in hist})
        kinds = collections.Counter(s.get("kind") for s in self.signals)
        lines = [f"🧪 C자리 모의 결과 · {self.day}",
                 (f"신호 {len(self.signals)}건 (" + " · ".join(f"{CZ.KIND_KO[k]} {kinds[k]}" for k in CZ.KINDS if kinds[k]) + ")"
                  if self.signals else "오늘은 신호 없음"), ""]
        vol_ok = lambda r: (r.get("feat") or {}).get("vol_boom") and (r.get("feat") or {}).get("vol_dry")
        for v in self.variants:
            t = [r for r in today if r["v"] == v["id"]]
            a = [r for r in hist if r["v"] == v["id"]]
            lines.append(f"{self.label(v)} ({exit_text(v)})")
            lines.append(f"   오늘 {self.stat(t)}")
            lines.append(f"   누적 {len(days)}일 {self.stat(a)}")
            if a:
                lines.append(f"   └ 거래량 조건 맞은 것만 {self.stat([r for r in a if vol_ok(r)])}")
        lines += ["", f"(가상 매매 · 수수료 {self.fee * 100:g}%·슬리피지 반영 · 실제 주문 없음)"]
        self.send("\n".join(lines))


class CZLive:
    def __init__(self, cfg, check=False):
        self.c, self.P, self.check = cfg, cfg["pattern"], check
        self.toss = TossQuote()
        self.toss_err_t = 0.0
        self.paper = CZPaper(cfg, self.log, dry=check)
        self.uni, self.cands, self.df5 = {}, {}, {}
        self.arm = {}                     # 종목 -> {"W": Walker, "touch"/"reclaim": 매수 준비}
        self.last_px, self.bar_hi = {}, {}
        self.fired = set()
        self.logf = None
        self.next_scan = None
        self.last_bar = None
        self.next_yahoo = 0.0
        self.rr = 0

    # ───────── 공통 ─────────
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

    def key(self, tk, t_peak, kind):
        return f"{tk}|{t_peak}|{kind}"

    # ───────── 검색 ─────────
    def scan(self, now, W):
        pb = _pb()
        try:
            quotes, _ = pb.screen_all()
        except Exception as e:
            self.log(f"전 종목 검색 실패 ({type(e).__name__}) - 기존 감시 종목으로 계속")
            return []
        d = W["open"].date()
        r, P = float(self.c.get("min_day_range", 1.3)), self.P
        new = []
        for x in quotes:
            s = x.get("symbol")
            if s not in self.uni or s in self.cands or pb.epoch_date(x.get("regularMarketTime")) != d:
                continue
            hi, lo, pc = x.get("regularMarketDayHigh"), x.get("regularMarketDayLow"), x.get("regularMarketPreviousClose")
            px, vol = x.get("regularMarketPrice") or 0, x.get("regularMarketVolume") or 0
            if not (hi and lo and lo > 0):
                continue
            if (hi / lo >= r or (pc and hi / pc >= r)) and vol >= P["min_cum_volume"] * 0.5 and px >= P["min_price"] * 0.8:
                new.append(s)
        if new:
            for s in new:
                self.cands[s] = dict(name=self.uni.get(s, ""))
            self.log(f"감시 추가 {len(new)}종목: {', '.join(new[:15])}" + (" …" if len(new) > 15 else "") + f" | 감시 {len(self.cands)}종목")
        return new

    # ───────── 5분봉 마감 ─────────
    def refresh(self, now, W, tks=None):
        """5분봉 받아 종목마다 상태 -> 지지 확인 신호는 바로 매수, 터치·회복 준비 기억"""
        tks = list(tks if tks is not None else self.cands)
        if not tks:
            return
        data = _pb().download(tks, chunk=50, period="5d", interval="5m", prepost=False)
        d = W["open"].date()
        fresh = pd.Timedelta(seconds=float(self.c.get("fresh_sec", 90)))
        buys = []
        for tk in tks:
            try:
                df5 = CZ.regular_5m(data.get(tk))
                D = CZ.day_arrays(df5, d, self.P, cut=now)                 # 끝난 봉만 (진행 중인 봉 제외)
                if D is None or D["n"] < 2:
                    self.arm.pop(tk, None)
                    continue
                last, arms, past, Wk = CZ.live_state(D, self.P)
            except Exception as e:
                self.log(f"{tk} 5분봉 처리 오류 (건너뜀): {type(e).__name__}: {e}")
                continue
            for t_peak, kind in past:                                   # 지나간 봉에서 이미 일어난 터치·회복 = 놓친 것 (늦게 안 삼)
                self.fired.add(self.key(tk, t_peak, kind))
            self.last_px[tk] = float(D["c"][-1])
            self.bar_hi[tk] = -1.0
            arms = {k: s for k, s in arms.items() if self.key(tk, s["t_peak"], k) not in self.fired}
            if arms:
                self.arm[tk] = dict(arms, W=Wk)
            else:
                self.arm.pop(tk, None)
            for x in last:                                              # 방금 끝난 봉의 지지 확인 -> 지금 가격으로
                k = self.key(tk, x["t_peak"], "confirm")
                if k in self.fired:
                    continue
                self.fired.add(k)
                if D["t"][-1] + BAR < now - fresh:
                    self.log(f"{tk} 지지 확인 신호가 늦게 들어옴 ({D['t'][-1]:%H:%M} 봉) - 안 삼")
                    continue
                buys.append((tk, x, k))
        if buys and now < W["buy_end"]:
            px = self.quote([tk for tk, _, _ in buys], W)
            for tk, x, k in buys:
                if tk not in px:
                    self.log(f"{tk} 지지 확인 - 현재가 없음, 안 삼")
                    continue
                p, src = px[tk]
                if p < self.P["min_price"]:
                    continue
                self.paper.on_signal(dict(x, tk=tk, key=k, px=p), now, src)
        if self.arm:
            self.log("224선 감시 " + ", ".join(f"{tk} {'/'.join(CZ.KIND_KO[k] for k in ('touch', 'reclaim') if k in a)} "
                                                 f"{money(next(a[k] for k in ('touch', 'reclaim') if k in a)['level'])}"
                                                 for tk, a in list(self.arm.items())[:12]))

    # ───────── 224선 감시 (몇 초마다) ─────────
    def watch(self, now, W):
        if not (W["buy_start"] <= now < W["buy_end"]) or not self.arm:
            return
        near_pct = float(self.c.get("near_pct", 3.0)) / 100
        near = []
        for tk, a in self.arm.items():
            lp = self.last_px.get(tk)
            if lp is None or ("touch" in a and lp <= a["touch"]["level"] * (1 + near_pct)) or (
                    "reclaim" in a and lp >= a["reclaim"]["level"] * (1 - near_pct)):
                near.append(tk)
        cap = int(self.c.get("toss_max_per_loop", 4))
        if len(near) > cap:                                             # 토스 호출 제한 (실전 봇과 같은 키) - 돌아가며
            self.rr = (self.rr + cap) % len(near)
            near = (near[self.rr:] + near[:self.rr])[:cap]
        px = self.quote(near, W) if near else {}
        if time.time() >= self.next_yahoo:                              # 먼 종목은 20초마다 야후 1분봉으로 위치만 갱신
            self.next_yahoo = time.time() + 20
            far = [tk for tk in self.arm if tk not in near]
            if far:
                data = _pb().download(far, period="1d", interval="1m", prepost=False)
                for tk in far:
                    bars = FC.regular_1m(data.get(tk), W)
                    if not bars.empty:
                        self.last_px[tk] = float(bars["Close"].iat[-1])
        for tk, (p, src) in px.items():
            self.last_px[tk] = p
            self.bar_hi[tk] = max(self.bar_hi.get(tk, -1.0), p)
            a = self.arm.get(tk)
            if not a:
                continue
            for kind in ("touch", "reclaim"):
                s = a.get(kind)
                if not s:
                    continue
                k = self.key(tk, s["t_peak"], kind)
                if k in self.fired:
                    continue
                hit = (p <= s["level"] and self.bar_hi[tk] <= s["H"]) if kind == "touch" else p >= s["level"]
                if not hit:
                    continue
                self.fired.add(k)
                x = a["W"].entry(s, p)
                if x is None:
                    self.log(f"{tk} {CZ.KIND_KO[kind]} ${p:.4g} (224선 ${s['level']:.4g}) - 조정폭·가격 범위 밖, 안 삼")
                    continue
                self.paper.on_signal(dict(x, tk=tk, key=k, px=p), now, src)
            if all(self.key(tk, s["t_peak"], k) in self.fired for k, s in a.items() if k != "W"):
                self.arm.pop(tk, None)

    # ───────── 실행 ─────────
    def run(self):
        from scanner import load_universe
        cfg = self.c
        now = now_et()
        d = now.date()
        os.makedirs(FC.LOGS, exist_ok=True)
        self.logf = open(os.path.join(FC.LOGS, f"cz_live_{d:%Y%m%d}.log"), "a", encoding="utf-8")
        W = day_windows(d, cfg)
        if W is None:
            self.log(f"{d} 미국 휴장일 - 종료")
            return
        self.paper.start_day(d)
        self.fired |= self.paper.fired()
        if now >= W["flat"]:
            self.log("오늘 장이 끝났습니다 - 종료")
            if self.paper.open:
                self.paper.day_end(now, W, self.quote)
            return
        self.uni = load_universe()
        tq = "?"
        if self.toss.enabled:
            try:
                tq = f"OK (SPY ${self.toss.price('SPY'):.2f})"
            except Exception as e:
                tq = f"실패 → 야후 사용 ({type(e).__name__}: {e})"
        P = self.P
        self.log(f"C자리 모의 시작 (주문 없음) | 신규 {clk(W['buy_start'])}~{clk(W['buy_end'])} · 청산 {clk(W['flat'])} | "
                 f"5분봉 {P['ma_type'].upper()}{P['ma_len']} · 급등 +{P['surge_min_pct']:g}% · 조정 {P['depth_min_pct']:g}~{P['depth_max_pct']:g}% 기록 "
                 f"· ${P['min_price']:g} 이상 · 누적 {P['min_cum_volume'] / 1e3:g}천 주 | 버전 {self.paper.describe()} | "
                 + (f"현재가 토스 - {tq}" if self.toss.enabled else "현재가 야후 (토스 키 없음)"))
        start = W["open"] + pd.Timedelta(minutes=1)
        while now_et() < start:
            time.sleep(min(30, max(1, (start - now_et()).total_seconds())))
        grace = pd.Timedelta(seconds=float(cfg.get("bar_grace_sec", 8)))
        while True:
            now = now_et()
            if now >= W["flat"]:
                self.log(f"전량 청산 시각 {clk(W['flat'])} - 가상 포지션 정리·요약 후 종료")
                try:
                    self.paper.day_end(now, W, self.quote)
                except Exception as e:
                    self.log(f"장 마감 정리 오류: {type(e).__name__}: {e}")
                    traceback.print_exc()
                break
            steps = []
            if now < W["buy_end"] and (self.next_scan is None or now >= self.next_scan):
                self.next_scan = now + pd.Timedelta(seconds=float(cfg.get("scan_sec", 120)))

                def do_scan(now=now):
                    new = self.scan(now, W)
                    if new:
                        self.refresh(now, W, new)
                steps.append(("검색", do_scan))
            bar = (now - grace).floor("5min")
            if bar != self.last_bar and now < W["buy_end"]:
                self.last_bar = bar
                steps.append(("5분봉 갱신", lambda: self.refresh(now, W)))
            steps.append(("224선 감시", lambda: self.watch(now, W)))
            if self.paper.open:
                steps.append(("가상 청산 확인", lambda: self.paper.tick(now, W, self.quote)))
            for name, fn in steps:
                try:
                    fn()
                except Exception as e:
                    self.log(f"{name} 오류 (다음 주기에 다시): {type(e).__name__}: {e}")
                    traceback.print_exc()
            time.sleep(max(1.0, float(cfg.get("tick_sec", 4)) - (now_et() - now).total_seconds()))

    def check_once(self):
        """최근 장(장 전이면 어제 장)으로 검색 -> 종목마다 그날 C자리 신호(백테스트와 같은 판단) + 마감 시점 감시 상태. 알림·기록 없음"""
        from scanner import load_universe
        pb = _pb()
        spy = pb.download(["SPY"], period="5d", interval="1m", prepost=False).get("SPY")
        d = spy.dropna(subset=["Close"]).index[-1].tz_convert(FC.ET_S).date()
        W = day_windows(d, self.c)
        self.uni = load_universe()
        now = min(now_et(), W["flat"])
        new = self.scan(now, W)
        print(f"[점검] {d} 장 | 감시 후보 {len(new)}종목")
        data = pb.download(new, chunk=50, period="5d", interval="5m", prepost=False) if new else {}
        n = 0
        for tk in new:
            D = CZ.day_arrays(CZ.regular_5m(data.get(tk)), d, self.P)
            if D is None:
                continue
            for s in CZ.scan_day(D, self.P, buy_end=W["buy_end"]):
                n += 1
                f = self.paper.reject
                buy = [v["id"] for v in self.paper.variants if f(v, dict(s, price=s["E_raw"])) is None]
                print(f"  {s['t'][11:16]} {tk:6s} {CZ.KIND_KO[s['kind']]:8s} ${s['E_raw']:.4g} 조정 -{s['depth']:.1f}% 급등 +{s['surge']:.0f}% "
                      f"거래량 폭발 {s['vol_boom']} 감소 {s['vol_dry']} -> 매수 버전 {buy or '없음'}")
        print(f"[점검] 신호 {n}건 (실시간이었다면 위 시각에 가상 매수)")


def main():
    cfg = CZ.load_config()
    if "--check" in sys.argv:
        CZLive(cfg, check=True).check_once()
    else:
        CZLive(cfg).run()


if __name__ == "__main__":
    main()
