#!/usr/bin/env python3
# PURPOSE: Operator script that runs file purposes for Hydra-termux.
"""PURPOSE: Generate docs/FILE_PURPOSES.md, add a PURPOSE line to each source file, and fail when a source file lacks a purpose or an active file is unreferenced."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

CONFIG_PATH = "docs/file-purposes.json"
INDEX_PATH = "docs/FILE_PURPOSES.md"
STATUSES = ("active", "unused", "orphaned", "duplicate", "missing")

CODE_EXTS = {
    ".cjs", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".py", ".sol", ".sh", ".bash",
    ".sql", ".css", ".html", ".htm", ".service", ".timer", ".conf", ".yml", ".yaml",
    ".toml", ".go", ".rs", ".rb", ".java", ".kt", ".swift", ".dart", ".lua", ".pl",
    ".ps1", ".bat", ".cmd", ".env",
}
COMMENT_STYLE = {
    ".py": "hash", ".sh": "hash", ".bash": "hash", ".yml": "hash", ".yaml": "hash",
    ".toml": "hash", ".service": "hash", ".timer": "hash", ".conf": "hash",
    ".sql": "sql", ".css": "css", ".html": "html", ".htm": "html", ".sol": "slash",
    ".cjs": "slash", ".js": "slash", ".mjs": "slash", ".jsx": "slash",
    ".ts": "slash", ".tsx": "slash",
}
FILENAME_STYLE = {"Dockerfile": "hash", "Makefile": "hash", "Procfile": "hash"}

ALWAYS_ROOT = {
    "README.md", "AGENTS.md", "LICENSE", "LICENSE.md", "LICENCE", "CHANGELOG.md",
    "CHANGES.md", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md", "package.json",
    "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock",
    "tsconfig.json", "tsconfig.scripts.json", "jsconfig.json", "foundry.toml",
    "remappings.txt", "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg",
    "Dockerfile", "docker-compose.yml", "docker-compose.yaml", ".gitignore",
    ".gitattributes", ".editorconfig", ".dockerignore", ".nojekyll", "CNAME",
    "vercel.json", "fly.toml", "render.yaml", "uvicorn.log", "eslint.config.mjs",
    "vitest.config.ts", "next.config.ts", ".eslintrc.cjs", "MANIFEST.in",
}
ALWAYS_SUFFIXES = (
    "tsconfig.json", "tsconfig.base.json", "vitest.config.ts", "vitest.config.mjs",
    "vite.config.ts", "vite.config.js", "eslint.config.mjs", ".eslintrc.cjs",
    "next.config.ts", "next.config.mjs", "tailwind.config.ts", "postcss.config.mjs",
)
ALWAYS_PREFIXES = (".github/", ".githooks/", ".claude/")
TEST_PREFIXES = ("tests/", "test/", "tests-red/")
INGESTED_PREFIXES = ("docs/api/", "docs/etherscan/", "docs/google/")
FRAMEWORK_FILES = {
    INDEX_PATH, CONFIG_PATH, "scripts/file_purposes.py", "scripts/agents_rules.py",
    "docs/agents-rules.json",
}
STOP_STEMS: set[str] = set()
SECRET_RE = re.compile(
    r"(-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
    r"|AKIA[0-9A-Z]{16}"
    r"|ghp_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|sk-[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,})"
)
PURPOSE_RE = re.compile(r"(?im)^\s*(?://|#|--|/\*|<!--)?\s*PURPOSE\s*:\s*(.+?)\s*(?:\*/|-->)?\s*$")
TOKEN_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./@-]*")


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
        if not rel:
            continue
        if rel.startswith((".recon/", ".repos/", ".git/")) or "/__pycache__/" in "/" + rel or rel.endswith(".pyc"):
            continue
        p = root / rel
        if p.is_file() and p.stat().st_size >= 0:
            files.append(rel)
    if INDEX_PATH not in files:
        files.append(INDEX_PATH)
    return sorted(set(files))


def load_config(root: Path) -> dict:
    p = root / CONFIG_PATH
    if p.exists():
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SystemExit(f"file-purposes: cannot parse {CONFIG_PATH}: {exc}")
    else:
        cfg = {}
    cfg.setdefault("repo", root.name)
    cfg.setdefault("purpose", f"Source repository {root.name}.")
    cfg.setdefault("headerExclude", [])
    cfg.setdefault("activePrefixes", [])
    cfg.setdefault("duplicatePrefixes", {})
    cfg.setdefault("duplicatePaths", {})
    cfg.setdefault("duplicateGroups", [])
    cfg.setdefault("overrides", {})
    cfg.setdefault("missing", {})
    cfg.setdefault("external", [])
    return cfg


def read_text(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except Exception:
        return None
    if b"\0" in raw[:8192]:
        return None
    return raw.decode("utf-8", "replace")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def comment_style(rel: str) -> str | None:
    name = os.path.basename(rel)
    if name in FILENAME_STYLE:
        return FILENAME_STYLE[name]
    ext = os.path.splitext(name)[1].lower()
    if ext in (".cjs", ".js", ".mjs", ".jsx", ".ts", ".tsx"):
        return COMMENT_STYLE.get(ext, "slash")
    return COMMENT_STYLE.get(ext)


def is_header_required(rel: str, cfg: dict, text: str | None) -> bool:
    if text is None or not text.strip():
        return False
    if comment_style(rel) is None:
        return False
    for pref in cfg.get("headerExclude", []):
        if rel == pref or rel.startswith(pref):
            return False
    return True


def clean_sentence(text: str, limit: int = 220) -> str:
    s = " ".join(str(text).split())
    s = re.sub(r"^[\-*>#/\s]+", "", s)
    s = s.strip().strip("\"'`")
    if SECRET_RE.search(s):
        return ""
    s = s.rstrip(" .;:")
    if not s:
        return ""
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0]
    if not s.endswith("."):
        s += "."
    return s[0].upper() + s[1:] if s else s


def humanize(name: str) -> str:
    base = os.path.splitext(os.path.basename(name))[0]
    base = re.sub(r"^[._]+", "", base)
    base = re.sub(r"[_\-]+", " ", base)
    base = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", base)
    base = re.sub(r"\s+", " ", base).strip()
    return base or "file"


def first_doc_line(text: str, max_lines: int = 18) -> str:
    lines = text.splitlines()[:max_lines]
    in_doc = False
    for idx, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#!"):
            continue
        if idx == 0 and line.startswith("#") and ("coding" in line or "!/usr/bin" in line or "!/bin/" in line):
            continue
        if re.search(r"SPDX-License-Identifier|PURPOSE\s*:|eslint|@ts-|^pragma |^import |^from |^use |^package |^export |^const |^let |^var |^function |^def |^class |^\"\"\"$|^'''$", line):
            if re.match(r'^("""|\'\'\')\s*(.+)$', line):
                cand = re.sub(r'^("""|\'\'\')|("""|\'\'\')$', '', line).strip()
                sent = clean_sentence(cand)
                if sent and len(cand) >= 12 and " " in cand:
                    return sent
            continue
        m = re.match(r"^(?://+|#+|--+|/\*+|\*+|<!--)\s*(.*?)\s*(?:\*/|-->)?$", line)
        if m:
            cand = m.group(1).strip()
            if re.match(r"^(TODO|FIXME|XXX|NOTE|eslint|@ts|noinspection)", cand, re.I):
                continue
            if len(cand) < 14 or " " not in cand or SECRET_RE.search(cand):
                continue
            if re.match(r"^[-=*_#\s]+$", cand):
                continue
            if re.match(r"^(const|let|var|import|export|from|return|function|class|def|if|for|while|SELECT|INSERT|UPDATE|DELETE)\b", cand):
                continue
            return clean_sentence(cand)
        # python module docstring first line
        m2 = re.match(r'^(?:"""|\'\'\')(.+?)(?:"""|\'\'\')?$', line)
        if m2 and " " in m2.group(1):
            return clean_sentence(m2.group(1))
        if re.match(r"^[A-Za-z_{].*[=;({]$", line):
            continue
        break
    return ""


