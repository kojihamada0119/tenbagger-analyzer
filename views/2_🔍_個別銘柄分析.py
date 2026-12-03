import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from src import gemini_client, market_data, prompts, tenbagger, timing, ui
from src.file_parser import SUPPORTED_TYPES, parse_uploads
from src.market_data import fmt_money, fmt_num, fmt_pct

key, model = ui.sidebar()

ui.page_header("🔍", "個別銘柄分析", "財務指標・株価チャート・10倍株スコア・買いタイミングを1銘柄ずつ詳しく")

c1, c2 = st.columns([3, 1])
ticker_in = c1.text_input("ティッカー", placeholder="例: 7203 / 4385.T / NVDA",
                          value=st.session_state.get("single_ticker", ""))
c2.write("")
c2.write("")
if c2.button("表示", type="primary", width="stretch") and ticker_in:
    st.session_state["single_ticker"] = ticker_in
    st.session_state.pop("single_eval", None)
    st.session_state.pop("single_timing_ai", None)

ticker = st.session_state.get("single_ticker")
if not ticker:
    st.info("ティッカーを入力してください。日本株は4桁のコードだけでも構いません（自動で `.T` を付けます）。")
    st.stop()


@st.cache_data(ttl=3600, show_spinner="データを取得中…")
def load(t: str):
    return market_data.get_stock(t)


try:
    raw, m = load(ticker)
except Exception as e:  # noqa: BLE001
    st.error(f"データを取得できませんでした: {e}")
    st.stop()

cur = m["currency"]
st.header(f"{m['name']}（{m['ticker']}）")
st.caption(f"{m.get('sector') or '—'} / {m.get('industry') or '—'}　|　通貨: {cur}")

k = st.columns(6)
k[0].metric("株価", fmt_num(m["price"], 0 if cur == "JPY" else 2))
k[1].metric("時価総額", fmt_money(m["market_cap"], cur))
k[2].metric("売上成長(前年比)", fmt_pct(m["revenue_yoy"]))
k[3].metric("営業利益率", fmt_pct(m["op_margin"]))
k[4].metric("PER / PSR", f"{fmt_num(m['per'])} / {fmt_num(m['psr'], 2)}")
k[5].metric("インサイダー保有", fmt_pct(m["insider_pct"]))

# ---- 10倍株スコア
total, fs, coverage = tenbagger.score(m)
st.subheader("🧭 10倍株スコア")
l, r = st.columns([1, 2])
with l:
    st.metric("総合スコア", f"{total if total is not None else '—'} / 100")
    st.progress(min(1.0, (total or 0) / 100))
    st.caption(f"データ網羅率: {coverage * 100:.0f}%（欠損項目は除外して計算）")
    st.dataframe(
        pd.DataFrame([{"項目": tenbagger.FACTOR_LABELS[kk], "スコア": None if v is None else round(v)}
                      for kk, v in fs.items()]),
        hide_index=True, width="stretch",
    )
with r:
    labels = [tenbagger.FACTOR_LABELS[kk] for kk in fs]
    vals = [v or 0 for v in fs.values()]
    fig = go.Figure(go.Scatterpolar(r=vals + vals[:1], theta=labels + labels[:1], fill="toself",
                                    line_color="#2563eb"))
    fig.update_layout(polar=dict(radialaxis=dict(range=[0, 100])), showlegend=False,
                      height=380, margin=dict(l=40, r=40, t=20, b=20))
    st.plotly_chart(fig, width="stretch")

# ---- 買いタイミング
st.subheader("⏱️ 買いタイミングスコア")
st.caption("長期（6〜12ヶ月）が上昇トレンドで、短期（1ヶ月）が過熱しておらず押し目にあるほど高得点。"
           "テクニカル指標の整理であり、将来の株価を保証するものではありません。")
horizon = st.radio(
    "判定する期間（保有予定の期間）", list(timing.HORIZON_WEIGHTS), index=1, horizontal=True,
    format_func=lambda x: timing.FRAME_LABELS[x], key="single_timing_horizon",
    help="選んだ期間に合わせて、1・3・6・12ヶ月の各スコアの重みを変えて判定します。"
         "短い期間ほど直近（1ヶ月）の過熱・押し目を、長い期間ほどトレンドを重く見ます",
)
tm = timing.horizon_score(raw["history"], horizon)
if tm.total is None:
    st.info(tm.note or "買いタイミングを計算できませんでした。")
