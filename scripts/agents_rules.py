#!/usr/bin/env python3
# PURPOSE: Check each repository against the machine-checkable rules in its root AGENTS.md and fail on any break.
"""PURPOSE: Check each repository against the machine-checkable rules in its root AGENTS.md and fail on any break."""
from __future__ import annotations

import argparse
import json
sys_dont_write = True
import os
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

RULE_DESCRIPTIONS = {
    "purpose-header": "Every source file has a PURPOSE line at the top (Chenzo rule: every file states its purpose).",
    "no-any": "No TypeScript or JavaScript `any` type or cast that silences a diagnostic.",
    "no-ts-suppression": "No `@ts-ignore` or `@ts-nocheck` comment.",
    "strict-config": "Every tsconfig enables `compilerOptions.strict`.",
    "no-empty-catch": "No empty `catch` or `except` block without a `strict: <reason>` record.",
    "no-secrets": "No private key, token or hard-coded credential in a tracked file.",
    "dry-run-default": "`DRY_RUN` never defaults to false in an example or config file.",
    "generated-blocks": "Generated block markers are balanced in Markdown and HTML.",
    "policy-floor": "`policy.json` keeps `minProfitOverGasUsd` at 0 when the field exists (m321).",
    "active-referenced": "Every file listed active in docs/FILE_PURPOSES.md is referenced.",
}

SECRET_RULES = [
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----(?:\r?\n|\\n)[A-Za-z0-9+/=]{20,}")),
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github-token", re.compile(r"(?:ghp_|gho_|ghu_|ghs_|ghr_)[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("openai-anthropic-key", re.compile(r"(?<![A-Za-z0-9_-])sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{32,}")),
    ("slack-token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("google-api-key", re.compile(r"AIza[0-9A-Za-z_-]{30,}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,}")),
    ("hardcoded-credential", re.compile(r"(?i)(?:password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key)\s*[:=]\s*['\"]([A-Za-z0-9_\-+/=]{16,})['\"]")),
]
JS_EXTS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
PY_EXTS = {".py"}


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def git_files(root: Path) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True, check=True,
        ).stdout.decode("utf-8", "replace")
    except Exception:
        out = ""
    files = []
    for rel in out.split("\0"):
        if not rel or rel.startswith((".recon/", ".repos/", ".git/")) or "/__pycache__/" in "/" + rel or rel.endswith(".pyc"):
            continue
        if (root / rel).is_file():
            files.append(rel)
    return sorted(set(files))


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"agents-rules: cannot parse {path}: {exc}")
        return default


def load_config(root: Path) -> dict:
    cfg = load_json(root / "docs" / "agents-rules.json", {})
    cfg.setdefault("repo", root.name)
    cfg.setdefault("rules", ["purpose-header", "no-any", "no-ts-suppression", "strict-config", "no-empty-catch", "no-secrets", "dry-run-default", "generated-blocks", "policy-floor"])
    cfg.setdefault("disabledRules", {})
    cfg.setdefault("excludePaths", [])
    cfg.setdefault("secretScanExclude", ["package-lock.json", "npm-shrinkwrap.json", "docs/FILE_PURPOSES.md"])
    cfg.setdefault("secretAllowlist", [])
    cfg.setdefault("legacyExceptions", [])
    return cfg


def excluded(rel: str, cfg: dict, prefixes: list[str] | None = None) -> bool:
    for pref in (prefixes if prefixes is not None else cfg.get("excludePaths", [])):
        if rel == pref or rel.startswith(pref):
            return True
    return False