def derive_purpose(rel: str, text: str, cfg: dict) -> str:
    repo = cfg["repo"]
    base = os.path.basename(rel)
    ext = os.path.splitext(base)[1].lower()
    if rel == "README.md":
        return clean_sentence(f"Main overview, setup and operating guide for {repo}")
    if base == "README.md":
        return clean_sentence(f"Directory overview for {os.path.dirname(rel) or repo}")
    if base == "AGENTS.md":
        return clean_sentence(f"Agent rules and required workflow for {repo}")
    if base in ("LICENSE", "LICENSE.md", "LICENCE"):
        return clean_sentence(f"License terms for {repo}")
    if base in ("CHANGELOG.md", "CHANGES.md"):
        return clean_sentence(f"Change history for {repo}")
    if base == "CONTRIBUTING.md":
        return clean_sentence(f"Contribution rules for {repo}")
    if base == "SECURITY.md":
        return clean_sentence(f"Security policy and reporting steps for {repo}")
    if rel == INDEX_PATH:
        return "Generated index of every file's purpose and status in this repository."
    if rel == CONFIG_PATH:
        return "Configuration for the purpose index and file verdicts."
    if rel.endswith(".md"):
        title = ""
        for line in text.splitlines()[:40]:
            m = re.match(r"^#\s+(.+?)\s*#*\s*$", line)
            if m:
                title = m.group(1)
                break
            m2 = re.search(r"\*\*Purpose[^*]*\*\*:?\s*(.+)", line)
            if m2:
                title = m2.group(1)
                break
        for pref in INGESTED_PREFIXES:
            if rel.startswith(pref):
                provider = rel.split("/")[1]
                return clean_sentence(f"Ingested {provider} reference page {base} for provider facts")
        if title:
            return clean_sentence(f"Documents {title}")
        return clean_sentence(f"Markdown document {humanize(rel)} for {repo}")
    if ext in (".json", ".jsonl"):
        return clean_sentence(f"JSON data or configuration for {humanize(rel)} in {repo}")
    if ext in (".txt", ".csv", ".tsv", ".lock", ".gz", ".zip", ".pdf", ".png", ".jpg", ".jpeg", ".ico", ".webp", ".svg"):
        if ext in (".png", ".jpg", ".jpeg", ".ico", ".webp", ".svg"):
            return clean_sentence(f"Image asset {base} used by {repo}")
        if ext in (".gz", ".zip", ".pdf"):
            return clean_sentence(f"Archive or binary asset {base} stored in {repo}")
        return clean_sentence(f"Data file {base} read or kept by {repo}")
    doc = first_doc_line(text) if text else ""
    if rel.startswith((".github/workflows/",)):
        return clean_sentence(f"GitHub Actions workflow that runs {humanize(rel)}")
    if rel.startswith(("tests/", "test/", "tests-red/")):
        return clean_sentence(f"Test file that checks {humanize(rel)} for {repo}")
    if rel.startswith(("scripts/", "tools/", "bin/")):
        return clean_sentence(f"Operator script that runs {humanize(rel)} for {repo}")
    if rel.startswith("contracts/") or ext == ".sol":
        return clean_sentence(f"Solidity source {humanize(rel)} for {repo}")
    if rel.startswith("systemd/") or ext in (".service", ".timer"):
        return clean_sentence(f"Systemd unit {base} for {repo}")
    if rel.startswith("supabase/"):
        return clean_sentence(f"Supabase schema or function {humanize(rel)} for {repo}")
    if doc:
        return doc
    return clean_sentence(f"{humanize(rel).capitalize()} module or file in {repo}")


