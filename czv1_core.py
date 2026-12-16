# -*- coding: utf-8 -*-
"""
czv1_core.py - C자리 V1.0 판단 (2026-12-12 사용자 스펙: '매집 중 선진입 → 2차 급등 → 3분봉 추세 전환 익절',
'전날 급등했던 친구들도 기억해야대'). 백테스트 czv1_backtest.py 와 모의 (vw_live.py CZPaper) 가 같은 함수를 씀.
예전 C자리 (cz_core.py, 5분봉 224선) 와는 다른 전략.

[기억] 급등일 D = 전 거래일: 종가가 그 전날 종가 +surge_min_pct (30%) 이상 · 종가 $min_price 이상 · 거래대금 $surge_min_dollar 이상
       -> 다음 거래일 T 에 C자리 감시 (memory_days 1 = 전날 급등만)
[프리장 급등] (12/13~, cz.pre) T 의 프리장 (04:00~09:30) 고가가 전날 종가 +surge_min_pct 이상인 종목도 감시 (전날 급등이면 전날 것 우선).
       급등폭 S = 전날 종가 (고점 전 프리장 저가가 더 낮으면 그 값) -> H = 프리장 고가. 고점 뒤 프리장 봉도 지지 저점에 넣음.
       야후 프리장 거래량은 0 -> 거래량 평균 낼 봉 (vol_avg_bars) 이 다 정규장 봉일 때부터 진입 판단 (3분봉 10:00~)
[급등폭] 급등일 정규장 1분봉: 고점 H (첫 번째 최고가 봉) · 급등 시작 S = min(전전날 종가, 고점 전 최저가)
       (갭으로 시작했으면 S = 전전날 종가, 시각 = 개장) · 급등 시간 Ts = S 시각 -> H 시각 (분)
       반값 M = S + (H - S) x retrace_pct (50%)
[C자리] 3분봉 (09:30 기준), 고점 봉 다음 봉부터: 지지 저점 L = 최저가 (처음 찍은 봉 시각 tL)
       L <= M (급등폭 50% 이상 되돌림) · L >= S (급등을 다 까먹지 않음) · 고점 H 를 넘으면 그날 패턴 끝
       매집 시간 Ta = tL -> 지금 (장 시간 분, 하루 넘어가면 급등일 마감까지 + T 개장부터)
[진입] T 의 끝난 3분봉 k (판단은 k 까지 끝난 봉만):
       ① 가격이 매집 구간 안: 종가 <= M (2차 급등 돌파 전)   ② 지지 유지: 저가 >= k 전까지의 L
       ③ 거래량: k 봉 >= 직전 vol_avg_bars 개 평균 x vol_mult   ④ 가격: 종가 >= 시가 · 종가 >= 직전 종가 (상승 또는 하락 멈춤),
          pa 'buy' 면 + 봉 위쪽 절반에서 마감 (매수세 - 거래량만 튀고 밀린 봉과 구분)
       ⑤ Ta / Ts >= time_ratio_min   ⑥ T 누적 거래대금 >= min_cum_dollar · 종가 >= min_price
       -> 다음 봉 시가 (모의: 봉 마감 직후 현재가) 매수. 종목당 하루 max_entries_per_ticker 번
[청산] 손절 = max(L x (1 - sl_buffer_pct), 체결가 x (1 - max_risk_pct)) (지지선 붕괴)
       +arm_pct (10%) 닿기 전: 손절·마감만 (익절 신호 대기)
       +10% 닿은 뒤 3분봉 하락 전환 (exit) -> 다음 봉 시가 (모의: 봉 마감 직후 현재가):
         prev_low 종가 < 직전 봉 저가 · red1 음봉 · red2 음봉 2개 연속 · ema 종가 < 3분봉 EMA(ema_len) ·
         lower 고가·저가 모두 직전 봉보다 낮음 · trail 최고가 대비 -trail_pct% (봉 안) · tp +10% 바로 익절 (비교용)
       뉴욕 flat (15:58) 정리
"""
import numpy as np
import pandas as pd

CV_DEFAULTS = {
    "title": "🎯 C자리 +10",
    "surge_min_pct": 30.0,
    "memory_days": 1,
    "min_price": 1.0,
    "surge_min_dollar": 5_000_000,
    "retrace_pct": 50.0,
    "bar_min": 3,
    "vol_avg_bars": 10,
    "vol_mult": 1.5,
    "time_ratio_min": 0.5,
    "pa": "buy",
    "min_cum_dollar": 500_000,
    "sl_buffer_pct": 1.0,
    "max_risk_pct": 10.0,
    "arm_pct": 10.0,
    "exit": "prev_low",
    "trail_pct": 5.0,
    "ema_len": 9,
    "max_entries_per_ticker": 1,
}
EXITS = ("tp", "prev_low", "red1", "red2", "ema", "lower", "trail")


