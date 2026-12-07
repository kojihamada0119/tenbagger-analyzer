"""各ページ共通の UI 部品。"""
from __future__ import annotations

import html

import streamlit as st
import streamlit.components.v2  # noqa: F401  st.components.v2 を使うため

from . import config, gemini_client
from .prompts import QualitativeEval, ai_score


# ---------------------------------------------------------------- 見た目
_STYLE = """
<style>
/* 本文の幅と余白 */
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1280px; }
header[data-testid="stHeader"] { background: transparent; }
/* 枠付きコンテナと指標をカードにする */
div[data-testid="stVerticalBlockBorderWrapper"]:has(> div > div[data-testid="stVerticalBlock"]) {
  background: #ffffff; box-shadow: 0 1px 2px rgba(15,23,42,.04), 0 4px 16px rgba(15,23,42,.05);
}
div[data-testid="stMetric"] {
  background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 14px 16px;
  box-shadow: 0 1px 2px rgba(15,23,42,.04);
}
div[data-testid="stMetricValue"] { font-weight: 800; }
div[data-testid="stExpander"] details { background: #ffffff; border-radius: 14px; }
/* ボタン */
.stButton > button, .stDownloadButton > button, .stLinkButton > a { font-weight: 700; }
.stButton > button[kind="primary"] { box-shadow: 0 6px 16px rgba(37,99,235,.25); }
/* ページ見出し（page_header） */
.app-hero { display: flex; gap: 16px; align-items: center; padding: 22px 26px; margin-bottom: 18px;
  border-radius: 20px; color: #fff; background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 45%, #0ea5e9 100%);
  box-shadow: 0 10px 30px rgba(37,99,235,.25); }
.app-hero .icon { font-size: 2.4rem; line-height: 1; background: rgba(255,255,255,.18);
  border-radius: 16px; padding: 10px 12px; }
.app-hero h1 { color: #fff; font-size: 1.7rem; font-weight: 800; margin: 0; padding: 0; }
.app-hero p { color: rgba(255,255,255,.88); margin: 4px 0 0; font-size: .95rem; }
/* バッジ */
.app-badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: .8rem; font-weight: 700; }
.app-badge.buy { background: #dcfce7; color: #166534; }
.app-badge.hold { background: #fef9c3; color: #854d0e; }
.app-badge.avoid { background: #fee2e2; color: #991b1b; }
.app-badge.gray { background: #f1f5f9; color: #475569; }
</style>
"""


def apply_style() -> None:
    """アプリ全体の共通スタイル（app.py から毎回呼ぶ）。中身は固定の CSS のみ。"""
    st.html(_STYLE)


def page_header(icon: str, title: str, subtitle: str = "") -> None:
    """グラデーションのページ見出し。引数はエスケープして埋め込む。"""
    sub = f"<p>{html.escape(subtitle)}</p>" if subtitle else ""
    st.html(f'<div class="app-hero"><div class="icon">{html.escape(icon)}</div>'
            f'<div><h1>{html.escape(title)}</h1>{sub}</div></div>')


def badge(text: str, kind: str = "gray") -> str:
    """st.html 用のバッジ（kind: buy / hold / avoid / gray）。text はエスケープする。"""
    return f'<span class="app-badge {kind}">{html.escape(text)}</span>'


@st.cache_data(ttl=3600, show_spinner=False)
def _models(api_key: str) -> list[str]:
    return gemini_client.list_models(api_key)


# ---------------------------------------------------------------- API キーのブラウザ保存
# 利用者が入力したキーを、そのブラウザの localStorage に保存し、次回から自動で読み込む。
# サーバーには保存しない（セッションが終われば消える）。
_KEY_STORE_JS = """
export default function(component) {
    const { data, setStateValue } = component;
    const K = "tenbagger.gemini_api_key";
    let stored = "";
    try {
        if (data.clear) {
            localStorage.removeItem(K);
            return;
        }
        if (data.save) {
            localStorage.setItem(K, data.save);
            return;
        }
        stored = localStorage.getItem(K) || "";
    } catch (e) {
        return;  // localStorage が使えない（プライベートモードなど）
    }
    // まだキーがないときだけ、保存済みのキーを Python 側へ返す
    if (!data.known && stored) {
        setStateValue("stored", stored);
    }
}
"""
_key_store = st.components.v2.component("gemini_key_store", js=_KEY_STORE_JS)


def _on_stored_key() -> None:
    """ブラウザに保存されていたキーを受け取り、入力欄とセッションに入れる。"""
    stored = (st.session_state.get("gemini_key_store") or {}).get("stored") or ""
    if stored and not st.session_state.get("gemini_api_key"):
        st.session_state["gemini_api_key"] = stored
        st.session_state["api_key_input"] = stored
        _models.clear()


def _sync_browser_key(remember: bool) -> None:
    """ブラウザの保存内容を、入力欄・チェックボックスの状態に合わせる。"""
    key = config.clean_api_key(st.session_state.get("gemini_api_key"))
    clear = not remember or st.session_state.get("_api_key_cleared", False)
    _key_store(
        data={"known": key or "", "save": key if remember and key else "", "clear": clear},
        key="gemini_key_store", default={"stored": ""}, on_stored_change=_on_stored_key,
        height=0,
    )


