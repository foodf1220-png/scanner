# -*- coding: utf-8 -*-
"""
cz_core.py - C자리 매매법 공통 판단 (5분봉 정규장). 백테스트(cz_backtest.py)와 실시간 모의(cz_live.py)가 같은 코드를 씀

[구조] 봉 i 를 볼 때는 i 이전에 끝난 봉만 사용 (미래 데이터 금지)
  고점 H        = 지금까지 끝난 봉의 장중 최고가. 더 높은 고가가 나오면 새 고점 -> 패턴 처음부터
  급등 시작 L0  = 고점 이전 최저가,  1차 급등 = H / L0 - 1 >= surge_min_pct (30%)
  조정 저점 Lpb = 고점 다음 봉부터 지금까지 최저가,  조정폭 = (H - Lpb) / H  (터치 진입은 터치 가격까지 포함)
  224선         = 5분봉 종가 224개 단순이동평균 (ma_type sma, 이전 거래일 포함). 봉 i 안에서 쓰는 선 = i-1 봉까지의 값
  거래량 폭발   = 급등 구간(L0~H) 평균 5분 거래량 >= 전날 평균 5분 거래량 x vol_boom_mult (2)
  거래량 감소   = 조정 구간 평균 거래량 <= 급등 구간 평균 x vol_dry_ratio (0.7)
[진입 방식] 고점 하나당 방식마다 1번 (그 고점에서 처음 일어난 것만)
  touch   224 터치 선진입: 고점 뒤 처음으로 위에서 224선까지 내려옴 (직전 봉 종가가 224선 위, 조정 봉 1개 이상 끝난 뒤)
          백테스트: 봉 저가 <= 224선 -> 체결 min(시가, 224선) / 실시간: 현재가 <= 224선 -> 그 가격
  reclaim 224 회복: 고점 뒤 224선 아래로 내려가 직전 봉 종가가 224선 아래 -> 가격이 다시 224선 위로 올라오는 순간
          백테스트: 봉 고가 >= 224선 -> 체결 max(시가, 224선) / 실시간: 현재가 >= 224선 -> 그 가격
  confirm 224 지지 확인: 조정 저점이 224선 -3%~+2% 안 + 저점 뒤 양봉이 224선 위·봉 위쪽 30% 안에서 마감 + 거래량 증가
          백테스트: 다음 봉 시가 / 실시간: 봉 마감 직후 현재가
  모두: 조정폭 depth_min~depth_max (기록 10~50%, 버전별 범위는 설정), 당일 누적 거래량 >= min_cum_volume, 진입가 >= min_price
[2026-12-04] 처음 백테스트(scratchpad)는 터치 봉 시가 매수·터치 봉 고가 익절을 인정해 미래 데이터가 섞였음 -> 이 파일에서 바로잡음
"""
import copy
import json
import os

import numpy as np
import pandas as pd

import fl_core as FC

CONFIG_FILE = os.path.join(FC.HERE, "cz_config.json")
CZ_DEFAULTS = {
    "bar_min": 5,
    "ma_len": 224,
    "ma_type": "sma",
    "surge_min_pct": 30.0,
    "depth_min_pct": 10.0,          # 신호로 기록하는 조정폭 범위 (버전별 범위는 variants filter)
    "depth_max_pct": 50.0,
    "vol_boom_mult": 2.0,
    "vol_dry_ratio": 0.7,
    "min_pb_bars": 1,               # 터치 전에 끝난 조정 봉 수 하한
    "touch_from_above": True,       # 직전 봉 종가가 224선 위일 때만 터치로 봄
    "first_touch_only": True,       # 고점 뒤 이미 224선에 닿은 적 있으면 터치 아님
    "confirm_lo": 0.97,
    "confirm_hi": 1.02,
    "confirm_close_pos": 0.7,
    "min_cum_volume": 500000,
    "min_price": 0.5,
}
KINDS = ("touch", "reclaim", "confirm")
KIND_KO = {"touch": "224 터치", "reclaim": "224 회복", "confirm": "224 지지 확인"}