def read_text(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except Exception:
        return None
    if b"\0" in raw[:8192]:
        return None
    return raw.decode("utf-8", "replace")


def blank_strings(text: str) -> str:
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            if j == -1:
                j = n
            out.append(" " * (j - i))
            i = j
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:j]))
            i = j
            continue
        if c in ("'", '"', "`"):
            q = c
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == q:
                    j += 1
                    break
                j += 1
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def strip_js_comments_keep_strings(text: str) -> str:
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c in ("'", '"'):
            q = c
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == q:
                    j += 1
                    break
                j += 1
            out.append(text[i:j])
            i = j
        elif c == "/" and nxt == "/":
            j = text.find("\n", i)
            i = n if j == -1 else j
        elif c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def strip_js_comments(text: str) -> str:
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = text.find("\n", i)
            if j == -1:
                j = n
            out.append("\n" if j < n else "")
            i = j
        elif c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            seg_end = n if j == -1 else j + 2
            out.append("\n" * text[i:seg_end].count("\n"))
            i = seg_end
        elif c in ("'", '"', "`"):
            q = c
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == q:
                    j += 1
                    break
                j += 1
            out.append(" " * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def blank_regex_literals(code: str) -> str:
    out = list(code)
    i, n = 0, len(code)
    prev_sig = ""
    while i < n:
        c = code[i]
        if c == "/" and i + 1 < n and code[i + 1] not in ("/", "*"):
            if prev_sig == "" or prev_sig in "=(:,[!&|?{};+-*%^~<>":
                j = i + 1
                in_class = False
                while j < n:
                    ch = code[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "[":
                        in_class = True
                    elif ch == "]":
                        in_class = False
                    elif ch == "/" and not in_class:
                        j += 1
                        while j < n and code[j].isalpha():
                            j += 1
                        break
                    elif ch == "\n":
                        break
                    j += 1
                for k in range(i, j):
                    if out[k] != "\n":
                        out[k] = " "
                i = j
                prev_sig = ")"
                continue
        if not c.isspace():
            prev_sig = c
        i += 1
    return "".join(out)


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def check_no_any(rel: str, text: str) -> list[tuple[int, str]]:
    code = blank_regex_literals(strip_js_comments(text))
    errs = []
    for m in re.finditer(r"(?::\s*any\b|\bas\s+any\b|<any>|\bany\[\])", code):
        ln = line_of(code, m.start())
        errs.append((ln, "uses `any` to silence a type"))
    return errs


def check_ts_suppression(rel: str, text: str) -> list[tuple[int, str]]:
    errs = []
    for m in re.finditer(r"(?m)^\s*(?://+|/\*+|\*)\s*@ts-(ignore|nocheck)\b", text):
        errs.append((line_of(text, m.start()), f"uses @ts-{m.group(1)}"))
    return errs


def check_empty_catch_js(rel: str, text: str) -> list[tuple[int, str]]:
    errs = []
    code = blank_strings(text)
    for m in re.finditer(r"\bcatch\s*(?:\([^)]*\))?\s*\{", code):
        start = code.find("{", m.start())
        depth = 0
        j = start
        n = len(code)
        while j < n:
            ch = code[j]
            if ch == "/" and j + 1 < n and code[j + 1] == "/":
                k = code.find("\n", j)
                j = n if k == -1 else k
                continue
            if ch == "/" and j + 1 < n and code[j + 1] == "*":
                k = code.find("*/", j + 2)
                j = n if k == -1 else k + 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        block = text[start + 1:j] if j < n else ""
        body = strip_js_comments(block).strip()
        if body == "" and "strict:" not in block:
            errs.append((line_of(text, m.start()), "empty catch block without `strict: <reason>`"))
    return errs


def check_empty_except_py(rel: str, text: str) -> list[tuple[int, str]]:
    errs = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)except\b[^#]*:(.*)$", line)
        if not m:
            continue
        indent = len(m.group(1))
        rest = m.group(2)
        if "strict:" in line:
            continue
        j = i + 1
        body = []
        region = []
        while j < len(lines):
            nxt = lines[j]
            if nxt.strip() == "":
                j += 1
                continue
            if nxt.strip().startswith("#"):
                region.append(nxt)
                j += 1
                continue
            if len(nxt) - len(nxt.lstrip()) <= indent:
                break
            body.append(nxt)
            region.append(nxt)
            j += 1
        if body and re.match(r"^\s*(pass|\.\.\.)\b", body[0]) and len(body) == 1:
            if "strict:" not in "\n".join(region):
                errs.append((i + 1, "empty except block without `strict: <reason>`"))
    return errs


def check_strict_configs(root: Path, files: list[str]) -> list[tuple[str, int, str]]:
    errs = []
    for rel in files:
        base = os.path.basename(rel)
        if "/" in rel or not re.match(r"^tsconfig.*\.json$", base):
            continue
        p = root / rel
        raw = read_text(p) or ""
        cleaned = strip_js_comments_keep_strings(raw)
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
        try:
            data = json.loads(cleaned)
        except Exception:
            errs.append((rel, 1, "tsconfig is not valid JSON"))
            continue
        co = data.get("compilerOptions")
        strict = co.get("strict") if isinstance(co, dict) else None
        if strict is not True:
            ext = data.get("extends")
            if isinstance(ext, str) and ext.startswith("."):
                base = (p.parent / ext).resolve()
                if base.exists():
                    base_raw = strip_js_comments_keep_strings(read_text(base) or "")
                    base_raw = re.sub(r",\s*([}\]])", r"\1", base_raw)
                    try:
                        bco = json.loads(base_raw).get("compilerOptions", {})
                        if bco.get("strict") is True:
                            strict = True
                    except Exception:
                        pass  # strict: a base tsconfig that cannot be parsed cannot set strict
        if strict is not True:
            errs.append((rel, 1, "compilerOptions.strict is not true"))
    return errs


def check_secrets(root: Path, files: list[str], cfg: dict) -> list[tuple[str, int, str]]:
    errs = []
    allow = {(a.get("path"), a.get("rule")) for a in cfg.get("secretAllowlist", [])}
    for rel in files:
        if excluded(rel, cfg, cfg.get("secretScanExclude", [])):
            continue
        text = read_text(root / rel)
        if text is None or len(text) > 2_000_000:
            continue
        for rule, rx in SECRET_RULES:
            if (rel, rule) in allow:
                continue
            for m in rx.finditer(text):
                if rule == "hardcoded-credential":
                    val = m.group(1)
                    low = val.lower()
                    if ("/" in val or "\\" in val or val.isupper() and "_" in val
                            or val.startswith(("process.", "${", "YOUR_", "CHANGE_", "REPLACE", "KEYS_"))
                            or any(w in low for w in ("test", "fake", "mock", "sentinel", "example", "dummy", "sample", "placeholder", "value", "changeme"))
                            or not (any(ch.isdigit() for ch in val) and any(ch.isalpha() for ch in val))):
                        continue
                if rule == "jwt":
                    val = m.group(0)
                    sig = val.rsplit(".", 1)[-1]
                    if len(set(sig)) <= 2 or "zzzz" in val.lower() or "example" in val.lower():
                        continue
                errs.append((rel, line_of(text, m.start()), f"possible secret ({rule}); value not printed"))
                break
    return errs


def check_dry_run(root: Path, files: list[str], cfg: dict) -> list[tuple[str, int, str]]:
    errs = []
    for rel in files:
        base = os.path.basename(rel)
        if not (base.startswith(".env") or base.endswith(".example")):
            continue
        text = read_text(root / rel) or ""
        for i, line in enumerate(text.splitlines(), 1):
            if re.match(r"^\s*(?:export\s+)?DRY_RUN\s*=\s*['\"]?false\b", line):
                errs.append((rel, i, "DRY_RUN defaults to false in an example file"))
    return errs


def check_generated_blocks(root: Path, files: list[str]) -> list[tuple[str, int, str]]:
    errs = []
    for rel in files:
        if not rel.endswith((".md", ".html", ".htm")):
            continue
        text = read_text(root / rel)
        if text is None:
            continue
        opens = len(re.findall(r"<!--\s*GENERATED:", text))
        closes = len(re.findall(r"<!--\s*/GENERATED:", text))
        if opens != closes:
            errs.append((rel, 1, f"unbalanced generated blocks ({opens} open, {closes} close)"))
    return errs


def check_policy_floor(root: Path, files: list[str]) -> list[tuple[str, int, str]]:
    errs = []
    for rel in files:
        if os.path.basename(rel) != "policy.json":
            continue
        data = load_json(root / rel, None)
        if isinstance(data, dict) and "minProfitOverGasUsd" in data:
            try:
                val = float(data["minProfitOverGasUsd"])
            except Exception:
                errs.append((rel, 1, "minProfitOverGasUsd is not a number"))
                continue
            if val != 0:
                errs.append((rel, 1, f"minProfitOverGasUsd is {val}, must be 0 (m321)"))
    return errs


def run(root: Path, report: bool = False) -> int:
    cfg = load_config(root)
    files = git_files(root)
    rules = [r for r in cfg.get("rules", []) if r not in cfg.get("disabledRules", {})]
    failures: list[tuple[str, str, int, str]] = []
    stats = {"files": len(files), "rules": rules}

    if "purpose-header" in rules:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import file_purposes as fp
        for rel in fp.check_purpose_headers(root):
            failures.append(("purpose-header", rel, 1, "source file has no PURPOSE line"))
        # active files referenced check (uses the generated index state)
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "file_purposes.py"), "--check"], cwd=root, capture_output=True, text=True)
        for line in proc.stdout.splitlines():
            if line.startswith("UNREFERENCED_ACTIVE "):
                rel = line.split(" ", 1)[1].split(":", 1)[0]
                failures.append(("active-referenced", rel, 1, "listed active but no file references it"))

    for rel in files:
        if excluded(rel, cfg):
            continue
        ext = os.path.splitext(rel)[1].lower()
        if ext in JS_EXTS:
            text = read_text(root / rel) or ""
            if "no-any" in rules:
                for ln, msg in check_no_any(rel, text):
                    failures.append(("no-any", rel, ln, msg))
            if "no-ts-suppression" in rules:
                for ln, msg in check_ts_suppression(rel, text):
                    failures.append(("no-ts-suppression", rel, ln, msg))
            if "no-empty-catch" in rules:
                for ln, msg in check_empty_catch_js(rel, text):
                    failures.append(("no-empty-catch", rel, ln, msg))
        elif ext in PY_EXTS and "no-empty-catch" in rules:
            text = read_text(root / rel) or ""
            for ln, msg in check_empty_except_py(rel, text):
                failures.append(("no-empty-catch", rel, ln, msg))

    if "strict-config" in rules:
        for rel, ln, msg in check_strict_configs(root, files):
            failures.append(("strict-config", rel, ln, msg))
    if "no-secrets" in rules:
        for rel, ln, msg in check_secrets(root, files, cfg):
            failures.append(("no-secrets", rel, ln, msg))
    if "dry-run-default" in rules:
        for rel, ln, msg in check_dry_run(root, files, cfg):
            failures.append(("dry-run-default", rel, ln, msg))
    if "generated-blocks" in rules:
        for rel, ln, msg in check_generated_blocks(root, files):
            failures.append(("generated-blocks", rel, ln, msg))
    if "policy-floor" in rules:
        for rel, ln, msg in check_policy_floor(root, files):
            failures.append(("policy-floor", rel, ln, msg))

    # legacy exceptions keyed by rule + path
    legacy = {(e.get("rule"), e.get("path")) for e in cfg.get("legacyExceptions", [])}
    kept = []
    for f in failures:
        if (f[0], f[1]) in legacy:
            continue
        kept.append(f)
    if report:
        out = {"repo": cfg["repo"], "stats": stats, "failures": [{"rule": r, "path": p, "line": l, "message": m} for r, p, l, m in kept]}
        print(json.dumps(out, indent=1))
        return 0
    if kept:
        for rule, rel, ln, msg in kept:
            print(f"AGENTS-RULE {rule} {rel}:{ln} {msg}")
        print(f"agents-rules: FAILED with {len(kept)} break(s) across rules: {', '.join(rules)}")
        return 1
    print(f"agents-rules: OK ({len(files)} files scanned; rules: {', '.join(rules)})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="AGENTS.md rules gate.")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--root", default="")
    args = ap.parse_args()
    root = Path(args.root).resolve() if args.root else repo_root()
    return run(root, report=args.report)


if __name__ == "__main__":
    sys.exit(main())