def sidebar() -> tuple[str | None, str]:
    """API キー入力とモデル選択。戻り値: (api_key, model)。"""
    with st.sidebar:
        st.subheader("⚙️ Gemini 設定")
        source = config.api_key_source()
        if source in (None, "session"):
            # セッション入力の場合は、いつでも入れ直せるよう入力欄を常に表示する
            # ウィジェットの状態はページ移動で消えるため、値は gemini_api_key に保持して毎回復元する
            if "api_key_input" not in st.session_state:
                st.session_state["api_key_input"] = st.session_state.get("gemini_api_key", "")

            def _on_key_change() -> None:
                value = st.session_state["api_key_input"]
                st.session_state["gemini_api_key"] = value
                # 入力欄を空にしたら、ブラウザに保存したキーも消す
                st.session_state["_api_key_cleared"] = not value.strip()
                _models.clear()

            st.text_input(
                "Gemini API キー", type="password", key="api_key_input", on_change=_on_key_change,
                help="Google AI Studio で発行したキー（英数字の文字列）を貼り付けてください。"
                     ".env に GEMINI_API_KEY を書くと入力不要になります",
            )
            remember = st.checkbox(
                "このブラウザにキーを保存する", value=True, key="remember_api_key",
                help="次回からキーの入力が不要になります。キーはこのブラウザの中だけに保存され、"
                     "サーバーには保存されません。共用のパソコンではチェックを外してください"
                     "（外すと保存済みのキーも削除します）。",
            )
            _sync_browser_key(remember)
        key = config.get_api_key()
        if source in (None, "session") and st.session_state.get("gemini_api_key") and not key:
            st.error("API キーの形式が正しくありません。Google AI Studio で発行した英数字のキーだけを貼り付けてください。")
        if key:
            st.caption("✅ API キー設定済み" + ("（.env）" if source == "env" else ""))
            # 貼り付けミスの確認用（全体は表示しない）
            st.caption(f"読み取ったキー: `{key[:4]}…{key[-4:]}`（{len(key)} 文字）")
            models = _models(key)
        else:
            st.caption("❌ API キー未設定")
            models = list(config.FALLBACK_MODELS)

        # 新しいモデルを上に、提供終了済みの旧世代を下に並べる
        models = sorted(models, key=lambda m: m.startswith(config.RETIRED_MODEL_PREFIXES))
        default = config.pick_default_model(models)
        if default not in models:
            models = [default, *models]
        model = st.selectbox("モデル", models, index=models.index(default), key="model_select_v2",
                             help="gemini-2.5 以前のモデルは、新規ユーザーには提供が終了しています")
        st.divider()
        st.caption(config.DISCLAIMER)
    return key, model


def require_key(key: str | None) -> bool:
    if not key:
        st.warning("サイドバーで Gemini API キーを入力するか、.env に GEMINI_API_KEY を設定してください。")
        return False
    return True


def render_timing_basis(tm) -> None:
    """買いタイミングスコアの根拠（期間別の点数 × 重み → 加重平均 → 上限ルール → 判定）を表示する。"""
    from . import timing

    if tm.total is None:
        st.info(tm.note or "買いタイミングを計算できませんでした。")
        return
    st.dataframe(
        timing.basis_rows(tm), hide_index=True, width="stretch",
        column_config={
            "点数": st.column_config.ProgressColumn("点数", min_value=0, max_value=100, format="%d"),
            "寄与": st.column_config.NumberColumn("総合点への寄与", format="%.1f",
                                                help="点数 × 重み ÷ 重みの合計。合計すると加重平均になる"),
            "根拠": st.column_config.TextColumn("根拠（使った指標）", width="large"),
        },
    )
    steps = [f"加重平均 **{tm.raw_total}** 点"]
    if tm.raw_total is not None and tm.total < tm.raw_total:
        steps.append(f"上限ルールで **{tm.total}** 点に抑制")
    steps.append(f"判定 {timing.VERDICT_ICON[tm.verdict]} **{tm.verdict}**（70点以上: 買い候補 / 40〜70点: 様子見 / 40点未満: 見送り）")
    st.markdown(" → ".join(steps))
    if tm.note:
        st.caption(f"※ {tm.note}")


def render_eval(ev: QualitativeEval) -> None:
    """AI 定性評価をカードで表示する。"""
    prob_color = {"高": "🟢", "中": "🟡", "低": "🔴"}[ev.tenbagger_probability]
    st.markdown(f"**10倍の可能性: {prob_color} {ev.tenbagger_probability}**　|　AI スコア **{ai_score(ev)}** / 100")
    st.write(ev.business_summary)
    c = st.columns(4)
    c[0].metric("市場規模(TAM)", f"{ev.tam_score}/10")
    c[1].metric("競争優位", f"{ev.moat_score}/10")
    c[2].metric("経営陣", f"{ev.management_score}/10")
    c[3].metric("カタリスト", f"{ev.catalyst_score}/10")
    l, r = st.columns(2)
    with l:
        st.markdown("**🚀 カタリスト**")
        st.markdown("\n".join(f"- {x}" for x in ev.catalysts))
        st.markdown("**📈 強気シナリオ**")
        st.write(ev.bull_case)
    with r:
        st.markdown("**⚠️ リスク**")
        st.markdown("\n".join(f"- {x}" for x in ev.risks))
        st.markdown("**📉 弱気シナリオ**")
        st.write(ev.bear_case)
    st.info(ev.summary)
