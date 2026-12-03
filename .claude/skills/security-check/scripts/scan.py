"""Streamlit 株分析アプリの機械的なセキュリティスキャン。

使い方（プロジェクトのルートで）:
    .\\.venv\\Scripts\\python.exe .claude/skills/security-check/scripts/scan.py [--root .] [--no-audit]

結果は JSON で標準出力に出す。ここで出るのは「候補」であり、深刻度の最終判断は
SKILL.md の手順に沿って Claude がコードの文脈を読んで行う。

秘密情報の扱い: 検出したキーらしき文字列は、先頭4文字と長さ以外を必ず伏せる。
.env の中身そのものは出力しない。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", ".agents", ".claude", "node_modules", "security-reports"}
TEXT_EXT = {".py", ".toml", ".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".cfg", ".ini", ".example"}

# Gemini / Google の API キーの形。旧形式 AIza...、新形式 AQ.xxx.yyy の両方を拾う
KEY_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"\bAQ\.[0-9A-Za-z_\-]{8,}\.[0-9A-Za-z_\-.]{8,}"),
    re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[=:]\s*['\"]([^'\"\s]{16,})['\"]"),
]

CODE_PATTERNS = {
    "unsafe_html": re.compile(r"unsafe_allow_html\s*=\s*True"),
    "components_html": re.compile(r"components\.(v1\.)?html\(|st\.html\("),
    "exception_shown": re.compile(r"st\.(error|warning|exception|write|info)\([^)]*(\{e\}|str\(e\)|\bev\[|\be\b\))"),
    "dangerous_call": re.compile(r"\b(eval|exec)\(|pickle\.loads?\(|yaml\.load\(|os\.system\(|subprocess\.|shell=True"),
    "files_upload": re.compile(r"files\.upload\("),
    "files_delete": re.compile(r"files\.delete\("),
    "shared_dir_write": re.compile(r"C:\\\\Users\\\\Public|\"PUBLIC\"|ProgramData|gettempdir\(\)"),
    "markdown_render": re.compile(r"st\.(markdown|write|write_stream|caption)\("),
    "http_plain": re.compile(r"['\"]http://(?!localhost|127\.0\.0\.1)"),
}


# st.markdown("固定文字列") のように f-string でない文字列リテラルだけを渡している行
LITERAL_ONLY = re.compile(r"st\.(markdown|write|caption)\(\s*(\"[^\"{]*\"|'[^'{]*')\s*($|[,)+])")


def mask(s: str) -> str:
    return f"{s[:4]}…（{len(s)}文字）"


def iter_files(root: Path):
    for p in root.rglob("*"):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_file() and (p.suffix in TEXT_EXT or p.name.startswith(".")):
            yield p


def rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


def scan_secrets(root: Path) -> list[dict]:
    hits = []
    for p in iter_files(root):
        if p.name == ".env":  # 本物のキーを置く場所。別途 check_env で扱う
            continue
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for i, line in enumerate(lines, 1):
            for pat in KEY_PATTERNS:
                for m in pat.finditer(line):
                    val = m.group(m.lastindex or 0) if m.lastindex else m.group(0)
                    hits.append({"file": rel(root, p), "line": i, "match": mask(val)})
    return hits


def check_env(root: Path) -> dict:
    env = root / ".env"
    gi = root / ".gitignore"
    gi_lines = gi.read_text(encoding="utf-8", errors="replace").splitlines() if gi.exists() else []
    gi_set = {l.strip() for l in gi_lines}
    out = {
        "env_exists": env.exists(),
        "env_has_key": False,
        "gitignore_exists": gi.exists(),
        "gitignore_env": ".env" in gi_set or "*.env" in gi_set,
        "gitignore_secrets_toml": any("secrets.toml" in l for l in gi_set),
        "secrets_toml_exists": (root / ".streamlit" / "secrets.toml").exists(),
        "env_example_has_value": False,
        "is_git_repo": (root / ".git").exists(),
        "env_tracked_by_git": None,
    }
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            k, _, v = line.partition("=")
            if k.strip() in ("GEMINI_API_KEY", "GOOGLE_API_KEY") and v.strip():
                out["env_has_key"] = True
    ex = root / ".env.example"
    if ex.exists():
        for line in ex.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().startswith("#"):
                continue
            k, _, v = line.partition("=")
            if "KEY" in k.upper() and v.strip():
                out["env_example_has_value"] = True
    if out["is_git_repo"]:
        try:
            r = subprocess.run(["git", "ls-files", ".env", ".streamlit/secrets.toml"], cwd=root,
                               capture_output=True, text=True, timeout=20)
            out["env_tracked_by_git"] = [x for x in r.stdout.splitlines() if x]
        except Exception as e:  # noqa: BLE001
            out["env_tracked_by_git"] = f"git 実行失敗: {e}"
    return out


def check_streamlit_config(root: Path) -> dict:
    cfg = root / ".streamlit" / "config.toml"
    if not cfg.exists():
        return {"exists": False}
    try:
        import tomllib

        data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"exists": True, "parse_error": str(e)}
    server = data.get("server", {})
    return {
        "exists": True,
        # 未設定だと Streamlit は全インターフェースで待ち受ける（同じ LAN から開ける）
        "server.address": server.get("address"),
        "server.maxUploadSize_MB": server.get("maxUploadSize", 200),
        "server.enableXsrfProtection": server.get("enableXsrfProtection", True),
        "server.enableCORS": server.get("enableCORS", True),
        "client.showErrorDetails": data.get("client", {}).get("showErrorDetails"),
        "browser.gatherUsageStats": data.get("browser", {}).get("gatherUsageStats"),
    }


def scan_code(root: Path) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {k: [] for k in CODE_PATTERNS}
    for p in iter_files(root):
        if p.suffix != ".py":
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        for i, line in enumerate(lines, 1):
            for name, pat in CODE_PATTERNS.items():
                if name == "markdown_render" and (LITERAL_ONLY.search(line) or "DISCLAIMER" in line):
                    continue  # 固定文字列の表示は外部入力を含まないので候補にしない
                if pat.search(line):
                    found[name].append({"file": rel(root, p), "line": i, "code": line.strip()[:160]})
    return found


def check_requirements(root: Path) -> dict:
    req = root / "requirements.txt"
    if not req.exists():
        return {"exists": False}
    lines = [l.strip() for l in req.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    return {
        "exists": True,
        "unpinned": [l for l in lines if "==" not in l],
        "lock_file": any((root / n).exists() for n in ("requirements.lock", "uv.lock", "poetry.lock")),
    }


def run_pip_audit(root: Path) -> dict:
    py = root / ".venv" / "Scripts" / "python.exe"
    if not py.exists():
        py = root / ".venv" / "bin" / "python"
    if not py.exists():
        return {"status": "skipped", "reason": ".venv が見つからない"}
    chk = subprocess.run([str(py), "-m", "pip_audit", "--version"], capture_output=True, text=True)
    if chk.returncode != 0:
        return {"status": "not_installed",
                "hint": f'"{py}" -m pip install pip-audit を実行してから再スキャンする'}
    r = subprocess.run([str(py), "-m", "pip_audit", "--format", "json", "--progress-spinner", "off"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"status": "error", "stderr": r.stderr[-2000:]}
    deps = data.get("dependencies", data if isinstance(data, list) else [])
    vulns = [
        {"package": d["name"], "version": d.get("version"),
         "id": v.get("id"), "aliases": v.get("aliases", []), "fix_versions": v.get("fix_versions", []),
         "description": (v.get("description") or "")[:300]}
        for d in deps for v in d.get("vulns", [])
    ]
    skipped = [{"package": d["name"], "reason": d.get("skip_reason")} for d in deps if d.get("skip_reason")]
    return {"status": "ok", "packages_checked": len(deps), "vulnerabilities": vulns, "skipped": skipped}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--no-audit", action="store_true", help="pip-audit を実行しない")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    code = scan_code(root)
    # files.upload があるのに files.delete がない = Gemini 側にアップロードしたファイルが残る
    code["files_upload_without_delete"] = code["files_upload"] if not code["files_delete"] else []
    result = {
        "root": str(root),
        "secrets_in_files": scan_secrets(root),
        "env": check_env(root),
        "streamlit_config": check_streamlit_config(root),
        "code": code,
        "requirements": check_requirements(root),
        "pip_audit": {"status": "skipped", "reason": "--no-audit"} if args.no_audit else run_pip_audit(root),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
