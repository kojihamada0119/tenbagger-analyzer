"""Windows で日本語を含むパスにプロジェクトがある場合の SSL 証明書対策。

yfinance が内部で使う curl_cffi(libcurl) は、非 ASCII パスの CA ファイルを読めず
"curl: (77) error adding trust anchors" で失敗する。certifi の証明書を ASCII のみの
パスへコピーし、SSL_CERT_FILE で指すようにする（yfinance の import 前に実行すること）。
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


def _is_ascii(p: str) -> bool:
    return all(ord(c) < 128 for c in p)


def apply() -> None:
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("CURL_CA_BUNDLE"):
        return
    try:
        import certifi
    except ImportError:
        return
    src = certifi.where()
    if _is_ascii(src):
        return
    candidates = [tempfile.gettempdir(), os.environ.get("PUBLIC", r"C:\Users\Public"), r"C:\ProgramData"]
    for d in candidates:
        if not d or not _is_ascii(d):
            continue
        try:
            dst = Path(d) / "tenbagger_cacert.pem"
            if not dst.exists() or dst.stat().st_size != Path(src).stat().st_size:
                shutil.copyfile(src, dst)
            os.environ["SSL_CERT_FILE"] = str(dst)
            return
        except OSError:
            continue


apply()