def cz_cfg(cfg):
    c = dict(CZ_DEFAULTS)
    c.update({k: v for k, v in (cfg or {}).items() if not str(k).startswith("_")})
    return c


def load_config(path=CONFIG_FILE):
    """cz_config.json -> 시간표·비용은 fl_core 기본값 위에, pattern 은 CZ_DEFAULTS 위에.
    research = bf_research.Research 가 읽는 모양 (버전·수수료·확인 주기)"""
    with open(path, encoding="utf-8") as f:
        user = json.load(f)
    cfg = copy.deepcopy(FC.DEFAULTS)
    for k, v in user.items():
        if not k.startswith("_") and k not in ("pattern", "variants"):
            cfg[k] = v
    cfg["pattern"] = cz_cfg(user.get("pattern"))
    cfg["research"] = dict(enabled=True, fee_pct=float(user.get("fee_pct", 0.1)), tick_sec=float(user.get("tick_sec", 4)),
                           price_ranges=[], variants=user["variants"])
    return cfg


def regular_5m(raw):
    """원본 5분봉 -> 정규장 봉만 (뉴욕 시각, 중복 제거, 거래량 빈칸 0). 여러 날 그대로"""
    cols = ["Open", "High", "Low", "Close", "Volume"]
    if raw is None or len(raw) == 0:
        return pd.DataFrame(columns=cols)
    df = raw.dropna(subset=["Close"]).copy()
    idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
    df.index = idx.tz_convert(FC.ET_S)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    m = df.index.hour * 60 + df.index.minute
    df = df[(m >= 570) & (m < 960) & (df.index.second == 0) & (df.index.minute % 5 == 0)][cols].astype(float)
    df["Volume"] = df["Volume"].fillna(0)
    return df


def day_arrays(df5, d, cfg, cut=None):
    """여러 날 정규장 5분봉 -> 거래일 d 의 배열 묶음. cut 이 있으면 cut 까지 '끝난' 봉만 (실시간).
    224선이 안 되면(이전 봉 부족)·전날 봉이 없으면 None"""
    c = cz_cfg(cfg)
    if df5 is None or df5.empty:
        return None
    if cut is not None:
        df5 = df5[df5.index + pd.Timedelta(minutes=c["bar_min"]) <= cut]
    dd = np.array(df5.index.date)
    sel = np.where(dd == d)[0]
    if len(sel) == 0 or sel[0] < c["ma_len"] - 1:
        return None
    C = df5["Close"].to_numpy(float)
    s = pd.Series(C)
    ma = (s.rolling(c["ma_len"]).mean() if c["ma_type"] == "sma" else s.ewm(span=c["ma_len"], adjust=False).mean()).to_numpy()
    prev = sorted(set(dd[dd < d]))
    if not prev:
        return None
    pv = float(df5["Volume"].to_numpy(float)[dd == prev[-1]].mean())
    a, b = sel[0], sel[-1] + 1
    v = df5["Volume"].to_numpy(float)[a:b]
    return dict(o=df5["Open"].to_numpy(float)[a:b], h=df5["High"].to_numpy(float)[a:b], l=df5["Low"].to_numpy(float)[a:b],
                c=C[a:b], v=v, t=df5.index[a:b], ma=ma[a:b], ma_prev=ma[a - 1:b - 1], pv=pv, cumv=np.cumsum(v), n=b - a)


