"""アップロードされたファイル（PDF / Word / テキスト / Excel / CSV）の読み込み。"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from . import config

SUPPORTED_TYPES = ["pdf", "docx", "txt", "md", "csv", "xlsx"]


@dataclass
class ParsedFile:
    name: str
    kind: str  # "pdf" | "text" | "table"
    data: bytes | None = None  # PDF の生バイト列
    text: str = ""  # Gemini に渡すテキスト
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)  # プレビュー用
    note: str = ""  # ページ数などの補足
    error: str = ""


def _truncate(text: str) -> str:
    if len(text) > config.MAX_TEXT_CHARS:
        return text[: config.MAX_TEXT_CHARS] + f"\n\n…（{len(text) - config.MAX_TEXT_CHARS:,} 文字省略）"
    return text


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp932", "shift_jis", "euc-jp"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _df_to_markdown(df: pd.DataFrame, title: str) -> str:
    df = df.dropna(how="all").dropna(axis=1, how="all")
    lines = [f"#### {title}（{len(df):,} 行 × {len(df.columns)} 列）"]
    shown = df.head(config.MAX_TABLE_ROWS)
    try:
        lines.append(shown.to_markdown(index=False))
    except Exception:
        lines.append(shown.to_csv(index=False))
    if len(df) > config.MAX_TABLE_ROWS:
        lines.append(f"…（残り {len(df) - config.MAX_TABLE_ROWS:,} 行は省略。以下は数値列の統計量）")
        num = df.select_dtypes("number")
        if not num.empty:
            try:
                lines.append(num.describe().to_markdown())
            except Exception:
                lines.append(num.describe().to_csv())
    return "\n\n".join(lines)


def parse_file(name: str, data: bytes) -> ParsedFile:
    ext = Path(name).suffix.lower().lstrip(".")
    try:
        if ext == "pdf":
            note = ""
            try:
                from pypdf import PdfReader

                note = f"{len(PdfReader(io.BytesIO(data)).pages)} ページ"
            except Exception:
                note = "ページ数を取得できませんでした"
            return ParsedFile(name=name, kind="pdf", data=data, note=note)

        if ext == "docx":
            from docx import Document

            doc = Document(io.BytesIO(data))
            chunks = [p.text for p in doc.paragraphs if p.text.strip()]
            for ti, table in enumerate(doc.tables, 1):
                rows = [" | ".join(c.text.strip() for c in row.cells) for row in table.rows]
                chunks.append(f"\n[表{ti}]\n" + "\n".join(rows))
            text = "\n".join(chunks)
            return ParsedFile(name=name, kind="text", text=_truncate(text), note=f"{len(text):,} 文字")

        if ext in ("txt", "md"):
            text = _decode(data)
            return ParsedFile(name=name, kind="text", text=_truncate(text), note=f"{len(text):,} 文字")

        if ext == "csv":
            text = _decode(data)
            df = pd.read_csv(io.StringIO(text))
            return ParsedFile(
                name=name, kind="table", text=_truncate(_df_to_markdown(df, name)),
                tables={name: df}, note=f"{len(df):,} 行",
            )

        if ext == "xlsx":
            sheets = pd.read_excel(io.BytesIO(data), sheet_name=None)
            md = "\n\n".join(_df_to_markdown(df, f"シート: {s}") for s, df in sheets.items())
            return ParsedFile(
                name=name, kind="table", text=_truncate(md),
                tables=dict(sheets), note=f"{len(sheets)} シート",
            )

        return ParsedFile(name=name, kind="text", error=f"未対応の形式です: .{ext}")
    except Exception as e:  # noqa: BLE001
        return ParsedFile(name=name, kind="text", error=f"読み込みに失敗しました: {e}")


def parse_uploads(uploaded_files) -> list[ParsedFile]:
    """st.file_uploader の戻り値（リスト）を解析する。"""
    return [parse_file(f.name, f.getvalue()) for f in (uploaded_files or [])]
