"""今が買いおすすめ（買いタイミングスクリーニング）: 上昇トレンド中で、今が買いのスコアが基準（既定90点）以上の銘柄を一覧にする。"""
import html
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src import config, market_data, timing, ui

key, model = ui.sidebar()

ui.page_header("⏱️", "今が買いおすすめ",
               "上昇トレンドが続いていて、今が押し目（買い時）の銘柄を、チャートから探します")


@st.cache_data
def load_universe(market: str) -> pd.DataFrame:
    path = config.DATA_DIR / f"universe_{market.lower()}.csv"
    df = pd.read_csv(path, dtype=str, comment="#")
    df["market"] = market
    return df


def is_uptrend(t: timing.TimingResult) -> bool:
    """これから上昇しそうか: 株価が200日線の上にあり、200日線が上向き。"""
    v = t.frames.get("12M").values if t.frames.get("12M") else {}
    return v.get("200日線より上") is True and (v.get("200日線の傾き(1ヶ月)") or 0) > 0


VERDICT_KIND = {timing.BUY: "buy", timing.HOLD: "hold", timing.AVOID: "avoid"}

# ---------------------------------------------------------------- 条件と実行ボタン
with st.container(border=True):
    c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
    market_sel = c1.segmented_control("市場", ["日本株", "米国株", "両方"], default="両方", key="screen_timing_market")
    run = c2.button("スクリーニング実行", type="primary", icon="🔎", width="stretch")
    with st.expander("詳細設定"):
        d1, d2, d3 = st.columns(3)
        horizon = d1.radio("判定する期間", list(timing.HORIZON_WEIGHTS), index=0, horizontal=True,
                           format_func=lambda x: timing.FRAME_LABELS[x], key="screen_timing_horizon")
        min_score = d2.number_input("スコアの基準（点以上）", 0, 100, 90, step=5, key="screen_timing_min")
        uptrend_only = d3.checkbox("上昇トレンド中の銘柄に限る", value=True, key="screen_timing_uptrend",
                                   help="株価が200日線の上にあり、200日線が上向きの銘柄だけを対象にします")
        recent = d3.checkbox("直近1ヶ月のうち一度でも基準以上なら含める", key="screen_timing_recent",
                             help="直近21営業日のいずれかの終値時点で基準以上になった銘柄も含めます（少し時間がかかります）")
        extra = st.text_input("追加するティッカー（カンマ区切り）", placeholder="例: 4385, 3994, NVDA",
                              key="screen_timing_extra")

markets = {"日本株": ["JP"], "米国株": ["US"], "両方": ["JP", "US"]}[market_sel or "両方"]
tickers: list[str] = []
for mk in markets:
    tickers += load_universe(mk)["ticker"].tolist()
tickers += [t.strip() for t in (extra or "").replace("、", ",").split(",") if t.strip()]
tickers = list(dict.fromkeys(market_data.normalize_ticker(t) for t in tickers))

if run:
    bar = st.progress(0.0, text="株価データを取得中…")
    results, errors = market_data.fetch_many(
        tickers, on_progress=lambda i, n, t: bar.progress(i / n, text=f"株価データを取得中… {i}/{n}（{t}）"))
    bar.empty()
    st.session_state["screen_timing_results"] = results
    st.session_state["screen_timing_errors"] = errors
    st.session_state["screen_timing_ran_at"] = datetime.now()
    st.session_state["screen_timing_cache"] = {}

results: list[dict] = st.session_state.get("screen_timing_results", [])
if not results:
    st.info(f"「スクリーニング実行」を押すと、{market_sel or '両方'}の {len(tickers)} 銘柄を調べます（1分ほどかかります）。"
            "対象の銘柄は data/universe_jp.csv・universe_us.csv で変更できます。", icon="ℹ️")
    st.caption(config.DISCLAIMER)
    st.stop()

# ---------------------------------------------------------------- 判定
cache: dict = st.session_state.setdefault("screen_timing_cache", {})
scored = []  # (metrics, 現在の判定, 直近1ヶ月の最高, その日付, 終値の系列)
with st.spinner("買いタイミングを計算中…"):
    for m in results:
        ck = (m["ticker"], horizon)
        if ck not in cache or (recent and "path" not in cache[ck]):
            try:
                hist = market_data.fetch_raw(m["ticker"]).get("history")
            except Exception:  # noqa: BLE001
                continue
            entry = cache.setdefault(ck, {})
            if "now" not in entry:
                entry["now"] = timing.horizon_score(hist, horizon)
                entry["close"] = None if hist is None or hist.empty else hist["Close"].iloc[-63:]
            if recent and "path" not in entry:
                entry["path"] = timing.recent_scores(hist, horizon)
        e = cache[ck]
        now = e["now"]
        if now.total is None:
            continue
        path = e.get("path") if recent else None
        peak = peak_date = None
        if path is not None and path.notna().any():
            peak, peak_date = float(path.max()), path.idxmax()
        scored.append((m, now, peak, peak_date, e.get("close")))