class Walker:
    """봉을 하나씩 넘기며 C자리 구조 추적
    setup(i) / setup_up(i) = 봉 i 가 진행 중일 때 터치 / 회복 매수 준비 (i 이전 봉만 사용, i == n 이면 지금 진행 중인 봉)
    close(i) = 봉 i 마감 처리 (새 고점·조정 저점 갱신) + 그 봉에서 난 지지 확인 신호"""

    def __init__(self, D, cfg):
        self.D, self.c = D, cz_cfg(cfg)
        self.H, self.hi, self.Lpb, self.lpi, self.min_ratio, self.done = -1.0, -1, None, None, 9.0, set()
        self.touched = False                                        # 고점 뒤 어떤 봉이든 그 봉의 224선에 닿았나

    def _base(self):
        """고점·급등 정보 (급등 구간 = L0 ~ 고점 봉). 1차 급등 미달이면 None"""
        D, c = self.D, self.c
        if self.hi < 0:
            return None
        l, v = D["l"], D["v"]
        L0i = int(np.argmin(l[:self.hi + 1]))
        L0 = float(l[L0i])
        if L0 <= 0 or self.H / L0 - 1 < c["surge_min_pct"] / 100:
            return None
        sv = float(v[L0i:self.hi + 1].mean())
        return dict(H=float(self.H), L0=L0, surge=(self.H / L0 - 1) * 100, surge_vol=sv, prev_vol=D["pv"],
                    vol_boom=bool(D["pv"] > 0 and sv >= c["vol_boom_mult"] * D["pv"]), t_peak=FC.iso(D["t"][self.hi]))

    def _level(self, i):
        D = self.D
        return float(D["ma_prev"][i] if i < D["n"] else D["ma"][D["n"] - 1])

    def _arm(self, i, kind, lvl):
        D, c = self.D, self.c
        if D["cumv"][i - 1] < c["min_cum_volume"]:
            return None
        b = self._base()
        if b is None:
            return None
        Lpb = self.Lpb if self.Lpb is not None else self.H
        pbv = float(D["v"][self.hi + 1:i].mean()) if i > self.hi + 1 else float("nan")
        return dict(b, kind=kind, level=lvl, Lpb=float(Lpb), pb_vol=pbv, vol_dry=bool(pbv <= c["vol_dry_ratio"] * b["surge_vol"]),
                    cum_vol=float(D["cumv"][i - 1]))

    def setup(self, i):
        """봉 i 진행 중 224 터치 매수 준비 (조건이 안 되면 None). 실제 조정폭은 터치 가격으로 entry()"""
        D, c = self.D, self.c
        if "touch" in self.done or i < 1 or i > D["n"] or self.hi < 0 or i - self.hi - 1 < c["min_pb_bars"]:
            return None
        if self.Lpb is None and c["min_pb_bars"] > 0:
            return None
        lvl = self._level(i)
        if not (lvl == lvl) or lvl <= 0 or lvl >= self.H:
            return None
        if c["touch_from_above"] and not D["c"][i - 1] > lvl:
            return None
        if self.touched and c["first_touch_only"]:
            return None
        return self._arm(i, "touch", lvl)

    def setup_up(self, i):
        """봉 i 진행 중 224 회복 매수 준비: 고점 뒤 224선 아래로 내려가 직전 봉 종가가 224선 아래"""
        D = self.D
        if "reclaim" in self.done or i < 1 or i > D["n"] or self.hi < 0 or self.Lpb is None or i - self.hi - 1 < 1:
            return None
        lvl = self._level(i)
        if not (lvl == lvl) or lvl <= 0 or lvl >= self.H or not D["c"][i - 1] < lvl:
            return None
        return self._arm(i, "reclaim", lvl)

    def entry(self, s, px):
        """터치·회복 가격 px 로 최종 확인 -> 신호 dict 또는 None (조정폭·가격 하한). 조정폭은 터치 가격까지 포함"""
        c = self.c
        dep = (s["H"] - min(s["Lpb"], px)) / s["H"] * 100
        if not (c["depth_min_pct"] <= dep <= c["depth_max_pct"]) or px < c["min_price"]:
            return None
        return dict(s, depth=dep, px=float(px))

    def close(self, i):
        """봉 i 마감: 상태 갱신 + 지지 확인 신호 목록 (다음 봉 시가 매수)"""
        D, c = self.D, self.c
        o, h, l, cl, v = D["o"][i], D["h"][i], D["l"][i], D["c"][i], D["v"]
        if h > self.H:
            self.H, self.hi, self.Lpb, self.lpi, self.min_ratio, self.done = h, i, None, None, 9.0, set()
            self.touched = False
            return []
        if self.Lpb is None or l < self.Lpb:
            self.Lpb, self.lpi = l, i
        lv = D["ma_prev"][i]
        if lv == lv and lv > 0:
            self.min_ratio = min(self.min_ratio, l / lv)
            self.touched = self.touched or l <= lv
        if "confirm" in self.done or i <= self.lpi:
            return []
        ma = D["ma"][i]
        rng = h - l
        if not (c["confirm_lo"] <= self.min_ratio <= c["confirm_hi"] and cl > o and ma == ma and cl > ma and rng > 0
                and cl >= l + c["confirm_close_pos"] * rng and v[i] > v[i - 1]):
            return []
        dep = (self.H - self.Lpb) / self.H * 100
        if not (c["depth_min_pct"] <= dep <= c["depth_max_pct"]) or D["cumv"][i] < c["min_cum_volume"] or cl < c["min_price"]:
            return []
        b = self._base()
        if b is None:
            return []
        pbv = float(v[self.hi + 1:self.lpi + 1].mean())
        self.done.add("confirm")
        return [dict(b, kind="confirm", level=float(ma), Lpb=float(self.Lpb), pb_vol=pbv,
                     vol_dry=bool(pbv <= c["vol_dry_ratio"] * b["surge_vol"]), cum_vol=float(D["cumv"][i]),
                     depth=dep, px=float(cl), min_ratio=round(self.min_ratio, 4))]


