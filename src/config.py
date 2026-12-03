"""アプリ全体の設定値と API キーの読み込み。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

load_dotenv(BASE_DIR / ".env")

# 既定モデル（サイドバーで変更可能）。GEMINI_MODEL を設定するとそれを最優先する
ENV_MODEL = os.getenv("GEMINI_MODEL")
# 既定として選ぶ優先順（API で利用可能と返ってきた中から、最初に見つかったものを選ぶ）
PREFERRED_MODELS = [
    "gemini-3.5-flash-lite",  # Google が移行先として案内しているモデル
    "gemini-3.5-flash",
    "gemini-3-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-pro",
    "gemini-3-pro",
    "gemini-3-pro-preview",
]
DEFAULT_MODEL = ENV_MODEL or "gemini-3.5-flash-lite"
# 新規ユーザーには提供終了している旧モデル（一覧に出ても既定にはしない）
RETIRED_MODEL_PREFIXES = ("gemini-1.", "gemini-2.0", "gemini-2.5")
FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.5-pro",
    "gemini-3-flash-preview",
    "gemini-3-pro-preview",
]


def pick_default_model(available: list[str]) -> str:
    """利用可能なモデル一覧から既定モデルを選ぶ。"""
    if ENV_MODEL:
        return ENV_MODEL
    for name in PREFERRED_MODELS:
        if name in available:
            return name
    current = [m for m in available if not m.startswith(RETIRED_MODEL_PREFIXES)]
    return (current or available or [DEFAULT_MODEL])[0]

# PDF をインラインで送る上限（これを超えると Files API 経由）
INLINE_PDF_LIMIT_BYTES = 18 * 1024 * 1024
# テキスト系ファイルを Gemini に渡す際の最大文字数（1ファイルあたり）
MAX_TEXT_CHARS = 200_000
# Excel/CSV を Markdown 化する際の最大行数（シートあたり）
MAX_TABLE_ROWS = 300

DISCLAIMER = (
    "⚠️ 本ツールの出力は情報提供を目的としたものであり、投資助言ではありません。"
    "株価データ（yfinance）や AI の分析には誤りや欠損が含まれる可能性があります。"
    "投資判断はご自身の責任で行ってください。"
)


def clean_api_key(raw: str | None) -> str | None:
    """全角→半角に直し、空白・引用符・「キー:」などの余計な文字を取り除く。"""
    if not raw:
        return None
    import re
    import unicodedata

    s = unicodedata.normalize("NFKC", raw).strip().strip("'\"")
    # API キーに使われる文字（英数字・- _ .）の最長の並びを採用する。
    # 新形式のキーは途中に "." を含むため、"." も残すこと
    tokens = re.findall(r"[A-Za-z0-9_\-.]{20,}", s)
    return max(tokens, key=len).strip(".") if tokens else None


def api_key_source() -> str | None:
    """API キーの設定元: 'env' | 'secrets' | 'session' | None。"""
    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"):
        return "env"
    try:
        import streamlit as st

        try:
            if st.secrets.get("GEMINI_API_KEY"):  # type: ignore[attr-defined]
                return "secrets"
        except Exception:
            pass
        if st.session_state.get("gemini_api_key"):
            return "session"
    except Exception:
        pass
    return None


def get_api_key() -> str | None:
    """環境変数 / .env / st.secrets / セッション入力の順で API キーを探す（整形済み）。"""
    return clean_api_key(_raw_api_key())


def _raw_api_key() -> str | None:
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if key:
        return key
    try:
        import streamlit as st

        try:
            key = st.secrets.get("GEMINI_API_KEY")  # type: ignore[attr-defined]
        except Exception:
            key = None
        if key:
            return key
        return st.session_state.get("gemini_api_key") or None
    except Exception:
        return None