def cv_cfg(cfg):
    """vw_config.json 의 cz 항목 (없으면 기본값)"""
    return {**CV_DEFAULTS, **{k: v for k, v in (cfg.get("cz") or {}).items() if not k.startswith("_") and k != "variants"}}


def to_bars(m1, n=3):
    """정규장 1분봉 -> n분봉 (09:30 기준, 시각 = 봉 시작). 거래 없는 칸은 뺌"""
    if m1 is None or not len(m1):
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    g = m1.resample(f"{n}min", label="left", closed="left")
    out = pd.DataFrame({"Open": g["Open"].first(), "High": g["High"].max(), "Low": g["Low"].min(),
                        "Close": g["Close"].last(), "Volume": g["Volume"].sum()})
    return out.dropna(subset=["Close"])


def is_surge(close_d, close_prev, dollar_d, P):
    return (close_prev > 0 and close_d >= close_prev * (1 + P["surge_min_pct"] / 100) and close_d >= P["min_price"]
            and dollar_d >= P["surge_min_dollar"])


def prev_trading_day(d, market_hours):
    """d 전 거래일 (market_hours(date) 가 None 이면 휴장)"""
    x = pd.Timestamp(d) - pd.Timedelta(days=1)
    while not market_hours(x.date()):
        x -= pd.Timedelta(days=1)
    return x.date()


def memory_from_quotes(quotes, uni, day, P, epoch_date):
    """야후 '+30% 이상' 검색 결과 (장 전이면 전날 장 기준) -> {종목: dict(pc, close, chg, dollar)} - 그 날 급등 기억"""
    out = {}
    for x in quotes:
        s = x.get("symbol")
        if s not in uni or epoch_date(x.get("regularMarketTime")) != day:
            continue
        c, pc, vol = (x.get("regularMarketPrice") or 0, x.get("regularMarketPreviousClose") or 0, x.get("regularMarketVolume") or 0)
        if is_surge(c, pc, c * vol, P):
            out[s] = dict(pc=float(pc), close=float(c), chg=round((c / pc - 1) * 100, 1), dollar=float(c * vol))
    return out


def memory_from_daily(daily, day, P):
    """일봉 {종목: df} -> 그 날 급등 기억 (장 시작 뒤 재시작인데 기억 파일도 없을 때)"""
    out = {}
    for tk, df in daily.items():
        df = df.dropna(subset=["Close"])
        dates = [pd.Timestamp(x).date() for x in df.index]
        if day not in dates or dates.index(day) == 0:
            continue
        i = dates.index(day)
        c, pc = float(df["Close"].iat[i]), float(df["Close"].iat[i - 1])
        dol = c * float(df["Volume"].iat[i] or 0)
        if is_surge(c, pc, dol, P):
            out[tk] = dict(pc=pc, close=c, chg=round((c / pc - 1) * 100, 1), dollar=dol)
    return out


def post_peak_bars(m1_d, info, P):
    """급등일 1분봉 -> 고점 봉 다음 3분봉부터 (C자리 판단의 앞부분)"""
    bd = to_bars(m1_d, P["bar_min"])
    return bd[bd.index > info["tH"].floor(f"{P['bar_min']}min")]


def arrays(bars):
    """3분봉 DataFrame -> numpy dict (entry_check · reversal 이 쓰는 모양)"""
    B = {k: bars[c].to_numpy(float) for k, c in (("o", "Open"), ("h", "High"), ("l", "Low"), ("c", "Close"), ("v", "Volume"))}
    B["t"] = bars.index
    return B


def run_zone(B, info, P):
    """봉을 처음부터 넣어 Zone + B['L_prev'] (봉마다 그 봉 반영 전 지지 저점)"""
    z = Zone(info, P)
    B["L_prev"] = [z.push(B["t"][k], B["o"][k], B["h"][k], B["l"][k], B["c"][k]) for k in range(len(B["t"]))]
    return z


