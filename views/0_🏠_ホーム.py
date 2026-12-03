import streamlit as st

from src import config, ui
from src.tenbagger import FACTORS

key, model = ui.sidebar()

ui.page_header("📈", "テンバガー分析ツール", "会社資料の AI 分析と、3年で10倍を狙える銘柄・今が買いの銘柄の発掘（日本株・米国株）")

if not key:
    st.warning("Gemini API キーが未設定です。サイドバーで入力するか、`.env` に `GEMINI_API_KEY=...` を設定してください。"
               "（「今が買いおすすめ」と個別銘柄のチャートは、キーがなくても使えます）")

FEATURES = [
    ("📄", "資料分析", "決算短信・有価証券報告書・決算説明資料（PDF / Word / テキスト / Excel / CSV）を添付すると、"
                     "Gemini が分析します。続けてチャットで質問もできます。", "views/1_📄_資料分析.py"),
    ("🔍", "個別銘柄分析", "ティッカー（例: 7203 / 4385.T / NVDA）を入れると、財務指標・株価チャート・"
                        "10倍株スコア・買いタイミングと根拠を表示します。", "views/2_🔍_個別銘柄分析.py"),
    ("🚀", "10倍成長株スクリーニング", "日米の小型成長株をスコアで順位付けし、上位を AI が評価して"
                             "10倍株の候補を出します。", "views/3_🚀_10倍成長株スクリーニング.py"),
    ("⏱️", "今が買いおすすめ", "上昇トレンド中で、今が買いのスコアが90点以上の銘柄を"
                                 "ボタンひとつで一覧にします。", "views/4_⏱️_今が買いおすすめ.py"),
]
for row in (FEATURES[:2], FEATURES[2:]):
    cols = st.columns(2)
    for col, (icon, title, desc, path) in zip(cols, row):
        with col.container(border=True):
            st.markdown(f"#### {icon} {title}")
            st.caption(desc)
            st.page_link(path, label=f"{title}を開く", icon="➡️")

with st.expander("🧭 10倍株スコアの評価項目"):
    st.dataframe(
        [{"項目": f.label, "既定の重み": f.default_weight, "内容": f.description} for f in FACTORS],
        hide_index=True, width="stretch",
    )
    st.caption("定量スコア（yfinance のデータ）に加え、AI が市場規模・競争優位・経営陣・カタリストを評価し、合算して候補を選びます。")
st.caption(config.DISCLAIMER)
