# -*- coding: utf-8 -*-
"""
bf_research.py - 연구판 모의매매 (bf_live.py 안에서 같이 돎, 실제 주문 없음)

bf_live 의 Bull Flag 돌파 신호(실전 범위 BF + 범위 밖 BF_RESEARCH)를 받아, 사는 조건만 다른 버전 여러 개를 동시에 가상 매매.
버전 (bf_config.json research.variants, 익절·손절은 버전마다 지정):
  filter.price_ranges        진입가 범위 (예 [[1,3],[10,20]])
  filter.chg_min / chg_max   신호 때 당일 상승률 % 범위
  filter.pole_max_pct        깃대(1~5분 급등폭) % 상한 - 이 이상이면 과열로 보고 안 삼
  filter.et_start / et_end   신호 시각 (뉴욕) 범위 "HH:MM"
  filter.qqq_up              나스닥(QQQ) 장 초반이 올랐을 때만: 뉴욕 10:00 전이면 시가 대비 지금, 이후면 첫 30분 수익률 > 0
  only_reentry               그날 같은 종목 2번째 이후 신호만
  같은 버전에서 이미 가상 보유 중인 종목은 다시 안 삼 (실전 봇과 같음), 재진입은 허용
진입: 신호 가격(토스 현재가) + 가격대별 슬리피지
청산: 몇 초마다 현재가 확인 -> 손절·익절가에 닿으면 그 가격에서 슬리피지만큼 낮게 (토스 조건주문 = 닿으면 시장가),
      진입 후 max_hold_min 분, 전량 청산 시각 (bf_live 와 같음)
비용: 수수료 편도 research.fee_pct (토스 0.1%)
알림: 🧪 모의매매 텔레그램 - 환경변수 PAPER_TELEGRAM_TOKEN / PAPER_TELEGRAM_CHAT_ID, 없으면 알림설정.json
      (실전 봇 TELEGRAM_TOKEN 은 쓰지 않음 -> 실전 채팅과 섞이지 않음)
      research.brief (2026-12-10 사용자: '결과 나오면 익절·손절·승률만'): 매수는 두 줄, 청산·장 마감은 익절·손절 건수와 승률만
      research.title: 알림 맨 앞 이름 (없으면 버전 이름)
기록: state/research_state.json (열린 가상 포지션·오늘 신호, 재시작해도 이어감)
      state/research_trades.jsonl (끝난 거래 + 신호 특징), state/research_signals.jsonl (모든 신호의 특징·버전별 결정)
      -> 나중에 "이기는 신호" 필터(메타 라벨링)를 학습할 재료
"""
import collections
import json
import os
import time
import urllib.parse
import urllib.request

import pandas as pd

import fl_core as FC
from fl_core import iso, round_near

STATE_FILE = os.path.join(FC.STATE_DIR, "research_state.json")
TRADES_FILE = os.path.join(FC.STATE_DIR, "research_trades.jsonl")
SIGNALS_FILE = os.path.join(FC.STATE_DIR, "research_signals.jsonl")
ALERT_FILE = os.path.join(FC.HERE, "알림설정.json")
WHY_KO = {"tp": "익절", "sl": "손절", "time": "시간 청산", "flat": "장 마감 청산"}
FEATURE_KEYS = ("price", "live", "nth", "et", "mins", "chg", "rvol", "qqq", "dollar_m", "vwap_ext", "pole_pct", "retr", "pb_bars")


def paper_telegram_conf():
    a = {}
    try:
        with open(ALERT_FILE, encoding="utf-8") as f:
            a = json.load(f)
    except (OSError, ValueError):
        pass
    return (os.environ.get("PAPER_TELEGRAM_TOKEN") or a.get("telegram_token") or "",
            os.environ.get("PAPER_TELEGRAM_CHAT_ID") or a.get("telegram_chat_id") or "")


def send_paper(text, log=print):
    """🧪 모의매매 텔레그램으로 보냄 (일반 글자, 실전 봇 토큰은 안 씀)"""
    token, chat = paper_telegram_conf()
    if not token or not chat:
        log("[연구] 🧪 텔레그램 설정 없음 (알림설정.json) - 알림 생략")
        return
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
        with urllib.request.urlopen(req, timeout=10) as r:
            if not json.loads(r.read()).get("ok"):
                log("[연구] 텔레그램 응답 오류")
    except Exception as e:
        log(f"[연구] 텔레그램 전송 실패: {type(e).__name__}")


def money(x):
    return FC.money(x)