def walk(Wk):
    """봉을 차례로 넘기며 (봉 번호, 종류, 신호 또는 None, 봉 안 체결 기준가, 고점 시각) 를 냄
    터치·회복 = 그 봉 안 (고점마다 처음 한 번, 조정폭·가격이 안 맞으면 신호 None 이지만 그 고점은 끝)
    지지 확인 = 그 봉 마감 (다음 봉에서 매수)"""
    D = Wk.D
    o, h, l = D["o"], D["h"], D["l"]
    for i in range(D["n"]):
        s = Wk.setup(i)
        if s and l[i] <= s["level"] and h[i] <= s["H"]:
            Wk.done.add("touch")
            E = min(o[i], s["level"])
            yield i, "touch", Wk.entry(s, E), E, s["t_peak"]
        s = Wk.setup_up(i)
        if s and h[i] >= s["level"]:
            Wk.done.add("reclaim")
            E = max(o[i], s["level"])
            yield i, "reclaim", Wk.entry(s, E), E, s["t_peak"]
        for x in Wk.close(i):
            yield i, "confirm", x, None, x["t_peak"]


def scan_day(D, cfg, buy_end=None):
    """하루 전체 (백테스트): 신호 목록. 신호마다 k = 진입 봉, E_raw = 체결 기준가 (슬리피지 전), t = 진입 시각"""
    out = []
    t, o = D["t"], D["o"]
    for i, kind, x, E, _ in walk(Walker(D, cfg)):
        if x is None:
            continue
        k, E = (i + 1, o[i + 1] if i + 1 < D["n"] else None) if kind == "confirm" else (i, E)
        if E is None or (buy_end is not None and t[k] >= buy_end):
            continue
        out.append(dict(x, k=k, E_raw=float(E), t=FC.iso(t[k])))
    return out


def live_state(D, cfg):
    """실시간: 끝난 봉 전부로 상태를 만든 뒤
    -> (마지막 봉에서 난 지지 확인 신호들, {종류: 지금 진행 중인 봉의 매수 준비}, 지나간 봉에서 이미 일어난 (고점, 종류), Walker)
    지나간 봉 안에서 이미 난 터치·회복은 놓친 것으로 보고 다시 사지 않음"""
    Wk = Walker(D, cfg)
    last, past = [], set()
    for i, kind, x, _, t_peak in walk(Wk):
        if kind == "confirm":
            if i == D["n"] - 1:
                last.append(x)
        else:
            past.add((t_peak, kind))
    n = D["n"]
    arms = {k: s for k, s in (("touch", Wk.setup(n)), ("reclaim", Wk.setup_up(n))) if s}
    return last, arms, past, Wk