def surge_info(m1_d, pc, W_d):
    """급등일 정규장 1분봉 + 전전날 종가 -> dict(S, tS, H, tH, Ts, M 없음). 봉 없으면 None"""
    if m1_d is None or not len(m1_d):
        return None
    h, lo = m1_d["High"].to_numpy(float), m1_d["Low"].to_numpy(float)
    iH = int(np.nanargmax(h))
    H, tH = float(h[iH]), m1_d.index[iH]
    pre_lo = float(np.nanmin(lo[: iH + 1]))
    if pc <= pre_lo:
        S, tS = float(pc), W_d["open"]
    else:
        S = pre_lo
        tS = m1_d.index[int(np.flatnonzero(lo[: iH + 1] <= pre_lo)[0])]
    Ts = max(1.0, (tH - tS).total_seconds() / 60 + 1)
    return dict(S=S, tS=tS, H=H, tH=tH, Ts=Ts, pc=float(pc), d_open=W_d["open"], d_close=W_d["close"])


def pre_cfg(P):
    """프리장 급등 감시 설정 (12/13 사용자 '프리장에서 급등하고 내려오는 얘들도 감시'). 없으면 꺼짐"""
    return {"enabled": False, "live": False, "surge_min_pct": P.get("surge_min_pct", 30.0), "prefilter_pct": 3.0,
            **(P.get("pre") or {})}


def premarket_1m(raw, W_t):
    """원본 1분봉 (프리장 포함) -> 오늘 프리장 봉만 (뉴욕 04:00~09:30)"""
    import fl_core as FC
    return FC.regular_1m(raw, dict(open=W_t["open"] - pd.Timedelta(hours=5, minutes=30), close=W_t["open"]))


def pre_surge_info(pre, pc, W_t, surge_pct):
    """오늘 프리장 1분봉 + 전날 종가 -> 급등 info (pre=True) / 프리장 고가가 +surge_pct 안 되면 None.
    H = 프리장 최고가 (첫 번째 봉), S = min(전날 종가, 고점 전 프리장 최저가), 매집 시간은 그냥 시계 분 (d_close = 오늘 개장)"""
    if pre is None or not len(pre) or not pc or pc <= 0:
        return None
    h, lo = pre["High"].to_numpy(float), pre["Low"].to_numpy(float)
    iH = int(np.nanargmax(h))
    H, tH = float(h[iH]), pre.index[iH]
    if H < pc * (1 + surge_pct / 100):
        return None
    pre_lo = float(np.nanmin(lo[: iH + 1]))
    if pc <= pre_lo:
        S, tS = float(pc), pre.index[0]
    else:
        S, tS = pre_lo, pre.index[int(np.flatnonzero(lo[: iH + 1] <= pre_lo)[0])]
    Ts = max(1.0, (tH - tS).total_seconds() / 60 + 1)
    return dict(S=S, tS=tS, H=H, tH=tH, Ts=Ts, pc=float(pc), d_open=pre.index[0], d_close=W_t["open"], pre=True)


def pre_post_bars(pre, info, P):
    """프리장 1분봉 -> 고점 봉 다음 3분봉부터 (야후 프리장 거래량은 0 이라 거래량 0 으로 - 지지 저점 추적용)"""
    bd = to_bars(pre, P["bar_min"])
    bd = bd[bd.index > info["tH"].floor(f"{P['bar_min']}min")].copy()
    bd["Volume"] = 0.0
    return bd


def half(info, P):
    return info["S"] + (info["H"] - info["S"]) * P["retrace_pct"] / 100


def trade_min(t1, t2, info, W_t):
    """장 시간 분: 같은 날이면 차이, t1 이 급등일이면 (급등일 마감 - t1) + (t2 - T 개장)"""
    if t1 >= W_t["open"]:
        return (t2 - t1).total_seconds() / 60
    return ((info["d_close"] - t1).total_seconds() + (t2 - W_t["open"]).total_seconds()) / 60


class Zone:
    """고점 뒤 3분봉을 하나씩 넣으며 L·tL·패턴 깨짐을 추적 (백테스트 = 모의 같은 순서)"""

    def __init__(self, info, P):
        self.info, self.P = info, P
        self.M = half(info, P)
        self.L, self.tL, self.dead = None, None, None

    def push(self, t, o, h, l, c):
        """끝난 봉 하나 반영. 반영 전 L 을 돌려줌 (진입 판단의 '직전 지지 저점')"""
        L_prev = self.L
        if self.dead:
            return L_prev
        if h > self.info["H"]:
            self.dead = "고점 돌파 (2차 급등 시작 - 매집 진입 기회 지남)"
        if self.L is None or l < self.L:
            self.L, self.tL = float(l), t
        if self.L < self.info["S"]:
            self.dead = "급등 시작가 아래로 무너짐"
        return L_prev