def find_purpose_header(text: str, max_lines: int = 20) -> str:
    for line in text.splitlines()[:max_lines]:
        m = PURPOSE_RE.search(line)
        if m and m.group(1).strip():
            return clean_sentence(m.group(1))
    return ""


def add_header(text: str, rel: str, purpose: str) -> str:
    style = comment_style(rel) or "hash"
    ext = os.path.splitext(rel)[1].lower()
    purpose = purpose.rstrip(".") + "."
    if style == "slash":
        block = [f"// PURPOSE: {purpose}\n"]
    elif style == "sql":
        block = [f"-- PURPOSE: {purpose}\n"]
    elif style == "css":
        block = [f"/* PURPOSE: {purpose} */\n"]
    elif style == "html":
        block = [f"<!-- PURPOSE: {purpose} -->\n"]
    else:
        block = [f"# PURPOSE: {purpose}\n"]
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] = lines[-1] + "\n"
    i = 0
    if lines and lines[0].startswith("#!"):
        i = 1
    if ext == ".py" and i < len(lines) and re.match(r"^#.*coding[:=]", lines[i]):
        i += 1
    if ext == ".sol":
        for j in range(min(3, len(lines))):
            if "SPDX-License-Identifier" in lines[j]:
                i = max(i, j + 1)
                break
    if ext in (".html", ".htm"):
        for j in range(min(4, len(lines))):
            if lines[j].lstrip().lower().startswith("<!doctype"):
                i = max(i, j + 1)
                break
    if ext in (".yml", ".yaml") and lines and lines[0].strip() == "---":
        for j in range(1, min(30, len(lines))):
            if lines[j].strip() == "---":
                i = max(i, j + 1)
                break
    if ext == ".css" and lines and lines[0].lstrip().startswith("@charset"):
        i = 1
    new_lines = lines[:i] + block + lines[i:]
    return "".join(new_lines)