pool = [x for x in scored if not uptrend_only or is_uptrend(x[1])]
hits = [x for x in pool if x[1].total >= min_score or (x[2] is not None and x[2] >= min_score)]
hits.sort(key=lambda x: -x[1].total)
label = timing.FRAME_LABELS[horizon]

# ---------------------------------------------------------------- サマリー
ran_at = st.session_state.get("screen_timing_ran_at")
k1, k2, k3, k4 = st.columns(4)
k1.metric("調べた銘柄", f"{len(results)}")
k2.metric("上昇トレンド中", f"{sum(is_uptrend(x[1]) for x in scored)}")
k3.metric(f"該当（{min_score}点以上）", f"{len(hits)}")
k4.metric("最高スコア", f"{max((x[1].total for x in scored), default=0):.1f}")
st.caption(f"{label}判定・{'上昇トレンド中のみ・' if uptrend_only else ''}"
           f"{'直近1ヶ月で一度でも基準以上' if recent else '最新の終値時点'}"
           + (f"　｜　実行: {ran_at:%Y-%m-%d %H:%M}" if ran_at else ""))
errs = st.session_state.get("screen_timing_errors", [])
if errs:
    with st.expander(f"取得できなかった銘柄: {len(errs)} 件"):
        st.write(", ".join(t for t, _ in errs))


# ---------------------------------------------------------------- 結果カード
def sparkline(close: pd.Series | None) -> go.Figure | None:
    if close is None or close.empty:
        return None
    color = "#16a34a" if close.iloc[-1] >= close.iloc[0] else "#dc2626"
    fig = go.Figure(go.Scatter(x=close.index, y=close.values, mode="lines", line=dict(color=color, width=2),
                               fill="tozeroy", fillcolor="rgba(37,99,235,0.06)", hoverinfo="x+y"))
    lo, hi = float(close.min()), float(close.max())
    fig.update_layout(height=110, margin=dict(l=0, r=0, t=0, b=0), showlegend=False,
                      xaxis=dict(visible=False), yaxis=dict(visible=False, range=[lo * 0.97, hi * 1.02]),
                      plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
    return fig


def card(rank: int, m: dict, now: timing.TimingResult, peak, peak_date, close) -> None:
    with st.container(border=True):
        a, b, c = st.columns([3.2, 1.3, 2.2], vertical_alignment="center")
        with a:
            st.html(f'<div style="font-size:.8rem;color:#64748b">#{rank}　{html.escape(m["ticker"])}　{m["market"]}</div>'
                    f'<div style="font-size:1.15rem;font-weight:800;margin:2px 0 6px">{html.escape(str(m["name"]))}</div>'
                    + ui.badge(f'{timing.VERDICT_ICON[now.verdict]} {now.verdict}', VERDICT_KIND.get(now.verdict, "gray"))
                    + ("　" + ui.badge("上昇トレンド", "buy") if is_uptrend(now) else ""))
            st.caption(timing.basis_summary(now))
            if peak is not None:
                st.caption(f"直近1ヶ月の最高: {peak:.1f} 点（{peak_date:%Y-%m-%d}）")
        b.metric(f"{label}スコア", f"{now.total:.1f}")
        with c:
            fig = sparkline(close)
            if fig is not None:
                st.plotly_chart(fig, width="stretch", config={"displayModeBar": False},
                                key=f"spark_{m['ticker']}_{horizon}")
                st.caption("直近3ヶ月の株価")
        with st.expander("スコアの根拠（計算の内訳）"):
            ui.render_timing_basis(now)


if hits:
    st.subheader(f"今が買いの候補　{len(hits)} 銘柄")
    for i, x in enumerate(hits, 1):
        card(i, *x)
else:
    st.info(f"今日は {min_score} 点以上の銘柄はありませんでした。{min_score}点以上は「長期は上昇トレンド・"
            "短期は過熱していない押し目」の条件がそろったときだけ出る高い水準です（過熱は69点、長期下落は39点が上限）。"
            "「詳細設定」で基準を下げるか、「直近1ヶ月のうち一度でも」をオンにしてみてください。", icon="ℹ️")
    near = sorted(pool, key=lambda x: -x[1].total)[:5]
    if near:
        st.subheader("基準に近い銘柄（上位5）")
        for i, x in enumerate(near, 1):
            card(i, *x)

# ---------------------------------------------------------------- 一覧表
shown = hits or []
if shown:
    with st.expander("一覧表・CSV 保存"):
        table = pd.DataFrame([{
            "ticker": m["ticker"], "会社名": m["name"], "市場": m["market"], "スコア": now.total,
            "判定": now.verdict, **({"直近1ヶ月の最高": peak} if recent else {}),
            "根拠（要約）": timing.basis_summary(now),
        } for m, now, peak, _, _ in shown])
        table.index += 1
        st.dataframe(table, width="stretch",
                     column_config={"スコア": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f"),
                                    "根拠（要約）": st.column_config.TextColumn(width="large")})
        st.download_button("CSV で保存", table.to_csv(index_label="順位").encode("utf-8-sig"),
                           file_name=f"buy_timing_{horizon}_{min_score}.csv", mime="text/csv",
                           icon="💾")

st.caption(config.DISCLAIMER)
