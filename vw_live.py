# -*- coding: utf-8 -*-
"""
vw_live.py - VWAP 2.5σ 양봉 모의매매 (서버 vw-paper.service, 평일 뉴욕 09:22 시작 ~ 15:58 정리 뒤 종료). 실제 주문 없음
2026-12-08 사용자 지정: C자리 모의(cz_live.py)를 끄고 이걸로 교체, 손익절 +6/-6. 판단은 vw_core (백테스트와 같은 코드)
실전(bf_live.py -> bot.py -> monitor.py)과 따로 도는 프로그램 -> 오류·지연이 실전에 영향 없음

[흐름]
  검색 (2분마다, 야후 전 종목): 시가 / 전일 종가 >= 1.10 (갭 +10%) · 현재가 $0.8 이상 보통주 -> 감시
  1분봉 마감마다 (6초 뒤): 감시 종목 1분봉 (야후) -> 방금 끝난 봉이 신호면 (종가 <= VWAP - 2.5σ, 양봉, $1·$100만, 09:51~15:00)
                         토스 현재가로 가상 매수 (= 다음 봉 시가). 버전마다 계좌 규칙 확인 (동시 3 · 종목당 3번 · -2% · 3연패 쉼)
                         가상 보유 종목은 그 봉 고가·저가로도 익절·손절 확인
  4초마다: 가상 보유 종목 토스 현재가 -> 익절·손절·시간 청산
  뉴욕 15:58: 남은 가상 포지션 정리 + 🧪 모의매매 텔레그램에 하루 요약
[기록] state/vw_state.json (열린 가상 포지션·오늘 신호, 재시작해도 이어감), state/vw_trades.jsonl (끝난 거래 + 신호 특징),
       state/vw_signals.jsonl (모든 신호 특징·버전별 결정), logs/vw_live_YYYYMMDD.log
[실행] python vw_live.py          실시간 (서비스)
       python vw_live.py --check  최근 장으로 검색·판단 한 번 (알림·기록 없음)
"""
import collections
import os
import sys
import time
import traceback

import pandas as pd

import fl_core as FC
import vw_core as VC
from bf_research import WHY_KO, Research
from fl_core import KST_S, clk, day_windows, iso, money, now_et
from toss_quote import TossQuote

STATE_FILE = os.path.join(FC.STATE_DIR, "vw_state.json")
TRADES_FILE = os.path.join(FC.STATE_DIR, "vw_trades.jsonl")
SIGNALS_FILE = os.path.join(FC.STATE_DIR, "vw_signals.jsonl")
FEAT_KEYS = ("gap", "vwap", "sigma", "sigma_pct", "lower", "dist_sigma", "dollar_m", "bar_open", "bar_close")


