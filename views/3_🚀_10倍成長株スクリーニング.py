from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import streamlit as st

from src import config, gemini_client, market_data, prompts, tenbagger, timing, ui
from src.market_data import fmt_money, fmt_pct

key, model = ui.sidebar()

ui.page_header("🚀", "10倍成長株スクリーニング", "① 定量スコアで順位付け → ② 上位銘柄を AI が定性評価 → ③ 合算して候補銘柄を表示")


@st.cache_data
def load_universe(market: str) -> pd.DataFrame:
    path = config.DATA_DIR / f"universe_{market.lower()}.csv"
    df = pd.read_csv(path, dtype=str, comment="#")
    df["market"] = market
    return df


# ---------------------------------------------------------------- 条件
with st.sidebar:
    st.subheader("🎚️ スコアの重み")
    weights = {f.key: st.slider(f.label, 0, 30, f.default_weight, help=f.description, key=f"w_{f.key}")
               for f in tenbagger.FACTORS}

c1, c2 = st.columns([1, 2])
with c1:
    market_sel = st.radio("市場", ["日本株", "米国株", "両方"], horizontal=True)
    markets = {"日本株": ["JP"], "米国株": ["US"], "両方": ["JP", "US"]}[market_sel]
    use_preset = st.checkbox("プリセットのユニバースを使う", value=True,
                             help="data/universe_jp.csv・universe_us.csv を編集すると対象銘柄を変更できます")
with c2:
    extra = st.text_area("追加するティッカー（カンマ・改行区切り）", placeholder="例: 4385, 3994, NVDA, HIMS",
                         height=100)

f1, f2, f3, f4, f5 = st.columns(5)
max_cap_jp = f1.number_input("時価総額の上限（日本・億円）", 0, 1_000_000, 3000, step=100)
max_cap_us = f2.number_input("時価総額の上限（米国・百万ドル）", 0, 1_000_000, 10000, step=500)
min_growth = f3.number_input("売上成長率の下限（%）", -100, 500, 10, step=5)
min_timing = f4.number_input("買いタイミングの下限（点）", 0, 100, 0, step=5,
                             help="40で「見送り」を除外、70で「買い候補」だけに絞り込み")
top_n = f5.number_input("AI 評価する上位銘柄数", 0, 30, 10)

tickers: list[str] = []
if use_preset:
    for mk in markets:
        tickers += load_universe(mk)["ticker"].tolist()
tickers += [t.strip() for t in extra.replace("\n", ",").replace("、", ",").split(",") if t.strip()]
tickers = list(dict.fromkeys(market_data.normalize_ticker(t) for t in tickers))
st.caption(f"対象: {len(tickers)} 銘柄")

# ---------------------------------------------------------------- ① 定量スクリーニング
if st.button("① スクリーニング実行", type="primary", disabled=not tickers):
    bar = st.progress(0.0, text="データ取得中…")
    results, errors = market_data.fetch_many(
        tickers, on_progress=lambda i, n, t: bar.progress(i / n, text=f"データ取得中… {i}/{n}（{t}）"))
    bar.empty()
    st.session_state["screen_metrics"] = results
    st.session_state["screen_errors"] = errors
    st.session_state.pop("screen_evals", None)

results: list[dict] = st.session_state.get("screen_metrics", [])
if not results:
    st.info("条件を設定して「① スクリーニング実行」を押してください（150銘柄で1〜3分程度）。")
    st.stop()

rows = []
for m in results:
    total, fs, cov = tenbagger.score(m, weights)
    cap_limit = max_cap_jp * 1e8 if m["market"] == "JP" else max_cap_us * 1e6
    g = m.get("revenue_cagr") if m.get("revenue_cagr") is not None else m.get("revenue_yoy")
    ts = m.get("timing_score")
    passed = (m.get("market_cap") is None or cap_limit == 0 or m["market_cap"] <= cap_limit) and \
             (g is None or g * 100 >= min_growth) and \
             (min_timing == 0 or (ts is not None and ts >= min_timing))
    rows.append({
        "ticker": m["ticker"], "会社名": m["name"], "市場": m["market"], "スコア": total,
        "タイミング": ts,
        "判定": f"{timing.VERDICT_ICON.get(m.get('timing_verdict') or '—', '')} {m.get('timing_verdict') or '—'}",
        "1ヶ月": fmt_pct(m.get("ret_1m")), "3ヶ月": fmt_pct(m.get("ret_3m")),
        "RSI": None if m.get("rsi") is None else round(m["rsi"]),
        "網羅率": round(cov * 100), "時価総額": fmt_money(m.get("market_cap"), m.get("currency")),
        "売上CAGR": fmt_pct(m.get("revenue_cagr")), "売上YoY": fmt_pct(m.get("revenue_yoy")),
        "粗利率": fmt_pct(m.get("gross_margin")), "営業利益率": fmt_pct(m.get("op_margin")),
        "PSR": m.get("psr"), "PEG": m.get("peg"), "インサイダー": fmt_pct(m.get("insider_pct")),
        **{tenbagger.FACTOR_LABELS[k]: (None if v is None else round(v)) for k, v in fs.items()},
        "_pass": passed,
    })
