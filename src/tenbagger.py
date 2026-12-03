"""10倍株（テンバガー）の特徴を定量スコアにするロジック。

過去のテンバガー研究でよく挙がる特徴:
小型 / 高い売上成長 / 成長の加速 / 利益率の改善 / 高い粗利率 /
成長に対する割安さ / 財務の健全性 / 経営陣の当事者意識 / 株価の上昇トレンド
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Factor:
    key: str
    label: str
    description: str
    default_weight: int


FACTORS: list[Factor] = [
    Factor("size", "小型", "時価総額が小さいほど10倍の余地が大きい（日本500億円・米国20億ドル未満で満点）", 15),
    Factor("growth", "売上成長", "売上CAGR・前年比が高い（年30%以上で満点）", 20),
    Factor("acceleration", "成長加速", "直近四半期の成長率が年次の成長率を上回っている", 10),
    Factor("profitability", "利益率改善", "営業利益率が改善している・黒字である", 10),
    Factor("gross_margin", "高粗利率", "粗利率が高くスケールしやすい（60%以上で満点）", 10),
    Factor("valuation", "割安さ", "PEG や 成長率あたりの PSR が低い", 10),
    Factor("health", "財務健全性", "自己資本比率が高く営業CFがプラス（増資リスクが低い）", 10),
    Factor("insider", "経営陣保有", "インサイダー（創業者など）の保有比率が高い（20%以上で満点）", 10),
    Factor("momentum", "株価トレンド", "52週高値に近く、200日移動平均線より上", 5),
]
FACTOR_LABELS = {f.key: f.label for f in FACTORS}
DEFAULT_WEIGHTS = {f.key: f.default_weight for f in FACTORS}

# 時価総額のしきい値（満点 / 0点）
SIZE_THRESHOLDS = {
    "JP": (5e10, 5e11),  # 500億円 / 5000億円
    "US": (2e9, 2e10),   # 20億ドル / 200億ドル
}


def _lin(x: float, lo: float, hi: float) -> float:
    """x が lo で 0点、hi で 100点になる線形スコア（lo > hi なら逆向き）。"""
    if hi == lo:
        return 0.0
    return max(0.0, min(100.0, (x - lo) / (hi - lo) * 100))


def _avg(vals: list[float | None]) -> float | None:
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def factor_scores(m: dict) -> dict[str, float | None]:
    """項目別スコア（0〜100、データ欠損は None）。"""
    s: dict[str, float | None] = {}

    # 小型（対数スケール）
    mc = m.get("market_cap")
    full, zero = SIZE_THRESHOLDS.get(m.get("market", "US"), SIZE_THRESHOLDS["US"])
    s["size"] = _lin(math.log10(mc), math.log10(zero), math.log10(full)) if mc and mc > 0 else None

    # 売上成長
    g = _avg([m.get("revenue_cagr"), m.get("revenue_yoy")])
    s["growth"] = _lin(g, 0.0, 0.30) if g is not None else None

    # 成長加速
    acc: list[float | None] = []
    if m.get("revenue_q_yoy") is not None and m.get("revenue_yoy") is not None:
        acc.append(_lin(m["revenue_q_yoy"] - m["revenue_yoy"], -0.10, 0.10))
    if m.get("revenue_yoy") is not None and m.get("revenue_yoy_prev") is not None:
        acc.append(_lin(m["revenue_yoy"] - m["revenue_yoy_prev"], -0.10, 0.10))
    s["acceleration"] = _avg(acc)

    # 利益率改善
    opm, opm_old = m.get("op_margin"), m.get("op_margin_old")
    prof: list[float | None] = []
    if opm is not None and opm_old is not None:
        prof.append(_lin(opm - opm_old, -0.05, 0.10) * 0.7 + (30.0 if opm > 0 else 0.0))
    elif opm is not None:
        prof.append(_lin(opm, -0.10, 0.20))
    s["profitability"] = _avg(prof)

    # 粗利率
    gm = m.get("gross_margin")
    s["gross_margin"] = _lin(gm, 0.10, 0.60) if gm is not None else None

    # 割安さ: PEG を優先し、なければ PSR ÷ 成長率(%)
    peg = m.get("peg")
    if peg is not None and peg > 0:
        s["valuation"] = _lin(peg, 3.0, 0.5)
    elif m.get("psr") and g and g > 0:
        s["valuation"] = _lin(m["psr"] / (g * 100), 0.5, 0.05)
    else:
        s["valuation"] = None

    # 財務健全性
    health: list[float | None] = []
    if m.get("equity_ratio") is not None:
        health.append(_lin(m["equity_ratio"], 0.10, 0.60))
    if m.get("ocf_latest") is not None:
        health.append(100.0 if m["ocf_latest"] > 0 else 0.0)
    s["health"] = _avg(health)

    # 経営陣保有
    ins = m.get("insider_pct")
    s["insider"] = _lin(ins, 0.0, 0.20) if ins is not None else None

    # 株価トレンド
    mom: list[float | None] = []
    if m.get("pct_of_52w_high") is not None:
        mom.append(_lin(m["pct_of_52w_high"], 0.5, 1.0))
    if m.get("above_ma200") is not None:
        mom.append(100.0 if m["above_ma200"] else 0.0)
    s["momentum"] = _avg(mom)

    return s


def score(m: dict, weights: dict[str, float] | None = None) -> tuple[float | None, dict[str, float | None], float]:
    """総合スコアを返す: (総合 0〜100, 項目別, データ網羅率 0〜1)。

    欠損項目は除外し、残りの重みで正規化する。
    """
    w = weights or DEFAULT_WEIGHTS
    fs = factor_scores(m)
    total_w = sum(w.get(k, 0) for k in fs)
    used = {k: v for k, v in fs.items() if v is not None and w.get(k, 0) > 0}
    used_w = sum(w[k] for k in used)
    if used_w == 0:
        return None, fs, 0.0
    total = sum(v * w[k] for k, v in used.items()) / used_w
    coverage = used_w / total_w if total_w else 0.0
    return round(total, 1), fs, coverage


def features_text() -> str:
    """プロンプトに埋め込む10倍株の特徴リスト。"""
    lines = [f"- {f.label}: {f.description}" for f in FACTORS]
    lines += [
        "- 巨大な市場（TAM）と高いシェア拡大余地",
        "- 模倣されにくい競争優位（ネットワーク効果・スイッチングコスト・技術・ブランド）",
        "- 創業者経営・優れた経営陣と明確な成長戦略",
        "- 業績を大きく変えるカタリスト（新製品・新市場・規制変更・構造変化）",
    ]
    return "\n".join(lines)
