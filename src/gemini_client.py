"""Gemini API 呼び出しのラッパー（google-genai SDK）。"""
from __future__ import annotations

import io
from typing import Iterator, Sequence, Type, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from . import config
from .file_parser import ParsedFile

T = TypeVar("T", bound=BaseModel)


class GeminiError(RuntimeError):
    pass


def get_client(api_key: str | None = None) -> genai.Client:
    key = api_key or config.get_api_key()
    if not key:
        raise GeminiError("Gemini API キーが設定されていません。サイドバーまたは .env で設定してください。")
    return genai.Client(api_key=key)


def list_models(api_key: str | None = None) -> list[str]:
    """generateContent に対応した Gemini モデル名の一覧を返す（失敗時は既定リスト）。"""
    try:
        client = get_client(api_key)
        names: list[str] = []
        for m in client.models.list():
            name = (m.name or "").removeprefix("models/")
            actions = getattr(m, "supported_actions", None) or []
            if not name.startswith("gemini"):
                continue
            if actions and "generateContent" not in actions:
                continue
            if any(x in name for x in ("embedding", "tts", "image", "audio", "live", "banana", "veo", "imagen")):
                continue
            names.append(name)
        return sorted(set(names), reverse=True) or list(config.FALLBACK_MODELS)
    except Exception:
        return list(config.FALLBACK_MODELS)


# ---------------------------------------------------------------- parts
def files_to_parts(client: genai.Client, files: Sequence[ParsedFile]) -> list[types.Part]:
    """解析済みファイルを Gemini の Part に変換する。"""
    parts: list[types.Part] = []
    for f in files:
        if f.kind == "pdf" and f.data is not None:
            parts.append(types.Part.from_text(text=f"### 添付ファイル: {f.name}（PDF）"))
            if len(f.data) <= config.INLINE_PDF_LIMIT_BYTES:
                parts.append(types.Part.from_bytes(data=f.data, mime_type="application/pdf"))
            else:
                uploaded = client.files.upload(
                    file=io.BytesIO(f.data),
                    config=types.UploadFileConfig(mime_type="application/pdf", display_name=f.name),
                )
                parts.append(types.Part.from_uri(file_uri=uploaded.uri, mime_type="application/pdf"))
        elif f.text:
            parts.append(types.Part.from_text(text=f"### 添付ファイル: {f.name}\n\n{f.text}"))
    return parts


def _contents(client: genai.Client, prompt: str, files: Sequence[ParsedFile] | None) -> list[types.Content]:
    parts = files_to_parts(client, files or [])
    parts.append(types.Part.from_text(text=prompt))
    return [types.Content(role="user", parts=parts)]


# ---------------------------------------------------------------- calls
def generate(
    prompt: str,
    model: str,
    files: Sequence[ParsedFile] | None = None,
    system: str | None = None,
    api_key: str | None = None,
) -> str:
    client = get_client(api_key)
    try:
        resp = client.models.generate_content(
            model=model,
            contents=_contents(client, prompt, files),
            config=types.GenerateContentConfig(system_instruction=system),
        )
    except Exception as e:  # noqa: BLE001
        raise GeminiError(f"Gemini API エラー: {e}") from e
    return resp.text or ""


def generate_json(
    prompt: str,
    schema: Type[T],
    model: str,
    files: Sequence[ParsedFile] | None = None,
    system: str | None = None,
    api_key: str | None = None,
) -> T:
    """Pydantic モデルを response_schema にして構造化出力を得る。"""
    client = get_client(api_key)
    try:
        resp = client.models.generate_content(
            model=model,
            contents=_contents(client, prompt, files),
            config=types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
    except Exception as e:  # noqa: BLE001
        raise GeminiError(f"Gemini API エラー: {e}") from e
    if isinstance(resp.parsed, schema):
        return resp.parsed
    try:
        return schema.model_validate_json(resp.text or "{}")
    except Exception as e:  # noqa: BLE001
        raise GeminiError(f"AI の応答を解析できませんでした: {e}\n---\n{resp.text}") from e


def stream_chat(
    history: Sequence[dict],
    model: str,
    files: Sequence[ParsedFile] | None = None,
    system: str | None = None,
    api_key: str | None = None,
) -> Iterator[str]:
    """会話履歴 [{role: user|assistant, content: str}] を送り、応答をストリームで返す。

    添付ファイルは最初のユーザーメッセージの先頭に付ける。
    """
    client = get_client(api_key)
    contents: list[types.Content] = []
    for i, msg in enumerate(history):
        role = "model" if msg["role"] == "assistant" else "user"
        parts: list[types.Part] = []
        if i == 0 and files:
            parts.extend(files_to_parts(client, files))
        parts.append(types.Part.from_text(text=msg["content"]))
        contents.append(types.Content(role=role, parts=parts))
    try:
        for chunk in client.models.generate_content_stream(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(system_instruction=system),
        ):
            if chunk.text:
                yield chunk.text
    except Exception as e:  # noqa: BLE001
        raise GeminiError(f"Gemini API エラー: {e}") from e