def _pb():
    import pullback
    return pullback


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

    def _writable(self, path, default):
        return not self.dry

    def exit_text(self, v):
        s = f"+{v['tp_pct']:g}/-{v['sl_pct']:g}" + (f" {v['hold_min']:g}분" if v.get("hold_min") else "")
        k = VC.sigma_of(v, self.P)
        if k != self.P["sigma_k"]:
            s += f" · {k:g}σ"
        if (v.get("filter") or {}).get("min_sigma_pct"):
            s += f" · σ {v['filter']['min_sigma_pct']:g}%↑"
        return s

    def describe(self):
        return ", ".join(f"{v['id']} {self.exit_text(v)}" for v in self.variants)

    def fired(self):
        return {s["key"] for s in self.signals if s.get("key")}

    def reject(self, v, f):
        k = VC.sigma_of(v, self.P)
        if f.get("dist_sigma") is not None and f["dist_sigma"] < k:
            return f"VWAP -{f['dist_sigma']:.1f}σ ({k:g}σ 이상만)"
        lo = (v.get("filter") or {}).get("min_sigma_pct")
        if lo and (f.get("sigma_pct") or 0) < lo:
            return f"σ {f.get('sigma_pct', 0):.1f}% ({lo:g}% 이상만)"
        return None

    def today_rows(self, vid):
        return [r for r in self.history() if r["day"] == self.day and r["v"] == vid]

    def block(self, v, tk, now):
        return VC.account_block(self.A, now, tk, [p for p in self.open if p["v"] == v["id"]], self.today_rows(v["id"]))

    def on_signal(self, sig, now, src="토스"):
        tk = sig["tk"]
        n = self.nth.get(tk, 0) + 1
        self.nth[tk] = n
        f = features(sig, now, n)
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
        head = [f"🧪 VWAP {self.P['sigma_k']:g}σ 양봉 · {tk} {money(px)} ({src}) · 오늘 {n}번째",
                f"갭 +{f.get('gap', 0):.0f}% · VWAP {money(f['vwap'])} · σ {f['sigma_pct']:.1f}% · 하단선 {money(f['lower'])}",
                f"신호 봉 뉴욕 {f['bar']} {money(f['bar_open'])} → {money(f['bar_close'])} (VWAP -{f['dist_sigma']:.1f}σ) · "
                f"거래대금 ${f['dollar_m']:.1f}M"]
        if not bought:
            self.log(f"[VWAP] {tk} 신호 - 가상 매수 없음 ({'; '.join(lines_v)})")
            return
        self.send("\n".join(head + lines_v + ["(가상 매매 · 실제 주문 없음)", ""] + self.cum_lines()))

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
        lines = []
        for r in done:
            icon = "🟢" if r["ret"] > 0 else "🔴"
            lines.append(f"🧪 {icon} {self.label(dict(id=r['v'], name=r['name']))} {WHY_KO[r['why']]} · {r['tk']}  {r['ret']:+.2f}% "
                         f"(${r['ret'] / 100 * self.A['trade_usd']:+,.0f})")
            lines.append(f"   {money(r['E'])} → {money(r['X'])} · 보유 {r['hold']:.0f}분")
        for vid in dict.fromkeys(r["v"] for r in done):           # 이번 청산으로 그 버전 매매가 멈췄으면 알림
            v = next((x for x in self.variants if x["id"] == vid), None)
            why = v and VC.account_block(self.A, now, "\0", [], self.today_rows(vid))
            if why and ("쉼" in why or "끝" in why):
                lines.append(f"   ⏸ {self.label(v)} {why}")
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
                    self.log(f"[VWAP] {p['tk']} {WHY_KO[X[1]]} - 뉴욕 {t:%H:%M} 1분봉 (고 {money(b['High'])} 저 {money(b['Low'])})")
                    break
        self._report(done, now)

    # ───────── 누적·장 마감 ─────────
    def usd(self, rows):
        return sum(r["ret"] for r in rows) / 100 * self.A["trade_usd"]

    def stat_usd(self, rows):
        return self.stat(rows) + (f" · 계좌 ${self.usd(rows):+,.0f}" if rows else "")

    def cum_lines(self):
        hist = self.history()
        if not hist:
            return ["📊 전체 누적: 아직 끝난 거래 없음 (첫 청산부터 표시)"]
        first = min(r["day"] for r in hist)
        lines = [f"📊 전체 누적 ({first[5:].replace('-', '/')}부터 · 거래당 ${self.A['trade_usd']:,.0f} 기준)"]
        for v in self.variants:
            a = [r for r in hist if r["v"] == v["id"]]
            lines.append(f"{self.label(v)}  " + (f"{self.short(a)} · ${self.usd(a):+,.0f}" if a else "거래 없음"))
        return lines

    def day_end(self, now, W, quote):
        self.tick(now, W, quote, force=True)
        for p in list(self.open):
            self.close(p, p["E"], "flat", now)
            self.log(f"[VWAP] {p['tk']} 마감 가격 확인 불가 - 진입가로 정리")
        self.save()
        hist = self.history()
        today = [r for r in hist if r["day"] == self.day]
        days = sorted({r["day"] for r in hist})
        tks = collections.Counter(s["tk"] for s in self.signals)
        nb = sum(1 for s in self.signals if s.get("bought"))
        lines = [f"🧪 VWAP {self.P['sigma_k']:g}σ 양봉 모의 결과 · {self.day}",
                 (f"신호 {len(self.signals)}건 ({len(tks)}종목) · 가상 매수한 신호 {nb}건" if self.signals else "오늘은 신호 없음"), ""]
        for v in self.variants:
            t = [r for r in today if r["v"] == v["id"]]
            a = [r for r in hist if r["v"] == v["id"]]
            why = collections.Counter(r["why"] for r in t)
            lines.append(f"{self.label(v)} ({self.exit_text(v)})")
            lines.append(f"   오늘 {self.stat_usd(t)}" + (" · " + " ".join(f"{WHY_KO[k]} {why[k]}" for k in ("tp", "sl", "time", "flat")
                                                                  if why[k]) if t else ""))
            lines.append(f"   누적 {len(days)}일 {self.stat_usd(a)}")
        lines += ["", f"(가상 매매 · 계좌 ${self.A['capital']:,.0f} 거래당 ${self.A['trade_usd']:,.0f} · 수수료 {self.fee * 100:g}%·"
                      f"슬리피지 반영 · 실제 주문 없음)"]
        self.send("\n".join(lines))