def mmdd(day):
    return day[5:].replace("-", "/")


def features(rec, nth):
    """신호 시점 특징 (bf_live 가 rec 에 넣어 줌). 없는 값은 None"""
    t = pd.Timestamp(rec["t"]).tz_convert(FC.ET_S)
    g = lambda k: rec.get(k) if rec.get(k) is None else float(rec[k])
    return dict(price=float(rec["px"]), live=rec.get("strategy") == "BF", nth=nth, et=f"{t:%H:%M}", mins=g("mins"),
                chg=g("chg"), rvol=g("rvol"), qqq=g("qqq"), dollar_m=g("dollar_m"), vwap_ext=g("vwap_ext"),
                pole_pct=g("pole_pct"), retr=g("retr"), pb_bars=rec.get("pb_bars"))


class Research:
    def __init__(self, cfg, log=print, dry=False, state_file=STATE_FILE, trades_file=TRADES_FILE,
                 signals_file=SIGNALS_FILE, sender=None):
        self.c = cfg
        r = cfg["research"]
        self.variants = r["variants"]
        self.ranges = [(float(a), float(b)) for a, b in (r.get("price_ranges") or [])]
        self.fee = float(r.get("fee_pct", 0.1)) / 100
        self.tick_sec = float(r.get("tick_sec", 3))
        self.max_hold = float(cfg.get("max_hold_min") or 0)
        self.log, self.dry = log, dry
        self.state_file, self.trades_file, self.signals_file = state_file, trades_file, signals_file
        self.sender = sender
        self.brief = bool(r.get("brief"))
        self.title = r.get("title") or (self.variants[0]["name"] if len(self.variants) == 1 else "연구판")
        self.day = None
        self.open, self.nth, self.signals = [], {}, []
        self.last_tick = 0.0
        self.last_px = {}

    def label(self, v):
        if str(v["name"]).startswith(str(v["id"])):                    # 이름이 번호를 품으면 한 번만 (공격 · 공격형 -> 공격형)
            return str(v["name"])
        return f"{v['id']} {v['name']}".strip()

    def describe(self):
        rng = ", ".join(f"${a:g}~{b:g}" for a, b in self.ranges)
        return ", ".join(f"{self.label(v)} +{v['tp_pct']:g}/-{v['sl_pct']:g}" for v in self.variants) + (f" · {rng}" if rng else "")

    # ───────── 상태 저장 ─────────
    def start_day(self, d):
        self.day = str(d)
        st = {}
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, encoding="utf-8") as f:
                    st = json.load(f)
            except (OSError, ValueError):
                st = {}
        if st.get("day") == self.day:
            self.open, self.nth, self.signals = st.get("open", []), st.get("nth", {}), st.get("signals", [])
            if self.open:
                self.log(f"[연구] 재시작 - 가상 포지션 {len(self.open)}개 이어서 추적")
        else:
            if st.get("open"):
                self.log(f"[연구] 지난 거래일 가상 포지션 {len(st['open'])}개는 기록 없이 정리 (가격 확인 불가)")
            self.open, self.nth, self.signals = [], {}, []
            self.save()

    def _writable(self, path, default):
        return not (self.dry and path == default)

    def save(self):
        if not self._writable(self.state_file, STATE_FILE):
            return
        os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
        tmp = self.state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(day=self.day, open=self.open, nth=self.nth, signals=self.signals), f, ensure_ascii=False)
        os.replace(tmp, self.state_file)

    def append(self, path, default, row):
        if not self._writable(path, default):
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def send(self, text):
        self.log(text.replace("\n", " | "))
        if self.sender:
            self.sender(text)
            return
        if self.dry:
            return
        send_paper(text, self.log)

    # ───────── 버전별 사는 조건 ─────────
    @staticmethod
    def reject(v, f):
        """이 버전이 안 사는 이유 (사면 None)"""
        flt = v.get("filter") or {}
        if v.get("only_reentry") and f["nth"] < 2:
            return "오늘 첫 신호"
        rs = flt.get("price_ranges")
        if rs and not any(a <= f["price"] < b for a, b in rs):
            return f"가격대 밖 ({money(f['price'])})"
        if flt.get("chg_min") is not None or flt.get("chg_max") is not None:
            lo, hi = flt.get("chg_min", -1e9), flt.get("chg_max", 1e9)
            if f["chg"] is None or not (lo <= f["chg"] <= hi):
                return f"상승률 {f['chg']:+.0f}% ({lo:g}~{hi:g}%만)" if f["chg"] is not None else "상승률 확인 불가"
        if flt.get("pole_max_pct") is not None:                       # 깃대(1~5분 급등폭)가 너무 크면 과열로 보고 안 삼
            if f["pole_pct"] is None:
                return "깃대 확인 불가"
            if f["pole_pct"] >= flt["pole_max_pct"]:
                return f"깃대 +{f['pole_pct']:.0f}% ({flt['pole_max_pct']:g}% 미만만)"
        if flt.get("et_start") or flt.get("et_end"):
            if not (flt.get("et_start", "00:00") <= f["et"] < flt.get("et_end", "99:99")):
                return f"시간 밖 (뉴욕 {f['et']}, {flt.get('et_start', '')}~{flt.get('et_end', '')}만)"
        if flt.get("qqq_up"):
            if f["qqq"] is None:
                return "QQQ 확인 불가"
            if f["qqq"] <= 0:
                return f"QQQ {f['qqq']:+.2f}% (하락)"
        return None

    # ───────── 신호 -> 가상 매수 ─────────
    def on_signal(self, rec, now):
        tk = rec["tk"]
        n = self.nth.get(tk, 0) + 1
        self.nth[tk] = n
        f = features(rec, n)
        px = f["price"]
        self.signals.append(dict(tk=tk, t=rec["t"], px=px, live=f["live"]))
        sb = FC.slip_pct(px, self.c) / 100
        E = px * (1 + sb)
        bought, lines_v, decide = [], [], {}
        for v in self.variants:
            why = self.reject(v, f)
            if why is None and any(p["v"] == v["id"] and p["tk"] == tk for p in self.open):
                why = "이미 가상 보유 중"
            if why:
                decide[v["id"]] = why
                lines_v.append(f"{self.label(v)}  - {why}")
                continue
            TP, SL = round_near(E * (1 + v["tp_pct"] / 100)), round_near(E * (1 - v["sl_pct"] / 100))
            self.open.append(dict(v=v["id"], name=v["name"], tk=tk, t_in=iso(now), px=px, E=E, TP=TP, SL=SL, nth=n,
                                  live=f["live"], src=rec.get("px_src") or "", feat=f))
            decide[v["id"]] = "매수"
            bought.append(v)
            lines_v.append(f"{self.label(v)}  매수 {money(E)} → 익절 {money(TP)} / 손절 {money(SL)}")
        self.append(self.signals_file, SIGNALS_FILE, dict(day=self.day, tk=tk, t=rec["t"], **f, decide=decide))
        self.save()
        if not bought:                                     # 아무 버전도 안 산 신호: 알림 없이 기록만
            self.log(f"[연구] {tk} 신호 - 가상 매수 없음 ({'; '.join(lines_v)})")
            return
        if self.brief:
            self.send(self.buy_text(tk, E, [next(q for q in reversed(self.open) if q["v"] == v["id"] and q["tk"] == tk)
                                            for v in bought]))
            return
        where = "실전 범위" if f["live"] else "실전 범위 밖"
        nth = f"오늘 {n}번째" + (" (재진입)" if n >= 2 else "")
        info = [f"상승률 {f['chg']:+.0f}%" if f["chg"] is not None else None, f"뉴욕 {f['et']}",
                f"QQQ {f['qqq']:+.2f}%" if f["qqq"] is not None else None,
                f"거래대금 ${f['dollar_m']:.1f}M" if f["dollar_m"] is not None else None]
        if len(self.variants) == 1:
            v = bought[0]
            p = self.open[-1]
            lines = [f"🧪 {v['name']} 가상 매수 · {tk} {money(px)} ({rec.get('px_src') or '?'})",
                     f"매수 {money(E)} → 익절 {money(p['TP'])} (+{v['tp_pct']:g}%) / 손절 {money(p['SL'])} (-{v['sl_pct']:g}%)",
                     f"{nth} · {where}"]
        else:
            lines = [f"🧪 연구 신호 · {tk} {money(px)} ({rec.get('px_src') or '?'}) · {nth} · {where}",
                     " · ".join(x for x in info if x)] + lines_v
        lines += ["(가상 매매 · 실제 주문 없음)", ""] + self.cum_lines()
        self.send("\n".join(lines))

    # ───────── 청산 확인 ─────────
    def close(self, p, X, why, now):
        self.open.remove(p)
        ret = (X * (1 - self.fee)) / (p["E"] * (1 + self.fee)) - 1
        hold = (pd.Timestamp(now) - pd.Timestamp(p["t_in"])).total_seconds() / 60
        row = dict(day=self.day, v=p["v"], name=p["name"], tk=p["tk"], t_in=p["t_in"], t_out=iso(now), px=p["px"],
                   E=round(p["E"], 6), X=round(X, 6), ret=round(ret * 100, 3), why=why, hold=round(hold, 1), nth=p["nth"],
                   live=p.get("live"), feat=p.get("feat"))
        self.append(self.trades_file, TRADES_FILE, row)
        return row

    def tick(self, now, W, quote, force=False):
        """열린 가상 포지션 현재가 확인 -> 손절·익절·시간 청산 (force=True 면 지금 바로, 전량 청산 때)"""
        if not self.open:
            return
        if not force and time.time() - self.last_tick < self.tick_sec:
            return
        self.last_tick = time.time()
        q = quote(sorted({p["tk"] for p in self.open}), W)
        for tk, (px, _) in q.items():
            self.last_px[tk] = px
        flat = now >= W["flat"]
        done = []
        slip = lambda x: x * (1 - FC.slip_pct(x, self.c) / 100)
        for p in list(self.open):
            px = q.get(p["tk"], (None, None))[0]
            if px is None and flat:
                px = self.last_px.get(p["tk"])
            if px is None:
                continue
            held = (pd.Timestamp(now) - pd.Timestamp(p["t_in"])).total_seconds() / 60
            if px <= p["SL"]:
                done.append(self.close(p, slip(p["SL"]), "sl", now))
            elif px >= p["TP"]:
                done.append(self.close(p, slip(p["TP"]), "tp", now))
            elif flat:
                done.append(self.close(p, slip(px), "flat", now))
            elif self.max_hold and held >= self.max_hold:
                done.append(self.close(p, slip(px), "time", now))
        if done:
            self.save()
            if self.brief:
                self.send(self.brief_exit(done))
                return
            lines = []
            for r in done:
                icon = "🟢" if r["ret"] > 0 else "🔴"
                lines.append(f"🧪 {icon} {self.label(dict(id=r['v'], name=r['name']))} {WHY_KO[r['why']]} · {r['tk']}  {r['ret']:+.2f}%")
                lines.append(f"   {money(r['E'])} → {money(r['X'])} · 보유 {r['hold']:.0f}분")
            self.send("\n".join(lines))

    # ───────── 누적·장 마감 요약 ─────────
    def history(self):
        rows = []
        if os.path.exists(self.trades_file):
            with open(self.trades_file, encoding="utf-8") as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
        return rows

    @staticmethod
    def stat(rows):
        if not rows:
            return "0건"
        w = sum(r["ret"] > 0 for r in rows)
        tot = sum(r["ret"] for r in rows)
        return (f"{len(rows)}건 {w}승 {len(rows) - w}패 (승률 {w / len(rows) * 100:.0f}%) "
                f"평균 {tot / len(rows):+.2f}% · 합계 {tot:+.2f}%")

    # ───────── 짧은 알림 (brief, 12/11 사용자: 텔레그램 가독성 - 모든 모의 전략 같은 모양) ─────────
    @staticmethod
    def tally(rows):
        """익절·손절 건수 · 승률 · 합계 (거래마다 같은 금액이면 계좌가 번 %의 합). 시간 청산·마감 정리는 있을 때만"""
        if not rows:
            return "매매 없음"
        n = collections.Counter(r["why"] for r in rows)
        w = sum(r["ret"] > 0 for r in rows)
        return (f"익절 {n['tp']} · 손절 {n['sl']}" + (f" · 시간 청산 {n['time']}" if n["time"] else "")
                + (f" · 마감 정리 {n['flat']}" if n["flat"] else "")
                + f" · 승률 {w / len(rows) * 100:.0f}% · 합계 {sum(r['ret'] for r in rows):+.1f}%")

    def multi(self):
        return len(self.variants) > 1

    def vname(self, vid):
        v = next((x for x in self.variants if x["id"] == vid), None)
        return v["name"] if v else str(vid)

    def buy_text(self, tk, E, ps):
        """🧪 제목 · 종목 매수 $가격 / (버전:) 익절 · 손절 · 최대 보유 시간"""
        lines = [f"🧪 {self.title} · {tk} 매수 {money(E)}"]
        for p in ps:
            v = next(x for x in self.variants if x["id"] == p["v"])
            hold = float(p.get("hold") or 0)
            lines.append((f"{v['name']}: " if self.multi() else "")
                         + f"익절 {money(p['TP'])} (+{v['tp_pct']:g}%) · 손절 {money(p['SL'])} (-{v['sl_pct']:g}%)"
                         + (f" · 최대 {hold:g}분" if hold else ""))
        return "\n".join(lines)

    def brief_exit(self, done):
        """청산마다 한 줄 (결과 · 수익률) + 그 버전 누적 한 줄"""
        hist = self.history()
        lines = []
        for r in done:
            what = {"tp": "익절 🟢", "sl": "손절 🔴"}.get(r["why"], f"{WHY_KO[r['why']]} {'🟢' if r['ret'] > 0 else '🔴'}")
            lines.append(f"🧪 {self.title} · {r['tk']} {what} {r['ret']:+.1f}%"
                         + (f" ({self.vname(r['v'])})" if self.multi() else ""))
        for v in self.variants:
            if any(r["v"] == v["id"] for r in done):
                lines.append((f"{v['name']} " if self.multi() else "")
                             + "누적 " + self.tally([h for h in hist if h["v"] == v["id"]]))
        return "\n".join(lines)

    def brief_day_end(self, note=()):
        """🧪 제목 · MM/DD 결과 / (메모) / (버전) 오늘 · 누적"""
        hist = self.history()
        lines = [f"🧪 {self.title} · {mmdd(self.day)} 결과", *note]
        for v in self.variants:
            a = [r for r in hist if r["v"] == v["id"]]
            t = [r for r in a if r["day"] == self.day]
            if self.multi():
                lines.append(f"[{v['name']}]")
            lines.append(f"오늘 {self.tally(t)}")
            lines.append(f"누적 {self.tally(a)}" + (f" ({mmdd(min(r['day'] for r in a))}부터)" if a else ""))
        return "\n".join(lines)

    @staticmethod
    def short(rows):
        w = sum(r["ret"] > 0 for r in rows)
        return f"수익률 {sum(r['ret'] for r in rows):+.2f}% · 승률 {w / len(rows) * 100:.0f}% ({w}승 {len(rows) - w}패)"

    def cum_lines(self):
        """전체 누적 수익률·승률 (끝난 거래의 거래별 수익률 합) - 신호 알림 맨 끝"""
        hist = self.history()
        if not hist:
            return ["📊 전체 누적: 아직 끝난 거래 없음 (첫 청산부터 표시)"]
        first = min(r["day"] for r in hist)
        head = f"📊 전체 누적 ({first[5:].replace('-', '/')}부터 · 끝난 거래 기준)"
        if len(self.variants) == 1:
            a = [r for r in hist if r["v"] == self.variants[0]["id"]]
            return [head, self.short(a) if a else "거래 없음"]
        lines = [head]
        for v in self.variants:
            a = [r for r in hist if r["v"] == v["id"]]
            lines.append(f"{self.label(v)}  " + (self.short(a) if a else "거래 없음"))
        return lines

    def day_end(self, now, W, quote):
        self.tick(now, W, quote, force=True)
        for p in list(self.open):                        # 가격을 끝까지 못 받은 것: 진입가로 정리 (따로 표시)
            self.close(p, p["E"], "flat", now)
            self.log(f"[연구] {p['tk']} 마감 가격 확인 불가 - 진입가로 정리")
        self.save()
        hist = self.history()
        today = [r for r in hist if r["day"] == self.day]
        days = sorted({r["day"] for r in hist})
        if self.brief:
            self.send(self.brief_day_end(() if self.signals else ("오늘 신호 없음",)))
            return
        n_live = sum(1 for s in self.signals if s.get("live"))
        single = len(self.variants) == 1
        title = self.variants[0]["name"] if single else "연구판"
        lines = [f"🧪 {title} 모의 결과 · {self.day}",
                 (f"신호 {len(self.signals)}건 (실전 범위 {n_live} · 범위 밖 {len(self.signals) - n_live})"
                  if self.signals else "오늘은 신호 없음"), ""]
        for v in self.variants:
            t = [r for r in today if r["v"] == v["id"]]
            a = [r for r in hist if r["v"] == v["id"]]
            if not single:
                lines.append(f"{self.label(v)} (+{v['tp_pct']:g}/-{v['sl_pct']:g})")
            lines.append(f"   오늘 {self.stat(t)}")
            lines.append(f"   누적 {len(days)}일 {self.stat(a)}")
        lines += ["", f"(가상 매매 · 수수료 {self.fee * 100:g}%·슬리피지 반영 · 실제 주문 없음)"]
        self.send("\n".join(lines))
