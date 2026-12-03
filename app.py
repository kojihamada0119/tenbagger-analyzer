"""エントリポイント: メニュー（ナビゲーション）と共通スタイルを設定し、選ばれたページを実行する。

ページを追加・改名したら、下の st.Page とホーム（views/0_🏠_ホーム.py）の st.page_link も直すこと。
"""
import streamlit as st

from src import ui

st.set_page_config(page_title="テンバガー分析ツール", page_icon="📈", layout="wide")
ui.apply_style()

# アイコンは絵文字にする（:material/…: はフォント読み込み前やブラウザの自動翻訳で英単語が文字のまま出るため）
pages = {
    "": [
        st.Page("views/0_🏠_ホーム.py", title="ホーム", icon="🏠", default=True),
    ],
    "個別銘柄分析": [
        st.Page("views/1_📄_資料分析.py", title="資料分析", icon="📄"),
        st.Page("views/2_🔍_個別銘柄分析.py", title="個別銘柄分析", icon="🔍"),
    ],
    "スクリーニング": [
        st.Page("views/3_🚀_10倍成長株スクリーニング.py", title="10倍成長株スクリーニング", icon="🚀"),
        st.Page("views/4_⏱️_今が買いおすすめ.py", title="今が買いおすすめ", icon="⏱️"),
    ],
}
st.navigation(pages).run()
