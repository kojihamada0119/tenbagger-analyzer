"""1ヶ月・3ヶ月・6ヶ月・12ヶ月のチャートから「買いタイミングスコア」を計算する。

考え方: 長期（6〜12ヶ月）は上昇トレンドが続いていて、短期（1ヶ月）は過熱しておらず
押し目にある状態を高く評価する。10倍株スコア（良い会社か）とは別の「今買う時期か」の指標。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

# 期間ごとの重み（合計100）
FRAME_WEIGHTS = {"12M": 35, "6M": 25, "3M": 20, "1M": 20}
FRAME_LABELS = {"1M": "1ヶ月", "3M": "3ヶ月", "6M": "6ヶ月", "12M": "12ヶ月"}
FRAME_DAYS = {"1M": 21, "3M": 63, "6M": 126, "12M": 252}  # 営業日数の目安
# チャートに表示する移動平均線（日数）
FRAME_MAS = {"1M": [5, 20], "3M": [20, 50], "6M": [50, 100], "12M": [50, 200]}

# 判定する期間（保有予定の期間）ごとの重み。短い期間ほど直近（1ヶ月）の過熱・押し目を、
# 長い期間ほど長期トレンド（12ヶ月）を重く見る。既定の FRAME_WEIGHTS（スクリーニングで使う
# 総合スコア）とは別に、個別銘柄ページで選ぶ。
# 3ヶ月スコアは押し目で一時的に下がるため、3M 判定でも 3M の重みは小さめにしている
# （大きくすると、押し目が過熱より低く出る）。合成パターン（押し目・過熱・もみ合い・下落）で
# 順位が崩れないことを確認済み。重みを変えたら同じ確認をすること
HORIZON_WEIGHTS = {
    "1M": {"1M": 45, "3M": 25, "6M": 15, "12M": 15},
    "3M": {"1M": 30, "3M": 15, "6M": 25, "12M": 30},
    "6M": {"1M": 20, "3M": 15, "6M": 30, "12M": 35},
}

BUY, HOLD, AVOID = "買い候補", "様子見", "見送り"


@dataclass
class FrameResult:
    score: float | None
    reasons: list[str] = field(default_factory=list)
    values: dict[str, float | None] = field(default_factory=dict)


@dataclass
class TimingResult:
    total: float | None
    verdict: str
    frames: dict[str, FrameResult]
    indicators: dict[str, float | None]
    note: str = ""
    horizon: str = ""  # 判定期間（"1M"/"3M"/"6M"）。総合スコアなら空
    raw_total: float | None = None  # 上限ルールを適用する前の加重平均
    weights: dict[str, float] = field(default_factory=lambda: dict(FRAME_WEIGHTS))


def _lin(x: float, lo: float, hi: float) -> float:
    if hi == lo:
        return 0.0
    return max(0.0, min(100.0, (x - lo) / (hi - lo) * 100))


def _avg(vals: list[float | None]) -> float | None:
    v = [x for x in vals if x is not None and not math.isnan(x)]
    return sum(v) / len(v) if v else None


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:+.1f}%"


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder の RSI。"""
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = gain / loss.replace(0, float("nan"))
    out = 100 - 100 / (1 + rs)
    return out.fillna(100.0).where(loss.notna())


def _ret(close: pd.Series, days: int) -> float | None:
    if len(close) <= days:
        return None
    base = close.iloc[-days - 1]
    return float(close.iloc[-1] / base - 1) if base > 0 else None


def _rsi_score(r: float) -> float:
    """RSI 40〜55（過熱していない押し目）で満点。買われすぎほど減点、売られすぎは中程度。"""
    if r <= 25:
        return 40.0
    if r < 40:
        return 40 + (r - 25) / 15 * 60
    if r <= 55:
        return 100.0
    if r <= 70:
        return 100 - (r - 55) / 15 * 60
    if r <= 80:
        return 40 - (r - 70) / 10 * 40
    return 0.0


def _drawdown_score(dd: float) -> float:
    """直近1ヶ月高値からの下落率。-5〜-12% の押し目で満点、高値圏は中立、急落は低評価。"""
    d = -dd  # 下落幅（正の値）
    if d < 0.05:
        return 50 + d / 0.05 * 50
    if d <= 0.12:
        return 100.0
    if d <= 0.25:
        return 100 - (d - 0.12) / 0.13 * 80
    return 20.0


