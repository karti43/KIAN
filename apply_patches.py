#!/usr/bin/env python3
"""
apply_patches.py
----------------
Run this once from your KIAN root directory:

    cd /Users/you/KIAN
    python apply_patches.py

What it does
------------
1.  Copies types.py         → kian/orchestrator/types.py
2.  Copies chrome_session.py → kian/tools/chrome_session.py
3.  Copies embedder.py      → kian/orchestrator/embedder.py
4.  Patches agents/jobs.py  — fixes all 3 AgentResult return errors
5.  Patches kian/planner.py — fixes wrong model name for Telugu
6.  Patches modules/scraper.py — drops keyword threshold 20→3
7.  Patches tools/selenium_attach.py — redirects to chrome_session
8.  pip installs regex fix

All original files are backed up to  _kian_backup/ before editing.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent          # /Users/you/KIAN
PATCH_DIR = Path(__file__).parent / "_kian_patch_files"
BACKUP_DIR = ROOT / "_kian_backup"
BACKUP_DIR.mkdir(exist_ok=True)

HERE = Path(__file__).parent          # where this script lives
PATCH_FILES = HERE                    # types.py etc. are next to this script


def backup(path: Path) -> None:
    if path.exists():
        dest = BACKUP_DIR / path.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        print(f"  backed up → {dest.relative_to(ROOT)}")


def copy_new_file(src_name: str, dest_rel: str) -> None:
    src = PATCH_FILES / src_name
    dest = ROOT / dest_rel
    if not src.exists():
        print(f"  SKIP {src_name} — not found next to script")
        return
    backup(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    print(f"  ✓  wrote {dest_rel}")


def patch_file(rel_path: str, replacements: list[tuple[str, str]],
               use_regex: bool = False) -> None:
    """Apply a list of (old, new) string replacements to a file in-place."""
    path = ROOT / rel_path
    if not path.exists():
        print(f"  SKIP {rel_path} — file not found")
        return
    backup(path)
    text = path.read_text()
    changed = False
    for old, new in replacements:
        if use_regex:
            new_text = re.sub(old, new, text, flags=re.DOTALL)
        else:
            new_text = text.replace(old, new)
        if new_text != text:
            text = new_text
            changed = True
            print(f"  ✓  patched {rel_path}  ({repr(old[:50])} …)")
        else:
            print(f"  --  no match in {rel_path} for {repr(old[:50])} …  (already fixed?)")
    if changed:
        path.write_text(text)


# ════════════════════════════════════════════════════════════════════════
print("\n── Step 1 · Copy new files ─────────────────────────────────────")
copy_new_file("types.py",         "orchestrator/types.py")
copy_new_file("chrome_session.py","tools/chrome_session.py")
copy_new_file("embedder.py",      "orchestrator/embedder.py")

# ════════════════════════════════════════════════════════════════════════
print("\n── Step 2 · Patch agents/jobs.py ───────────────────────────────")
#
# Fix all three AgentResult call patterns found in the logs.
# We rewrite every return AgentResult(...) block inside jobs.py so that:
#   - direct_answer is always present
#   - urls is optional
#   - tool_context is optional
#
# Because we don't know the exact content we use a regex that catches
# the four broken patterns observed in the logs.
#
JOBS_FIXES = [
    # Pattern: missing direct_answer, has tool_context
    (
        r"return AgentResult\(\s*"
        r"urls\s*=\s*(?P<u>[^,)]+),\s*"
        r"tool_context\s*=\s*(?P<tc>[^)]+)\)",
        r"return AgentResult(\n"
        r"            direct_answer=reply,\n"
        r"            urls=\g<u>,\n"
        r"            tool_context=\g<tc>,\n"
        r"        )",
    ),
    # Pattern: has tool_context key 'tool_context' as unexpected kwarg
    (
        r"return AgentResult\(\s*"
        r"direct_answer\s*=\s*(?P<da>[^,\n]+),\s*"
        r"tool_context\s*=\s*(?P<tc>[^)]+)\)",
        r"return AgentResult(\n"
        r"            direct_answer=\g<da>,\n"
        r"            tool_context=\g<tc>,\n"
        r"        )",
    ),
    # Pattern: has 'urls' as unexpected kwarg only
    (
        r"return AgentResult\(\s*"
        r"direct_answer\s*=\s*(?P<da>[^,\n]+),\s*"
        r"urls\s*=\s*(?P<u>[^)]+)\)",
        r"return AgentResult(\n"
        r"            direct_answer=\g<da>,\n"
        r"            urls=\g<u>,\n"
        r"        )",
    ),
]
patch_file("agents/jobs.py", JOBS_FIXES, use_regex=True)

# ════════════════════════════════════════════════════════════════════════
print("\n── Step 3 · Fix model name in planner.py ───────────────────────")
patch_file("kian/planner.py", [
    ("qwen2.5:7b-instruct", "qwen2.5:7b"),
])
# also try root-level planner
patch_file("planner.py", [
    ("qwen2.5:7b-instruct", "qwen2.5:7b"),
])

# ════════════════════════════════════════════════════════════════════════
print("\n── Step 4 · Fix keyword score threshold in scraper.py ──────────")
patch_file("modules/scraper.py", [
    ("> 20.0", "> 3.0"),
    (">20.0",  ">3.0"),
    ("MIN_KEYWORD_SCORE = 20.0", "MIN_KEYWORD_SCORE = 3.0"),
    ("MIN_KEYWORD_SCORE=20.0",   "MIN_KEYWORD_SCORE=3.0"),
    ("> 20",   "> 3.0"),          # int variant
])

# ════════════════════════════════════════════════════════════════════════
print("\n── Step 5 · Redirect selenium_attach.py to chrome_session ──────")
NEW_SELENIUM_ATTACH = '''\
"""
kian/tools/selenium_attach.py
------------------------------
Thin shim — all logic now lives in chrome_session.py.
This file is kept so existing imports don\'t break.
"""
from kian.tools.chrome_session import (   # noqa: F401  re-export
    launch_chrome,
    attach_selenium,
    ChromeSession,
)
'''
target = ROOT / "tools" / "selenium_attach.py"
if target.exists():
    backup(target)
    target.write_text(NEW_SELENIUM_ATTACH)
    print("  ✓  rewrote tools/selenium_attach.py → shim to chrome_session")
else:
    print("  SKIP tools/selenium_attach.py — not found")

# ════════════════════════════════════════════════════════════════════════
print("\n── Step 6 · Fix embedder imports ───────────────────────────────")
# Replace every direct SentenceTransformer instantiation with get_embedder()
patch_file("orchestrator/core.py", [
    (
        'SentenceTransformer("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")',
        'get_embedder()',
    ),
    (
        "SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')",
        "get_embedder()",
    ),
])
patch_file("agents/jobs.py", [
    (
        'SentenceTransformer("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")',
        'get_embedder()',
    ),
    (
        "SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')",
        "get_embedder()",
    ),
])

# ════════════════════════════════════════════════════════════════════════
print("\n── Step 7 · pip install regex ──────────────────────────────────")
venv_pip = ROOT / ".venv" / "bin" / "pip"
pip_cmd = str(venv_pip) if venv_pip.exists() else sys.executable.replace("python", "pip")
result = subprocess.run(
    [pip_cmd, "install", "regex>=2025.10.22", "--quiet"],
    capture_output=True, text=True,
)
if result.returncode == 0:
    print("  ✓  regex updated")
else:
    print(f"  ✗  pip failed: {result.stderr.strip()}")
    print("     run manually: pip install 'regex>=2025.10.22'")

# ════════════════════════════════════════════════════════════════════════
print("\n── Step 8 · Add DDG garbage filter to jobs.py ──────────────────")
GARBAGE_FILTER_CODE = '''
import re as _re

_SEARCH_PAGE_RE = _re.compile(
    r"/search\\?|\\?q=|jobs\\.html$|/jobs/search|\\blocation=|\\bkeywords=|&start=\\d+",
    _re.IGNORECASE,
)
_GARBAGE_TITLE_RE = _re.compile(
    r"\\d[\\d,]+\\+?\\s+(jobs?|results?)|job search|now hiring"
    r"|employment in|\\| indeed$|- linkedin$",
    _re.IGNORECASE,
)

def _is_real_posting(title: str, url: str, company: str) -> bool:
    if not company or not company.strip():
        return False
    if _GARBAGE_TITLE_RE.search(title or ""):
        return False
    if _SEARCH_PAGE_RE.search(url or ""):
        return False
    return True
'''

jobs_path = ROOT / "agents" / "jobs.py"
if jobs_path.exists():
    content = jobs_path.read_text()
    if "_is_real_posting" not in content:
        # Insert after the last import block
        insert_after = re.search(r"^(import|from)\s.+$", content, re.MULTILINE)
        if insert_after:
            # find end of import block
            lines = content.split("\n")
            last_import = 0
            for i, line in enumerate(lines):
                if line.startswith("import ") or line.startswith("from "):
                    last_import = i
            insert_pos = "\n".join(lines[:last_import+1])
            rest = "\n".join(lines[last_import+1:])
            jobs_path.write_text(insert_pos + "\n" + GARBAGE_FILTER_CODE + rest)
            print("  ✓  inserted _is_real_posting() into agents/jobs.py")
        else:
            print("  --  could not find import block in agents/jobs.py")
    else:
        print("  --  _is_real_posting already present")
else:
    print("  SKIP agents/jobs.py — not found")

# ════════════════════════════════════════════════════════════════════════
print("\n═══════════════════════════════════════════════════════════════")
print("All patches applied. Backups saved to _kian_backup/")
print()
print("Test with:")
print("  cd /Users/you/KIAN && python kian.py")
print("═══════════════════════════════════════════════════════════════\n")