def strip_js_code(text: str) -> str:
    """Remove comments and string literals so rules do not fire on patterns inside them."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = text.find("\n", i)
            i = n if j == -1 else j
            out.append("\n")
        elif c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            seg = text[i:j + 2] if j != -1 else text[i:]
            out.append("\n" * seg.count("\n"))
            i = n if j == -1 else j + 2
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
            out.append(" ")
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def extract_tokens(text: str) -> set[str]:
    tokens = set()
    for m in TOKEN_RE.finditer(text):
        t = m.group(0).strip("./")
        if not t:
            continue
        tokens.add(t)
        if "/" in t:
            b = t.rsplit("/", 1)[-1]
            tokens.add(b)
            if "." in b[1:]:
                tokens.add(b.rsplit(".", 1)[0])
            tokens.add(t.replace("/", "."))
        if "." in t[1:]:
            stem = t.rsplit(".", 1)[0]
            tokens.add(stem)
            if "." in stem[1:]:
                tokens.add(stem.rsplit(".", 1)[0])
            if "/" not in t:
                for seg in t.split("."):
                    if len(seg) >= 3:
                        tokens.add(seg)
    return tokens


def prepare(root: Path, cfg: dict):
    files = git_files(root)
    texts: dict[str, str | None] = {}
    hashes: dict[str, str] = {}
    for rel in files:
        p = root / rel
        if not p.exists():
            continue
        texts[rel] = read_text(p)
        try:
            hashes[rel] = sha256_file(p)
        except Exception:
            hashes[rel] = ""
    # in-repo duplicates by content
    by_hash: dict[str, list[str]] = {}
    for rel, h in hashes.items():
        if not h or rel in FRAMEWORK_FILES or rel.startswith("archive/"):
            continue
        by_hash.setdefault(h, []).append(rel)
    dup_of: dict[str, str] = {}
    for h, rels in by_hash.items():
        if len(rels) < 2:
            continue
        rels = sorted(rels)
        first = rels[0]
        for r in rels[1:]:
            if r not in cfg.get("duplicatePaths", {}) and not any(r.startswith(p) for p in cfg.get("duplicatePrefixes", {})):
                dup_of[r] = f"Duplicate copy: identical content to `{first}`."
    for grp in cfg.get("duplicateGroups", []):
        reason = grp.get("reason") or f"Duplicate copy of the canonical file in {grp.get('of', 'another repo')}."
        for r in grp.get("paths", []):
            dup_of.setdefault(r, reason)
    # token corpus (exclude index itself and generated index-like files)
    counts: Counter[str] = Counter()
    own_tokens: dict[str, set[str]] = {}
    for rel, text in texts.items():
        if text is None or rel in (INDEX_PATH, CONFIG_PATH):
            continue
        if len(text) > 2_000_000:
            continue
        toks = extract_tokens(text)
        own_tokens[rel] = toks
        for t in toks:
            counts[t] += 1
    return files, texts, dup_of, counts, own_tokens


def has_reference(rel: str, pretty: str, own: set[str], counts: Counter[str], cfg: dict) -> bool:
    base = os.path.basename(rel)
    stem = base.rsplit(".", 1)[0] if "." in base[1:] else base
    needles = {rel, pretty, base}
    noext = rel.rsplit(".", 1)[0] if "." in base[1:] else rel
    needles.add(noext)
    if noext.startswith("src/"):
        needles.add(noext[4:])
    needles.add(noext.replace("/", "."))
    if noext.endswith("/__init__"):
        needles.add(noext[: -len("/__init__")].replace("/", "."))
    if len(stem) >= 3 and stem.lower() not in STOP_STEMS:
        needles.add(stem)
    for nd in needles:
        nd = nd.strip("./")
        if not nd:
            continue
        c = counts.get(nd, 0) - (1 if nd in own else 0)
        if c > 0:
            return True
    return False


def auto_referenced(rel: str, cfg: dict) -> bool:
    base = os.path.basename(rel)
    if rel in FRAMEWORK_FILES:
        return True
    if "/" not in rel and base in ALWAYS_ROOT:
        return True
    if rel.startswith(ALWAYS_PREFIXES):
        return True
    if base == "README.md" or base == "__init__.py":
        return True
    if ".test." in base or ".spec." in base:
        return True
    if any(base.endswith(suf) for suf in ALWAYS_SUFFIXES):
        return True
    if base.endswith((".d.ts", ".d.mts", ".d.cts")):
        return True
    for pref in TEST_PREFIXES:
        if rel.startswith(pref):
            return True
    for pref in cfg.get("activePrefixes", []):
        if rel.startswith(pref):
            return True
    for pref in (".agents/", "handoff/", "handoff-protocol/"):
        if rel.startswith(pref):
            return True
    return False


def compute_status(rel: str, cfg: dict, dup_of: dict[str, str], counts: Counter[str], own_tokens: dict[str, set[str]]) -> tuple[str, str]:
    overrides = cfg.get("overrides", {})
    ov = overrides.get(rel, {}) if isinstance(overrides.get(rel), dict) else {}
    base = os.path.basename(rel)
    pretty = clean_sentence(ov["purpose"]) if ov.get("purpose") else ""
    # duplicate rules
    dup_reason = ""
    if rel in cfg.get("duplicatePaths", {}):
        dup_reason = cfg["duplicatePaths"][rel] or cfg.get("duplicateReason", "Duplicate copy; the canonical file lives in another location.")
    for pref, reason in cfg.get("duplicatePrefixes", {}).items():
        if rel.startswith(pref):
            dup_reason = reason
            break
    if not dup_reason and rel in dup_of:
        dup_reason = dup_of[rel]
    referenced = auto_referenced(rel, cfg) or has_reference(rel, pretty, own_tokens.get(rel, set()), counts, cfg)
    if ov.get("status") in STATUSES:
        status = ov["status"]
    elif dup_reason:
        status = "duplicate"
    elif rel.startswith("archive/"):
        status = "unused"
    elif referenced:
        status = "active"
    else:
        status = "orphaned"
    verdict = ov.get("verdict", "")
    if not verdict:
        if status == "duplicate":
            verdict = dup_reason
        elif status == "unused":
            verdict = "dead: no caller or reader found; archived under archive/ and kept, not deleted."
        elif status == "orphaned":
            verdict = "define: kept in place and defined here; no caller or reader found."
        elif status == "missing":
            verdict = ov.get("verdict", "missing: expected by the repository but not present.")
        else:
            verdict = "used: referenced by the repository."
    return status, verdict


def render_index(root: Path, cfg: dict, files: list[str], texts: dict[str, str | None], dup_of: dict[str, str], counts: Counter[str], own_tokens: dict[str, set[str]], purposes: dict[str, str]) -> tuple[str, list[tuple[str, str]], list[tuple[str, str]]]:
    rows = []
    stats: Counter[str] = Counter()
    active_unreferenced = []
    for rel in files:
        if rel == INDEX_PATH:
            purpose = purposes.get(rel) or "Generated index of every file's purpose and status in this repository."
            status, verdict = "active", "used: generated index of every tracked file."
        else:
            text = texts.get(rel)
            purpose = purposes.get(rel) or (find_purpose_header(text) if text else "") or derive_purpose(rel, text or "", cfg)
            ov = cfg.get("overrides", {}).get(rel, {})
            if isinstance(ov, dict) and ov.get("purpose"):
                purpose = clean_sentence(ov["purpose"]) or purpose
            purpose = clean_sentence(purpose) or derive_purpose(rel, text or "", cfg)
            status, verdict = compute_status(rel, cfg, dup_of, counts, own_tokens)
            if status == "active":
                referenced = auto_referenced(rel, cfg) or has_reference(rel, "", own_tokens.get(rel, set()), counts, cfg)
                if not referenced:
                    active_unreferenced.append((rel, "listed active but no reference found"))
        rows.append((rel, purpose, status, verdict))
        stats[status] += 1
    duplicates = [(r[0], r[3]) for r in rows if r[2] == "duplicate"]
    orphaned = [(r[0], r[3]) for r in rows if r[2] in ("orphaned", "unused")]
    for path, meta in sorted(cfg.get("missing", {}).items()):
        purpose = clean_sentence(meta.get("purpose", f"Missing file {path} expected by {cfg['repo']}"))
        verdict = meta.get("verdict", "missing: expected by the repository but not present.")
        rows.append((path, purpose, "missing", verdict))
        stats["missing"] += 1
    external_rows = []
    for item in cfg.get("external", []):
        p = item.get("path", "")
        purpose = clean_sentence(item.get("purpose", "")) or f"External asset {p}."
        status = item.get("status", "duplicate")
        verdict = item.get("verdict", "external asset defined here; not stored in a repository.")
        external_rows.append((p, purpose, status, verdict))
        stats[status] += 1
    lines = []
    lines.append(f"# File purposes — {cfg['repo']}")
    lines.append("")
    lines.append("<!-- GENERATED by scripts/file_purposes.py. Do not hand-edit. Run: python3 scripts/file_purposes.py --write -->")
    lines.append("")
    lines.append(f"Repository purpose: {clean_sentence(cfg['purpose'])}")
    lines.append("")
    lines.append(f"Counts: {stats['active']} active, {stats['unused']} unused (archived), {stats['orphaned']} orphaned, {stats['duplicate']} duplicate, {stats['missing']} missing; {len(external_rows)} external.")
    lines.append("")
    lines.append("Status key: active = referenced and used; unused = dead and archived under archive/; orphaned = defined here with no caller or reader; duplicate = copy of another file or repo; missing = expected but absent.")
    lines.append("")
    lines.append("| Path | Purpose | Status | Verdict |")
    lines.append("| --- | --- | --- | --- |")
    for rel, purpose, status, verdict in rows:
        p = rel.replace("|", "\\|")
        pu = purpose.replace("|", "\\|")
        v = verdict.replace("|", "\\|")
        lines.append(f"| `{p}` | {pu} | {status} | {v} |")
    if external_rows:
        lines.append("")
        lines.append("## External files not in this repository")
        lines.append("")
        lines.append("| Path | Purpose | Status | Verdict |")
        lines.append("| --- | --- | --- | --- |")
        for p, purpose, status, verdict in external_rows:
            lines.append(f"| `{p.replace('|', '\\|')}` | {purpose.replace('|', '\\|')} | {status} | {verdict.replace('|', '\\|')} |")
    enforced = []
    ar_path = root / "docs" / "agents-rules.json"
    if ar_path.exists():
        try:
            ar = json.loads(ar_path.read_text(encoding="utf-8"))
            desc = ar.get("ruleDescriptions", {})
            for r in ar.get("rules", []):
                if r in desc:
                    enforced.append(f"- `{r}` — {desc[r]}")
            for r in ar.get("disabledRules", {}):
                if r in desc:
                    enforced.append(f"- `{r}` — NOT enforced here: {ar['disabledRules'][r]}")
        except Exception:
            pass  # strict: best-effort cleanup; failure is intentionally ignored (reviewed 2026-12-31)
    if enforced:
        lines.append("")
        lines.append("## AGENTS.md rules enforced by scripts/agents_rules.py")
        lines.append("")
        lines.extend(enforced)
    lines.append("")
    return "\n".join(lines), duplicates, orphaned


def run(root: Path, write: bool, report: bool) -> int:
    cfg = load_config(root)
    files, texts, dup_of, counts, own_tokens = prepare(root, cfg)
    purposes: dict[str, str] = {}
    # read existing headers first
    for rel, text in texts.items():
        if text is None:
            continue
        existing = find_purpose_header(text, 12)
        if existing:
            purposes[rel] = existing
    # apply overrides
    for rel, ov in cfg.get("overrides", {}).items():
        if isinstance(ov, dict) and ov.get("purpose"):
            p = clean_sentence(ov["purpose"])
            if p:
                purposes[rel] = p
    # derive purposes for files without headers
    for rel in files:
        if rel == INDEX_PATH:
            continue
        if rel not in purposes:
            override = cfg.get("overrides", {}).get(rel, {})
            if isinstance(override, dict) and override.get("purpose"):
                purposes[rel] = clean_sentence(override["purpose"])
            else:
                purposes[rel] = derive_purpose(rel, texts.get(rel) or "", cfg)
        purposes[rel] = clean_sentence(purposes[rel]) or derive_purpose(rel, texts.get(rel) or "", cfg)
    # apply headers
    missing_headers = []
    changed = []
    for rel in files:
        if rel == INDEX_PATH:
            continue
        text = texts.get(rel)
        if not is_header_required(rel, cfg, text):
            continue
        if find_purpose_header(text, 12):
            continue
        missing_headers.append(rel)
        if write:
            new_text = add_header(text, rel, purposes[rel])
            (root / rel).write_text(new_text, encoding="utf-8")
            texts[rel] = new_text
            changed.append(rel)
    index_text, duplicates, orphaned = render_index(root, cfg, files, texts, dup_of, counts, own_tokens, purposes)
    index_path = root / INDEX_PATH
    index_drift = (not index_path.exists()) or index_path.read_text(encoding="utf-8") != index_text
    if write and index_drift:
        index_path.parent.mkdir(parents=True, exist_ok=True)
        index_path.write_text(index_text, encoding="utf-8")
    # recompute active unreferenced after write
    active_bad = []
    for rel in files:
        if rel == INDEX_PATH:
            continue
        ov = cfg.get("overrides", {}).get(rel, {})
        if not isinstance(ov, dict):
            ov = {}
        status, _ = compute_status(rel, cfg, dup_of, counts, own_tokens)
        if ov.get("status") == "active" and status == "active":
            if not auto_referenced(rel, cfg) and not has_reference(rel, "", own_tokens.get(rel, set()), counts, cfg):
                active_bad.append(rel)
    stats = Counter()
    for rel in files:
        if rel == INDEX_PATH:
            stats["active"] += 1
            continue
        status, _ = compute_status(rel, cfg, dup_of, counts, own_tokens)
        stats[status] += 1
    if report:
        out = {
            "repo": cfg["repo"], "files": len(files), "stats": dict(stats),
            "missing_headers": missing_headers, "changed": changed, "index_drift": index_drift,
            "orphaned": [r[0] for r in orphaned if not r[0].startswith("archive/")],
            "archived": [r[0] for r in orphaned if r[0].startswith("archive/")],
            "duplicates": [r[0] for r in duplicates],
            "active_unreferenced": active_bad,
        }
        print(json.dumps(out, indent=1))
        return 0
    if write:
        print(f"file-purposes: wrote {len(changed)} headers and {INDEX_PATH} ({stats['active']} active, {stats['unused']} unused, {stats['orphaned']} orphaned, {stats['duplicate']} duplicate, {stats['missing']} missing)")
        return 0
    # check mode
    errors = []
    for rel in missing_headers:
        errors.append(f"NO_PURPOSE {rel}: add a PURPOSE line with `python3 scripts/file_purposes.py --write`")
    for rel in active_bad:
        errors.append(f"UNREFERENCED_ACTIVE {rel}: status active but no file references it")
    if index_drift:
        errors.append(f"INDEX_DRIFT {INDEX_PATH}: regenerate with `python3 scripts/file_purposes.py --write`")
    if errors:
        for e in errors:
            print(e)
        print(f"file-purposes: FAILED with {len(errors)} error(s)")
        return 1
    print(f"file-purposes: OK ({len(files)} files: {stats['active']} active, {stats['unused']} unused, {stats['orphaned']} orphaned, {stats['duplicate']} duplicate, {stats['missing']} missing)")
    return 0


def check_purpose_headers(root: Path) -> list[str]:
    cfg = load_config(root)
    files = git_files(root)
    errors = []
    for rel in files:
        if rel == INDEX_PATH:
            continue
        p = root / rel
        if not p.exists():
            continue
        text = read_text(p)
        if not is_header_required(rel, cfg, text):
            continue
        if not find_purpose_header(text, 12):
            errors.append(rel)
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Purpose index and purpose-header gate.")
    ap.add_argument("--write", action="store_true", help="add missing purpose headers and write the index")
    ap.add_argument("--check", action="store_true", help="fail when a source file has no purpose line or an active file is unreferenced")
    ap.add_argument("--report", action="store_true", help="print a JSON report without writing")
    ap.add_argument("--root", default="")
    args = ap.parse_args()
    root = Path(args.root).resolve() if args.root else repo_root()
    if args.report:
        return run(root, write=False, report=True)
    if args.check:
        return run(root, write=False, report=False)
    return run(root, write=True, report=False)


if __name__ == "__main__":
    sys.exit(main())