# ---------------------------------------------------------------- 期間別の評価
def _frame_12m(close: pd.Series) -> FrameResult:
    r = FrameResult(None)
    ret = _ret(close, FRAME_DAYS["12M"])
    ma200 = close.rolling(200).mean()
    above = slope = None
    if ma200.notna().sum() >= 21:
        above = bool(close.iloc[-1] > ma200.iloc[-1])
        slope = float(ma200.iloc[-1] / ma200.iloc[-21] - 1)
    r.values = {"騰落率": ret, "200日線より上": above, "200日線の傾き(1ヶ月)": slope}
    parts = []
    if ret is not None:
        parts.append(_lin(ret, -0.20, 0.50))
        r.reasons.append(f"12ヶ月騰落率 {_pct(ret)}")
    if above is not None:
        parts.append(100.0 if above else 0.0)
        r.reasons.append("株価は200日線の上" if above else "株価は200日線の下")
    if slope is not None:
        parts.append(_lin(slope, -0.02, 0.03))
        r.reasons.append(f"200日線は{'上向き' if slope > 0 else '下向き'}（{_pct(slope)}/月）")
    r.score = _avg(parts)
    return r


def _frame_6m(close: pd.Series) -> FrameResult:
    r = FrameResult(None)
    ret = _ret(close, FRAME_DAYS["6M"])
    ma100 = close.rolling(100).mean()
    dev = float(close.iloc[-1] / ma100.iloc[-1] - 1) if ma100.notna().any() else None
    hh = hl = None
    if len(close) >= FRAME_DAYS["6M"]:
        w = close.iloc[-FRAME_DAYS["6M"]:]
        a, b = w.iloc[: len(w) // 2], w.iloc[len(w) // 2:]
        hh, hl = bool(b.max() > a.max()), bool(b.min() > a.min())
    r.values = {"騰落率": ret, "100日線からの乖離": dev, "高値の切り上げ": hh, "安値の切り上げ": hl}
    parts = []
    if ret is not None:
        parts.append(_lin(ret, -0.15, 0.30))
        r.reasons.append(f"6ヶ月騰落率 {_pct(ret)}")
    if dev is not None:
        parts.append(_lin(dev, -0.10, 0.10))
        r.reasons.append(f"100日線から {_pct(dev)}")
    if hh is not None:
        parts.append((50.0 if hh else 0.0) + (50.0 if hl else 0.0))
        r.reasons.append(f"高値{'切り上げ' if hh else '切り下げ'}・安値{'切り上げ' if hl else '切り下げ'}")
    r.score = _avg(parts)
    return r


def _frame_3m(close: pd.Series, volume: pd.Series | None) -> FrameResult:
    r = FrameResult(None)
    ret = _ret(close, FRAME_DAYS["3M"])
    ma50 = close.rolling(50).mean()
    dev = float(close.iloc[-1] / ma50.iloc[-1] - 1) if ma50.notna().any() else None
    vol_ratio = None
    if volume is not None and len(close) > FRAME_DAYS["3M"]:
        c = close.iloc[-FRAME_DAYS["3M"] - 1:]
        v = volume.iloc[-FRAME_DAYS["3M"] - 1:]
        chg = c.diff().iloc[1:]
        v = v.iloc[1:]
        up, down = v[chg > 0].mean(), v[chg < 0].mean()
        if up and down and not math.isnan(up) and not math.isnan(down) and down > 0:
            vol_ratio = float(up / down)
    r.values = {"騰落率": ret, "50日線からの乖離": dev, "上昇日/下落日の出来高比": vol_ratio}
    parts = []
    if ret is not None:
        parts.append(_lin(ret, -0.10, 0.20))
        r.reasons.append(f"3ヶ月騰落率 {_pct(ret)}")
    if dev is not None:
        parts.append(_lin(dev, -0.08, 0.08))
        r.reasons.append(f"50日線から {_pct(dev)}")
    if vol_ratio is not None:
        parts.append(_lin(vol_ratio, 0.7, 1.5))
        r.reasons.append(f"上昇日の出来高は下落日の {vol_ratio:.2f} 倍"
                         + ("（買いが優勢）" if vol_ratio > 1.1 else "（売りが優勢）" if vol_ratio < 0.9 else ""))
    r.score = _avg(parts)
    return r


def _frame_1m(close: pd.Series) -> FrameResult:
    r = FrameResult(None)
    rsi_v = rsi(close).iloc[-1] if len(close) > 15 else None
    rsi_v = None if rsi_v is None or math.isnan(rsi_v) else float(rsi_v)
    ma20 = close.rolling(20).mean()
    dev = float(close.iloc[-1] / ma20.iloc[-1] - 1) if ma20.notna().any() else None
    dd = None
    if len(close) >= FRAME_DAYS["1M"]:
        dd = float(close.iloc[-1] / close.iloc[-FRAME_DAYS["1M"]:].max() - 1)
    r.values = {"RSI(14)": rsi_v, "20日線からの乖離": dev, "1ヶ月高値からの下落率": dd,
                "騰落率": _ret(close, FRAME_DAYS["1M"])}
    parts = []
    if rsi_v is not None:
        parts.append(_rsi_score(rsi_v))
        state = "買われすぎ" if rsi_v >= 70 else "売られすぎ" if rsi_v <= 30 else "中立〜押し目" if rsi_v <= 55 else "やや強い"
        r.reasons.append(f"RSI {rsi_v:.0f}（{state}）")
    if dev is not None:
        parts.append(max(0.0, 100 - abs(dev) / 0.10 * 100))
        r.reasons.append(f"20日線から {_pct(dev)}" + ("（上に離れすぎ）" if dev > 0.08 else ""))
    if dd is not None:
        parts.append(_drawdown_score(dd))
        r.reasons.append(f"1ヶ月高値から {_pct(dd)}")
    r.score = _avg(parts)
    return r


# ---------------------------------------------------------------- 総合
def timing_score(history: pd.DataFrame | None, weights: dict[str, float] | None = None) -> TimingResult:
    w = weights or FRAME_WEIGHTS
    if history is None or history.empty or "Close" not in history:
        return TimingResult(None, "—", {}, {}, "株価データがありません")
    close = pd.to_numeric(history["Close"], errors="coerce").dropna()
    volume = pd.to_numeric(history["Volume"], errors="coerce") if "Volume" in history else None
    if volume is not None:
        volume = volume.reindex(close.index)
    if len(close) < 30:
        return TimingResult(None, "—", {}, {}, "株価データが少なすぎます（上場直後など）")

    frames = {
        "12M": _frame_12m(close),
        "6M": _frame_6m(close),
        "3M": _frame_3m(close, volume),
        "1M": _frame_1m(close),
    }
    used = {k: f.score for k, f in frames.items() if f.score is not None and w.get(k, 0) > 0}
    if not used:
        return TimingResult(None, "—", frames, {}, "指標を計算できませんでした")
    total = sum(s * w[k] for k, s in used.items()) / sum(w[k] for k in used)
    raw_total = round(total, 1)

    note = ""
    f12 = frames["12M"].values
    # 長期の下落トレンド（200日線の下 かつ 200日線が下向き）は「見送り」に抑える
    if f12.get("200日線より上") is False and (f12.get("200日線の傾き(1ヶ月)") or 0) < 0:
        if total >= 40:
            note = "長期の下落トレンド（200日線の下かつ下向き）のため、判定を「見送り」に抑えています"
        total = min(total, 39.0)
    # 短期の過熱（RSI 70以上 または 20日線から+10%以上）は「様子見」に抑える
    f1 = frames["1M"].values
    rsi_v, dev20 = f1.get("RSI(14)"), f1.get("20日線からの乖離")
    if (rsi_v is not None and rsi_v >= 70) or (dev20 is not None and dev20 >= 0.10):
        if total >= 70:
            note = (note + " / " if note else "") + "短期的に過熱しているため、判定を「様子見」に抑えています（押し目待ち）"
        total = min(total, 69.0)
    if len(used) < len(frames):
        missing = [FRAME_LABELS[k] for k in frames if k not in used]
        note = (note + " / " if note else "") + f"データ不足のため {'・'.join(missing)} を除いて計算"

    total = round(total, 1)
    verdict = BUY if total >= 70 else HOLD if total >= 40 else AVOID

    indicators = {
        "株価": float(close.iloc[-1]),
        **{f"{FRAME_LABELS[k]}騰落率": frames[k].values.get("騰落率") for k in ("1M", "3M", "6M", "12M")},
        "RSI(14)": frames["1M"].values.get("RSI(14)"),
        "20日線からの乖離": frames["1M"].values.get("20日線からの乖離"),
        "50日線からの乖離": frames["3M"].values.get("50日線からの乖離"),
        "100日線からの乖離": frames["6M"].values.get("100日線からの乖離"),
        "200日線より上": f12.get("200日線より上"),
        "200日線の傾き(1ヶ月)": f12.get("200日線の傾き(1ヶ月)"),
        "1ヶ月高値からの下落率": frames["1M"].values.get("1ヶ月高値からの下落率"),
        "上昇日/下落日の出来高比(3ヶ月)": frames["3M"].values.get("上昇日/下落日の出来高比"),
    }
    return TimingResult(total, verdict, frames, indicators, note, weights=dict(w), raw_total=raw_total)


def horizon_score(history: pd.DataFrame | None, horizon: str) -> TimingResult:
    """判定期間（1M/3M/6M）に合わせた重みで買いタイミングを判定する。"""
    t = timing_score(history, HORIZON_WEIGHTS[horizon])
    t.horizon = horizon
    t.weights = dict(HORIZON_WEIGHTS[horizon])
    return t


def recent_scores(history: pd.DataFrame | None, horizon: str, days: int = 21) -> pd.Series:
    """直近 days 営業日それぞれの終値時点で判定した場合のスコア（古い→新しい順、日付インデックス）。"""
    if history is None or history.empty:
        return pd.Series(dtype=float)
    out: dict = {}
    for i in range(min(days, len(history) - 30)):
        h = history.iloc[: len(history) - i]
        out[h.index[-1]] = horizon_score(h, horizon).total
    return pd.Series(out, dtype=float).sort_index()


def basis_rows(t: TimingResult) -> list[dict]:
    """スコアの根拠: 期間ごとの点数・重み・総合点への寄与・理由。"""
    used = {k: f.score for k, f in t.frames.items() if f.score is not None and t.weights.get(k, 0) > 0}
    wsum = sum(t.weights[k] for k in used) or 1
    rows = []
    for k in ("1M", "3M", "6M", "12M"):
        f = t.frames.get(k)
        sc = None if f is None else f.score
        rows.append({
            "期間": FRAME_LABELS[k],
            "点数": None if sc is None else round(sc),
            "重み": t.weights.get(k, 0),
            "寄与": None if k not in used else round(used[k] * t.weights[k] / wsum, 1),
            "根拠": "、".join(f.reasons) if f and f.reasons else "データ不足",
        })
    return rows


def basis_summary(t: TimingResult) -> str:
    """表の1セルに収まる短い根拠（期間別の点数と、上限ルールの適用有無）。"""
    if t.total is None:
        return t.note or "計算できませんでした"
    parts = [f"{FRAME_LABELS[k]}{f.score:.0f}点" for k, f in t.frames.items() if f.score is not None]
    s = "・".join(reversed(parts))  # 1ヶ月 → 12ヶ月の順
    rsi_v = t.frames["1M"].values.get("RSI(14)") if "1M" in t.frames else None
    dd = t.frames["1M"].values.get("1ヶ月高値からの下落率") if "1M" in t.frames else None
    extra = []
    if rsi_v is not None:
        extra.append(f"RSI {rsi_v:.0f}")
    if dd is not None:
        extra.append(f"1ヶ月高値から {_pct(dd)}")
    if t.frames.get("12M") and t.frames["12M"].values.get("200日線より上") is not None:
        extra.append("200日線の上" if t.frames["12M"].values["200日線より上"] else "200日線の下")
    if extra:
        s += f"（{'、'.join(extra)}）"
    if t.raw_total is not None and t.total < t.raw_total:
        s += f" ※上限ルールで {t.raw_total:.0f}→{t.total:.0f}点"
    return s


VERDICT_ICON = {BUY: "🟢", HOLD: "🟡", AVOID: "🔴", "—": "⚪"}


def indicators_for_prompt(t: TimingResult) -> dict:
    out: dict[str, str] = {}
    for k, v in t.indicators.items():
        if v is None:
            out[k] = "—"
        elif isinstance(v, bool):
            out[k] = "はい" if v else "いいえ"
        elif "RSI" in k or "株価" in k or "出来高比" in k:
            out[k] = f"{v:,.2f}"
        else:
            out[k] = _pct(v)
    if t.horizon:
        out["判定期間"] = f"{FRAME_LABELS[t.horizon]}（この期間で保有する前提で判定）"
    out["買いタイミングスコア"] = f"{t.total} / 100（{t.verdict}）"
    for k, f in t.frames.items():
        out[f"{FRAME_LABELS[k]}スコア"] = "—" if f.score is None else f"{f.score:.0f}"
    return out