df = pd.DataFrame(rows)
df = df[df["_pass"] & df["スコア"].notna()].drop(columns="_pass")
df = df.sort_values("スコア", ascending=False).reset_index(drop=True)
df.index += 1

errs = st.session_state.get("screen_errors", [])
st.subheader(f"① 定量ランキング（条件を満たした {len(df)} 銘柄 / 取得 {len(results)} 銘柄）")
if errs:
    with st.expander(f"取得できなかった銘柄: {len(errs)} 件"):
        st.write(", ".join(t for t, _ in errs))

st.dataframe(
    df, width="stretch", height=420,
    column_config={
        "スコア": st.column_config.ProgressColumn("10倍株スコア", min_value=0, max_value=100, format="%.1f"),
        "タイミング": st.column_config.ProgressColumn("買いタイミング", min_value=0, max_value=100, format="%.1f"),
        "網羅率": st.column_config.NumberColumn("網羅率", format="%d%%"),
        "PSR": st.column_config.NumberColumn(format="%.2f"),
        "PEG": st.column_config.NumberColumn(format="%.2f"),
    },
)
st.download_button("💾 ランキングを CSV で保存", df.to_csv(index_label="順位").encode("utf-8-sig"),
                   file_name="tenbagger_ranking.csv", mime="text/csv")

st.page_link("views/4_⏱️_今が買いおすすめ.py",
             label="今が買いの銘柄を探すなら「今が買いおすすめ」へ", icon="⏱️")

# ---------------------------------------------------------------- ② AI 評価
st.divider()
st.subheader(f"② 上位 {top_n} 銘柄を AI で評価")
by_ticker = {m["ticker"]: m for m in results}
targets = df.head(int(top_n))

if st.button("② AI 評価を実行", type="primary", disabled=top_n == 0 or targets.empty) and ui.require_key(key):
    evals: dict[str, prompts.QualitativeEval | str] = {}
    bar = st.progress(0.0, text="AI 評価中…")

    def run(row):
        m = by_ticker[row["ticker"]]
        return row["ticker"], gemini_client.generate_json(
            prompts.build_eval_prompt(market_data.metrics_for_prompt(m), row["スコア"]),
            prompts.QualitativeEval, model, None, prompts.SYSTEM_ANALYST, key)

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(run, row): row["ticker"] for _, row in targets.iterrows()}
        for i, fut in enumerate(as_completed(futs), 1):
            t = futs[fut]
            try:
                _, ev = fut.result()
                evals[t] = ev
            except Exception as e:  # noqa: BLE001
                evals[t] = str(e)
            bar.progress(i / len(futs), text=f"AI 評価中… {i}/{len(futs)}（{t}）")
    bar.empty()
    st.session_state["screen_evals"] = evals

evals = st.session_state.get("screen_evals")
if not evals:
    st.stop()

# ---------------------------------------------------------------- ③ 候補銘柄
failed = {t: ev for t, ev in evals.items() if isinstance(ev, str)}
if failed:
    with st.expander(f"⚠️ AI 評価に失敗した銘柄: {len(failed)} 件", expanded=len(failed) == len(evals)):
        for t, ev in failed.items():
            st.error(f"{t}: {ev[:500]}")

st.subheader("③ 10倍株 候補銘柄（定量60% + AI40%）")
quant = df.set_index("ticker")["スコア"].to_dict()
timing_by = df.set_index("ticker")["タイミング"].to_dict()
verdict_by = df.set_index("ticker")["判定"].to_dict()
names = df.set_index("ticker")["会社名"].to_dict()
final_rows = []
for t, ev in evals.items():
    if isinstance(ev, str):
        continue
    q = quant.get(t) or 0
    a = prompts.ai_score(ev)
    final_rows.append({"ticker": t, "会社名": names.get(t, t), "最終スコア": round(0.6 * q + 0.4 * a, 1),
                       "定量": q, "AI": a, "10倍の可能性": ev.tenbagger_probability,
                       "買いタイミング": timing_by.get(t), "タイミング判定": verdict_by.get(t), "総括": ev.summary})
if not final_rows:
    st.error("AI 評価に成功した銘柄がありません。上の失敗理由を確認してください"
             "（API キー・モデル名・利用上限など）。")
else:
    final = pd.DataFrame(final_rows).sort_values("最終スコア", ascending=False).reset_index(drop=True)
    final.index += 1
    st.dataframe(
        final, width="stretch",
        column_config={"最終スコア": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f"),
                       "買いタイミング": st.column_config.NumberColumn(format="%.1f")},
    )
    st.download_button("💾 候補銘柄を CSV で保存", final.to_csv(index_label="順位").encode("utf-8-sig"),
                       file_name="tenbagger_candidates.csv", mime="text/csv")
    for i, row in final.iterrows():
        ev = evals[row["ticker"]]
        with st.expander(f"#{i}　{row['会社名']}（{row['ticker']}）　最終 {row['最終スコア']}　"
                         f"可能性: {row['10倍の可能性']}　|　タイミング: {row['タイミング判定']}"):
            ui.render_eval(ev)

st.caption(config.DISCLAIMER)
