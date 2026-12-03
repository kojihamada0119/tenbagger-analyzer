"""Gemini に渡すプロンプトと構造化出力のスキーマ。"""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field

from .tenbagger import features_text

SYSTEM_ANALYST = (
    "あなたは日本株・米国株の小型成長株に精通したプロの株式アナリストです。"
    "添付資料と提供された定量データに基づき、事実と推測を区別して、日本語で簡潔かつ具体的に分析してください。"
    "数値を引用するときは出典（資料名・ページなど）を示し、資料にない情報は推測であると明記してください。"
    "投資助言ではなく分析情報として記述してください。"
)

ANALYSIS_MODES: dict[str, str] = {
    "総合分析": """以下の構成で、Markdown で分析してください。
## 1. 事業概要（何で稼いでいるか・顧客・ビジネスモデル）
## 2. 成長ドライバー
## 3. 財務ハイライト（売上・利益・利益率・キャッシュフローの推移を表で）
## 4. 競争優位と市場（TAM）
## 5. リスク要因
## 6. 10倍株の特徴との照合（下記の特徴ごとに ◎/○/△/× と根拠を表で）
## 7. 3年後シナリオ（強気 / 基本 / 弱気。それぞれ想定売上・利益と株価倍率の目安）
## 8. 総括（10倍株候補としての評価: 高 / 中 / 低 と理由）""",
    "決算サマリー": """決算資料として要約してください。
## 1. 業績ハイライト（売上・営業利益・純利益、前年比、会社計画比を表で）
## 2. セグメント別の動向
## 3. 会社予想・ガイダンスの変化
## 4. 注目ポイント（ポジティブ / ネガティブ）
## 5. 次回決算までの確認事項""",
    "10倍株の観点で評価": """この会社が今後3年で株価10倍になる可能性を評価してください。
## 1. 10倍株の特徴チェックリスト（特徴ごとに ◎/○/△/× と根拠を表で）
## 2. 10倍に必要な前提条件（売上・利益率・バリュエーションを逆算）
## 3. その前提が実現する道筋とカタリスト
## 4. 阻害要因・最大のリスク
## 5. 結論（可能性: 高 / 中 / 低、注視すべき KPI）""",
    "自由質問": "",
}


def build_analysis_prompt(mode: str, question: str = "", metrics: dict | None = None) -> str:
    parts = []
    if metrics:
        parts.append("## 参考: 市場データ（yfinance）\n```json\n"
                     + json.dumps(metrics, ensure_ascii=False, indent=2) + "\n```")
    parts.append("## 10倍株によく見られる特徴\n" + features_text())
    if mode == "自由質問":
        parts.append("## 質問\n" + (question or "添付資料の要点をまとめてください。"))
    else:
        parts.append("## 依頼\n添付資料を分析してください。\n" + ANALYSIS_MODES[mode])
        if question:
            parts.append("## 追加の指示\n" + question)
    return "\n\n".join(parts)


# ---------------------------------------------------------------- AI 定性評価
class QualitativeEval(BaseModel):
    business_summary: str = Field(description="事業内容の要約（2〜3文）")
    tam_score: int = Field(description="市場規模・成長余地の評価 1〜10")
    moat_score: int = Field(description="競争優位（参入障壁）の評価 1〜10")
    management_score: int = Field(description="経営陣・戦略の評価 1〜10")
    catalyst_score: int = Field(description="今後3年のカタリストの強さ 1〜10")
    catalysts: list[str] = Field(description="主なカタリスト（3つ程度）")
    risks: list[str] = Field(description="主なリスク（3つ程度）")
    bull_case: str = Field(description="強気シナリオ（3年後に10倍となる道筋）")
    bear_case: str = Field(description="弱気シナリオ")
    tenbagger_probability: Literal["高", "中", "低"] = Field(description="3年で10倍になる可能性")
    summary: str = Field(description="総括コメント（2〜3文）")


def build_eval_prompt(metrics: dict, quant_score: float | None, extra: str = "") -> str:
    return f"""次の銘柄が「今後3年で株価10倍」になる可能性を、定性面を中心に評価してください。
あなたの知識（学習時点まで）と、添付資料があればその内容を使ってください。
知識が不確かな場合は、スコアを控えめにし、その旨をコメントに書いてください。

## 定量データ（yfinance）
```json
{json.dumps(metrics, ensure_ascii=False, indent=2)}
```
定量スコア（10倍株の特徴への適合度、100点満点）: {quant_score if quant_score is not None else "算出不可"}

## 10倍株によく見られる特徴
{features_text()}

{extra}
各スコアは 1（非常に弱い）〜10（非常に強い）の整数で付けてください。"""


def ai_score(ev: QualitativeEval) -> float:
    """定性評価を 0〜100 に換算する。"""
    vals = [ev.tam_score, ev.moat_score, ev.management_score, ev.catalyst_score]
    vals = [max(1, min(10, v)) for v in vals]
    return round(sum(vals) / len(vals) * 10, 1)


# ---------------------------------------------------------------- 買いタイミング解説
def build_timing_prompt(name: str, ticker: str, timing_indicators: dict, fundamentals: dict | None = None) -> str:
    fund = ""
    if fundamentals:
        fund = "\n## 参考: ファンダメンタルズ\n```json\n" + json.dumps(fundamentals, ensure_ascii=False, indent=2) + "\n```"
    return f"""{name}（{ticker}）の1ヶ月・3ヶ月・6ヶ月・12ヶ月の株価チャートから算出したテクニカル指標です。
「今が買いのタイミングか」を、テクニカル分析の観点で解説してください。
指標に「判定期間」がある場合は、その期間で保有する前提で判断してください。

## テクニカル指標
```json
{json.dumps(timing_indicators, ensure_ascii=False, indent=2)}
```
{fund}

## 出力形式（Markdown）
### 現在の局面
（判定期間がある場合は、冒頭で「{{判定期間}}で見ると〜」と結論を一言述べてから。上昇トレンド中の押し目 / 上昇トレンド中の過熱 / もみ合い / 下落トレンド / 底打ちの兆し などから判断し、理由を2〜3文で）
### 期間別の見方
（1ヶ月・3ヶ月・6ヶ月・12ヶ月それぞれ1〜2文）
### 買いを検討する場合の目安
（例: どの移動平均線付近まで待つか、分割で買うか、どうなったら見直すか。具体的な水準は指標から推測できる範囲で）
### 注意点
（テクニカル指標だけでは分からないリスク）

指標から読み取れることに限定し、断定的な売買推奨は避けてください。"""
