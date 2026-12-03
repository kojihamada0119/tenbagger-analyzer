import hashlib

import streamlit as st

from src import gemini_client, market_data, prompts, ui
from src.file_parser import SUPPORTED_TYPES, parse_uploads

key, model = ui.sidebar()

ui.page_header("📄", "資料分析", "会社資料を添付すると、Gemini が分析します。分析後はチャットで追加の質問ができます")

uploaded = st.file_uploader(
    "資料を添付（複数可）: PDF / Word(.docx) / テキスト(.txt, .md) / Excel(.xlsx) / CSV",
    type=SUPPORTED_TYPES, accept_multiple_files=True,
)

# ファイルが変わったら会話をリセット
sig = hashlib.md5("".join(f"{f.name}:{f.size}" for f in (uploaded or [])).encode()).hexdigest()
if st.session_state.get("doc_sig") != sig:
    st.session_state["doc_sig"] = sig
    st.session_state["doc_files"] = parse_uploads(uploaded)
    st.session_state["doc_chat"] = []

files = st.session_state["doc_files"]
valid_files = [f for f in files if not f.error]

if files:
    with st.expander(f"📎 添付ファイル（{len(files)} 件）", expanded=False):
        for f in files:
            if f.error:
                st.error(f"{f.name}: {f.error}")
                continue
            st.markdown(f"**{f.name}** — {f.note}")
            for tname, df in f.tables.items():
                st.caption(tname)
                st.dataframe(df.head(50), width="stretch")
            if f.kind == "text":
                st.text(f.text[:1500] + ("…" if len(f.text) > 1500 else ""))

col1, col2 = st.columns([2, 1])
with col1:
    mode = st.radio("分析モード", list(prompts.ANALYSIS_MODES.keys()), horizontal=True)
    question = st.text_area(
        "質問・追加の指示（任意）" if mode != "自由質問" else "質問",
        placeholder="例: 海外売上の伸びと利益率の見通しに注目して分析してください",
    )
with col2:
    ticker_in = st.text_input("関連するティッカー（任意）", placeholder="例: 4385 / NVDA",
                              help="入力すると yfinance の財務データも合わせて AI に渡します")

run = st.button("🔎 分析する", type="primary", disabled=not valid_files and not ticker_in)

if run and ui.require_key(key):
    metrics = None
    if ticker_in:
        try:
            _, m = market_data.get_stock(ticker_in)
            metrics = market_data.metrics_for_prompt(m)
            st.caption(f"市場データ取得: {m['name']}（{m['ticker']}）")
        except Exception as e:  # noqa: BLE001
            st.warning(f"市場データを取得できませんでした: {e}")
    prompt = prompts.build_analysis_prompt(mode, question, metrics)
    label = mode if mode != "自由質問" else (question[:60] or "自由質問")
    st.session_state["doc_chat"] = [{"role": "user", "content": prompt, "display": f"【{label}】"}]
    st.session_state.pop("doc_error", None)
    with st.chat_message("assistant"):
        try:
            answer = st.write_stream(gemini_client.stream_chat(
                st.session_state["doc_chat"], model, valid_files, prompts.SYSTEM_ANALYST, key))
            st.session_state["doc_chat"].append({"role": "assistant", "content": answer})
        except Exception as e:  # noqa: BLE001
            # エラー時は再描画せず、メッセージを次回描画まで保持する
            st.session_state["doc_error"] = f"分析に失敗しました: {e}"
            st.session_state["doc_chat"] = []
    if not st.session_state.get("doc_error"):
        st.rerun()

if err := st.session_state.get("doc_error"):
    st.error(err)
    st.caption("よくある原因: API キーの誤り（400 API key not valid）/ モデルが使えない（404 NOT_FOUND）"
               " / 利用上限（429 RESOURCE_EXHAUSTED）→ サイドバーで別のモデルを選んで再実行してみてください。")

# ---- 会話の表示
chat = st.session_state["doc_chat"]
if chat:
    st.divider()
    for msg in chat:
        with st.chat_message(msg["role"]):
            st.markdown(msg.get("display") or msg["content"])

    report = "\n\n---\n\n".join(
        (f"**Q:** {m.get('display') or m['content']}" if m["role"] == "user" else m["content"]) for m in chat
    )
    st.download_button("💾 分析結果をダウンロード（.md）", report, file_name="analysis.md", mime="text/markdown")

    if follow := st.chat_input("この資料について追加で質問する"):
        chat.append({"role": "user", "content": follow})
        with st.chat_message("user"):
            st.markdown(follow)
        with st.chat_message("assistant"):
            try:
                answer = st.write_stream(gemini_client.stream_chat(
                    chat, model, valid_files, prompts.SYSTEM_ANALYST, key))
                chat.append({"role": "assistant", "content": answer})
                st.session_state.pop("doc_error", None)
            except Exception as e:  # noqa: BLE001
                st.session_state["doc_error"] = f"回答の生成に失敗しました: {e}"
                chat.pop()
        st.rerun()
elif not files:
    st.info("まず資料を添付してください（ティッカーだけ入力して、AI に市場データを分析させることもできます）。")