else:
    l, r = st.columns([1, 2])
    with l:
        st.metric(f"買いタイミング（{timing.FRAME_LABELS[horizon]}）", f"{tm.total} / 100")
        st.caption(f"判定日: {raw['history'].index[-1]:%Y-%m-%d} の終値時点")
        st.markdown(f"### {timing.VERDICT_ICON[tm.verdict]} {tm.verdict}")
        st.progress(min(1.0, tm.total / 100))
        st.caption("70点以上: 買い候補 / 40〜70点: 様子見 / 40点未満: 見送り")
        if tm.note:
            st.caption(f"※ {tm.note}")
    with r:
        cols = st.columns(4)
        for col, fk in zip(cols, ["1M", "3M", "6M", "12M"]):
            f = tm.frames.get(fk)
            sc = "—" if f is None or f.score is None else f"{f.score:.0f}"
            col.metric(f"{timing.FRAME_LABELS[fk]}（重み{tm.weights[fk]}）", sc)
            if f:
                col.caption("  \n".join(f.reasons) or "データ不足")
    with st.expander("📝 スコアの根拠（計算の内訳）", expanded=True):
        ui.render_timing_basis(tm)

    # 期間切り替えチャート（ローソク足 + 移動平均線 + 出来高）
    hist = raw["history"]
    period = st.radio("チャート期間", ["1M", "3M", "6M", "12M"], index=2, horizontal=True,
                      format_func=lambda x: timing.FRAME_LABELS[x], key="timing_period")
    months = {"1M": 1, "3M": 3, "6M": 6, "12M": 12}[period]
    start = hist.index[-1] - pd.DateOffset(months=months)
    view = hist[hist.index >= start]
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.75, 0.25], vertical_spacing=0.03)
    fig.add_trace(go.Candlestick(x=view.index, open=view["Open"], high=view["High"], low=view["Low"],
                                 close=view["Close"], name="株価",
                                 increasing_line_color="#ef4444", decreasing_line_color="#2563eb"), row=1, col=1)
    for n, color in zip(timing.FRAME_MAS[period], ["#f59e0b", "#10b981"]):
        ma = hist["Close"].rolling(n).mean()
        fig.add_trace(go.Scatter(x=view.index, y=ma[ma.index >= start], name=f"{n}日線",
                                 line=dict(color=color, width=1.5)), row=1, col=1)
    vol_colors = ["#ef4444" if c >= o else "#2563eb" for o, c in zip(view["Open"], view["Close"])]
    fig.add_trace(go.Bar(x=view.index, y=view["Volume"], name="出来高", marker_color=vol_colors,
                         showlegend=False), row=2, col=1)
    fig.update_layout(height=520, margin=dict(l=10, r=10, t=10, b=10), hovermode="x unified",
                      xaxis_rangeslider_visible=False, legend=dict(orientation="h", y=1.02))
    # 土日の空白を詰める
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    st.plotly_chart(fig, width="stretch")

    if st.button("🤖 AI にチャートを解説してもらう") and ui.require_key(key):
        with st.spinner("Gemini が解説中…"):
            try:
                st.session_state["single_timing_ai"] = (horizon, gemini_client.generate(
                    prompts.build_timing_prompt(m["name"], m["ticker"], timing.indicators_for_prompt(tm),
                                                market_data.metrics_for_prompt(m)),
                    model, system=prompts.SYSTEM_ANALYST, api_key=key))
            except gemini_client.GeminiError as e:
                st.error(str(e))
    # 解説は作成したときの判定期間のものだけを表示する（期間を変えたら作り直す）
    ai = st.session_state.get("single_timing_ai")
    if isinstance(ai, tuple) and ai[0] == horizon and (txt := ai[1]):
        with st.container(border=True):
            st.markdown(txt)

# ---- チャート
t1, t2, t3 = st.tabs(["📈 株価（5年）", "📊 業績推移", "📋 指標一覧"])
with t1:
    hist = raw["history"]
    if hist is not None and not hist.empty:
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=hist.index, y=hist["Close"], name="終値", line_color="#2563eb"))
        fig.add_trace(go.Scatter(x=hist.index, y=hist["Close"].rolling(200).mean(), name="200日線",
                                 line=dict(color="#f59e0b", dash="dot")))
        fig.update_layout(height=400, margin=dict(l=10, r=10, t=10, b=10), hovermode="x unified")
        st.plotly_chart(fig, width="stretch")
    else:
        st.info("株価データがありません。")
with t2:
    inc = raw["income"]
    rows = {"売上高": ["Total Revenue", "Operating Revenue"], "営業利益": ["Operating Income", "EBIT"],
            "純利益": ["Net Income", "Net Income Common Stockholders"]}
    data = {}
    for label, names in rows.items():
        s = market_data._row(inc, *names)
        if len(s):
            data[label] = s
    if data:
        df = pd.DataFrame(data)
        df.index = [d.strftime("%Y-%m") for d in pd.to_datetime(df.index)]
        unit, div = ("億円", 1e8) if cur == "JPY" else ("百万", 1e6)
        fig = go.Figure()
        for col, color in zip(df.columns, ["#2563eb", "#10b981", "#f59e0b"]):
            fig.add_trace(go.Bar(x=df.index, y=df[col] / div, name=col, marker_color=color))
        fig.update_layout(barmode="group", height=380, yaxis_title=unit, margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig, width="stretch")
    else:
        st.info("業績データがありません。")
with t3:
    st.dataframe(pd.DataFrame(market_data.metrics_for_prompt(m).items(), columns=["指標", "値"]),
                 hide_index=True, width="stretch")
    if m.get("summary"):
        with st.expander("事業概要（yfinance）"):
            st.write(m["summary"])

# ---- AI 評価
st.subheader("🤖 AI 定性評価")
att = st.file_uploader("参考資料を添付（任意）", type=SUPPORTED_TYPES, accept_multiple_files=True,
                       key="single_files")
if st.button("AI で評価する", type="primary") and ui.require_key(key):
    files = [f for f in parse_uploads(att) if not f.error]
    with st.spinner("Gemini が評価中…"):
        try:
            st.session_state["single_eval"] = gemini_client.generate_json(
                prompts.build_eval_prompt(market_data.metrics_for_prompt(m), total),
                prompts.QualitativeEval, model, files, prompts.SYSTEM_ANALYST, key,
            )
        except gemini_client.GeminiError as e:
            st.error(str(e))

if ev := st.session_state.get("single_eval"):
    ui.render_eval(ev)
    final = round(0.6 * (total or 0) + 0.4 * prompts.ai_score(ev), 1)
    st.success(f"**最終スコア（定量60% + AI40%）: {final} / 100**")