class VWLive:
    def __init__(self, cfg, check=False):
        self.c, self.P, self.check = cfg, cfg["pattern"], check
        self.toss = TossQuote()
        self.toss_err_t = 0.0
        self.paper = VWPaper(cfg, self.log, dry=check)
        self.kmin = min([self.P["sigma_k"]] + [VC.sigma_of(v, self.P) for v in self.paper.variants])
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

    # ───────── 1분봉 마감 ─────────
    def minute(self, now, W):
        """감시 종목 + 가상 보유 종목 1분봉 -> 방금 끝난 봉 신호면 가상 매수, 보유 종목은 봉 고가·저가로 청산 확인"""
        held = {p["tk"] for p in self.paper.open}
        tks = sorted(set(self.cands if now <= W["buy_end"] + pd.Timedelta(minutes=2) else []) | held)
        if not tks:
            return
        t0 = time.time()
        data = _pb().download(tks, chunk=50, period="1d", interval="1m", prepost=False)
        cur = now.floor("min")
        fresh = pd.Timedelta(seconds=float(self.c.get("fresh_sec", 90)))
        bars_by, buys, late = {}, [], collections.Counter()
        for tk in tks:
            bars = FC.regular_1m(data.get(tk), W)
            bars = bars[bars.index < cur]                              # 끝난 봉만 (진행 중인 봉 제외)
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
        if self.paper.open:
            self.paper.bar_check(now, bars_by)
        if buys and now < W["flat"]:
            if self.paper.open:                                         # 이번 분에 끝난 것 먼저 정리 (빈자리·연패 판단이 백테스트와 같게)
                self.paper.tick(now, W, self.quote, force=True)
            px = self.quote([tk for tk, _, _ in buys], W)
            for tk, s, key in buys:
                if tk not in px:
                    self.log(f"{tk} 신호 - 현재가 없음, 안 삼")
                    continue
                p, src = px[tk]
                self.paper.on_signal(dict(s, tk=tk, key=key, px=p, gap=self.cands[tk]["gap"]), now, src)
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
        P, A = self.P, self.paper.A
        self.log(f"VWAP 모의 시작 (주문 없음) | 신호 봉 {clk(W['buy_start'])}~{clk(W['buy_end'])} · 정리 {clk(W['flat'])} | "
                 f"갭 +{P['gap_min_pct']:g}% · ${P['min_price']:g} 이상 · 거래대금 ${P['min_dollar_vol'] / 1e6:g}M · "
                 f"종가 <= VWAP - {P['sigma_k']:g}σ · 양봉 | 버전 {self.paper.describe()} | 계좌 동시 {A['max_positions']} · "
                 f"종목당 {A['max_entries_per_ticker']}번 · -{A['day_stop_pct']:g}% · {A['loss_streak']}연패 {A['rest_min']}분 쉼 | "
                 + (f"현재가 토스 - {tq}" if self.toss.enabled else "현재가 야후 (토스 키 없음)"))
        start = W["open"] + pd.Timedelta(minutes=1)
        while now_et() < start:
            time.sleep(min(30, max(1, (start - now_et()).total_seconds())))
        grace = pd.Timedelta(seconds=float(cfg.get("bar_grace_sec", 6)))
        while True:
            now = now_et()
            if now >= W["flat"]:
                self.log(f"정리 시각 {clk(W['flat'])} - 가상 포지션 정리·요약 후 종료")
                try:
                    self.paper.day_end(now, W, self.quote)
                except Exception as e:
                    self.log(f"장 마감 정리 오류: {type(e).__name__}: {e}")
                    traceback.print_exc()
                break
            steps = []
            if now <= W["buy_end"] and (self.next_scan is None or now >= self.next_scan):
                self.next_scan = now + pd.Timedelta(seconds=float(cfg.get("scan_sec", 120)))
                steps.append(("검색", lambda: self.scan(now, W)))
            m = (now - grace).floor("min")
            if m != self.last_min and now >= W["buy_start"] - pd.Timedelta(minutes=1):
                self.last_min = m
                steps.append(("1분봉", lambda: self.minute(now, W)))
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


def main():
    cfg = VC.load_config()
    if "--check" in sys.argv:
        VWLive(cfg, check=True).check_once()
    else:
        VWLive(cfg).run()


if __name__ == "__main__":
    main()