def entry_check(zone, k, B, t_end, W_t, cum_dollar, P):
    """끝난 봉 k (B = 고점 뒤 3분봉 numpy dict: t o h l c v) 에서 매수 신호면 None, 아니면 이유 문자열.
    zone 은 k 까지 push 된 상태, L_prev = k 반영 전 L (B['L_prev'][k])"""
    if zone.dead:
        return zone.dead
    L_prev = B["L_prev"][k]
    if L_prev is None or zone.L is None:
        return "고점 뒤 봉 부족"
    o, h, l, c, v = B["o"][k], B["h"][k], B["l"][k], B["c"][k], B["v"][k]
    if zone.L > zone.M:
        return f"아직 급등폭 {P['retrace_pct']:g}% 안 내려옴"
    if c > zone.M:
        return "매집 구간 위 (돌파 뒤)"
    if l < L_prev:
        return "지지 저점 깨짐 (새 저점)"
    if P.get("entry") == "base":                                             # 12/16 C자리 매집: 거래량 봉 안 기다림
        return base_check(zone, k, B, t_end, W_t, cum_dollar, P)
    n = int(P["vol_avg_bars"])
    if k < n:
        return "거래량 평균 낼 봉 부족"
    if zone.info.get("pre") and B["t"][k - n] < W_t["open"]:                  # 프리장 급등: 거래량 평균은 정규장 봉으로만
        return "정규장 봉 부족 (프리장 거래량 없음)"
    avg = float(np.mean(B["v"][k - n:k]))
    if avg <= 0 or v < avg * P["vol_mult"]:
        return "거래량 증가 부족"
    if c < o or c < B["c"][k - 1]:
        return "거래량만 튀고 가격 안 오름"
    if P["pa"] == "buy" and h > l and (c - l) / (h - l) < 0.5:
        return "봉 아래쪽 마감 (매수세 약함)"
    ratio = trade_min(zone.tL, t_end, zone.info, W_t) / zone.info["Ts"]
    if ratio < P["time_ratio_min"]:
        return f"매집 시간 부족 ({ratio:.2f}배)"
    if cum_dollar < P["min_cum_dollar"] or c < P["min_price"]:
        return "거래대금·가격 부족"
    return None


def base_check(zone, k, B, t_end, W_t, cum_dollar, P):
    """C자리 매집 (12/16 사용자 '지지하고 한번 더 치기 전에 매집 구간에서 매매하고 기다리고'): entry_check 의 ①② (반값 아래 ·
    새 저점 아님) 다음에 - 지지 저점 L 이 base_hold_min 분 넘게 안 깨짐 · 종가가 L 위 base_near_pct % 안 (지지 근처) ·
    base_green 이면 양봉. 거래량 증가 봉은 안 기다림 (프리장 거래량 0 이어도 됨)"""
    c = B["c"][k]
    hold = trade_min(zone.tL, t_end, zone.info, W_t)
    if hold < float(P.get("base_hold_min", 30)):
        return f"지지 확인 중 ({hold:.0f}분 / {float(P.get('base_hold_min', 30)):g}분)"
    near = P.get("base_near_pct")
    if near is not None and c > zone.L * (1 + float(near) / 100):
        return f"지지에서 멂 (+{(c / zone.L - 1) * 100:.1f}%)"
    if P.get("base_green", True) and c < B["o"][k]:
        return "음봉 (지지 확인 안 됨)"
    if cum_dollar < P["min_cum_dollar"] or c < P["min_price"]:
        return "거래대금·가격 부족"
    return None


def reversal(kind, j, B, ema=None):
    """+10% 뒤 끝난 봉 j 가 하락 전환인가 (trail·tp 는 봉 안 가격이라 여기 아님)"""
    if j < 1:
        return False
    o, c, h, l = B["o"], B["c"], B["h"], B["l"]
    if kind == "prev_low":
        return c[j] < l[j - 1]
    if kind == "red1":
        return c[j] < o[j]
    if kind == "red2":
        return c[j] < o[j] and c[j - 1] < o[j - 1]
    if kind == "ema":
        return ema is not None and c[j] < ema[j]
    if kind == "lower":
        return h[j] < h[j - 1] and l[j] < l[j - 1]
    return False


def ema_of(closes, n):
    return pd.Series(closes).ewm(span=n, adjust=False).mean().to_numpy()


def stop_of(E, L, P):
    return max(L * (1 - P["sl_buffer_pct"] / 100), E * (1 - P["max_risk_pct"] / 100))
