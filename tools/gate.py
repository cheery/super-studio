#!/usr/bin/env python3
"""Sub-second, stdlib-only Lean Level 2 structural & boundary gate for Super Studio.

Usage:
  python3 tools/gate.py              # Run all gates (< 150 ms)
  python3 tools/gate.py --explain    # Print declared blind spots for every gate
  python3 tools/gate.py --self-test  # Mutation test: prove every gate turns RED on injected violations
"""
from __future__ import annotations

import argparse
import ast
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

IGNORED_DIRS = {".git", ".venv", ".venvs", "__pycache__", "target", "node_modules", "outputs", "loras", "albums", "models", ".pytest_cache"}
LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
CARD_RE = re.compile(r"^###\s+(WRK-\d+(?:-[a-z0-9]+)?):")
BUG_RE = re.compile(r"^###\s+(BUG-\d+):")
BUG_STATUS_RE = re.compile(r"^(?:open|fixed(?:\s*\(\d{4}-\d{2}-\d{2}\))?)$")
SESSION_RE = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s+—\s+Session\s+\d+:")
DEC_RE = re.compile(r"^\s*-\s+\*\*(DEC-\d+)\*\*:")

FORBIDDEN_CORE_IMPORTS = {"ui", "torch", "torchaudio", "acestep", "peft", "daw_core", "daw_instrument"}
PLACEHOLDERS = {"", "tbd", "todo", "n/a", "none", "..."}
COLD_START_LEDGER_WARN_BYTES = 40 * 1024
VERTICAL_SOURCE_WARN_LINES = 2000
SOURCE_LAMP_ROOTS = ("core", "engine", "ui")
SOURCE_LAMP_EXTS = {".py", ".c", ".js", ".mjs"}


@dataclass(frozen=True)
class Gate:
    id: str
    does_not_see: str
    fn: Callable[[Path], list[str]]


def _slugify(heading: str) -> str:
    s = heading.strip().lower()
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"\s+", "-", s).strip("-")
    return s


def _anchors_in_md(path: Path) -> set[str]:
    anchors: set[str] = set()
    in_fence = False
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = HEADING_RE.match(ln)
        if m:
            anchors.add(_slugify(m.group(2)))
    return anchors


def check_agents_budget(root: Path) -> list[str]:
    p = root / "AGENTS.md"
    if not p.is_file():
        return ["AGENTS.md: missing"]
    txt = p.read_text(encoding="utf-8")
    lines = txt.splitlines()
    errs: list[str] = []
    if len(lines) > 75:
        errs.append(f"AGENTS.md: {len(lines)} lines exceeds budget of 75")
    for req in ("## Map", "## Commands", "## Traps"):
        if req not in txt:
            errs.append(f"AGENTS.md: missing required section `{req}`")
    return errs


def check_markdown_links(root: Path) -> list[str]:
    errs: list[str] = []
    anchor_cache: dict[Path, set[str]] = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in IGNORED_DIRS]
        for fn in fns:
            if not fn.endswith(".md"):
                continue
            src = Path(dp) / fn
            in_fence = False
            for lineno, ln in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
                if ln.lstrip().startswith(("```", "~~~")):
                    in_fence = not in_fence
                    continue
                if in_fence:
                    continue
                cleaned_ln = re.sub(r"`[^`]*`", "", ln)
                for m in LINK_RE.finditer(cleaned_ln):
                    raw = m.group(1).strip()
                    if not raw or raw.startswith(("http://", "https://", "mailto:", "file://")):
                        continue
                    rel_part, _, frag = raw.partition("#")
                    target = (src.parent / rel_part).resolve() if rel_part else src.resolve()
                    if not target.exists():
                        errs.append(f"{src.relative_to(root)}:{lineno}: missing link target `{raw}`")
                        continue
                    if frag and target.is_file() and target.suffix == ".md":
                        if target not in anchor_cache:
                            anchor_cache[target] = _anchors_in_md(target)
                        if frag.lower() not in anchor_cache[target]:
                            errs.append(f"{src.relative_to(root)}:{lineno}: missing anchor `#{frag}` in `{target.name}`")
    return errs


def check_work_wip_schema(root: Path) -> list[str]:
    p = root / "WORK.md"
    if not p.is_file():
        return ["WORK.md: missing"]
    lines = p.read_text(encoding="utf-8").splitlines()
    errs: list[str] = []
    section = ""
    now_cards: list[str] = []
    seen_ids: set[str] = set()
    cur_card: str | None = None
    cur_sec = ""
    cur_fields: dict[str, str] = {}

    def flush_card() -> None:
        if cur_card is None:
            return
        if cur_sec == "now":
            for req in ("Because", "Postcondition"):
                val = cur_fields.get(req, "").strip().lower()
                if val in PLACEHOLDERS:
                    errs.append(f"WORK.md: active card `{cur_card}` missing non-empty `{req}:`")

    for ln in lines:
        if ln.startswith("## Now"):
            flush_card()
            cur_card = None
            section = "now"
            continue
        if ln.startswith("## Next"):
            flush_card()
            cur_card = None
            section = "next"
            continue
        if ln.startswith("## Done"):
            flush_card()
            cur_card = None
            section = "done"
            continue
        m = CARD_RE.match(ln)
        if m:
            flush_card()
            cid = m.group(1)
            if cid in seen_ids:
                errs.append(f"WORK.md: duplicate card id `{cid}`")
            seen_ids.add(cid)
            cur_card = cid
            cur_sec = section
            cur_fields = {}
            if section == "now":
                now_cards.append(cid)
            continue
        if cur_card:
            fm = re.match(r"^\s*-\s+\*\*(Because|Postcondition|Spec):\*\*\s*(.*)$", ln)
            if fm:
                cur_fields[fm.group(1)] = fm.group(2).strip()
    flush_card()

    if len(now_cards) > 1:
        errs.append(f"WORK.md: `## Now` has {len(now_cards)} cards ({', '.join(now_cards)}) > WIP limit 1")
    return errs


def check_bugs_schema(root: Path) -> list[str]:
    p = root / "BUGS.md"
    if not p.is_file():
        return ["BUGS.md: missing"]
    lines = p.read_text(encoding="utf-8").splitlines()
    errs: list[str] = []
    seen: set[str] = set()
    cur_bug: str | None = None
    fields: dict[str, str] = {}

    def flush_bug() -> None:
        if cur_bug is None:
            return
        raw_status = fields.get("Status", "").strip()
        status = raw_status.lower()
        if not BUG_STATUS_RE.match(status):
            errs.append(
                f"BUGS.md: `{cur_bug}` has unrecognized or missing `Status:` `{raw_status or '<missing>'}` "
                "(expected `open`, `fixed`, or `fixed (YYYY-MM-DD)`)"
            )
            return
        if status.startswith("fixed"):
            for req in ("Root cause", "Verification"):
                val = fields.get(req, "").strip().lower()
                if val in PLACEHOLDERS or len(val) < 6:
                    errs.append(f"BUGS.md: fixed `{cur_bug}` missing substantive `{req}:`")

    for ln in lines:
        m = BUG_RE.match(ln)
        if m:
            flush_bug()
            bid = m.group(1)
            if bid in seen:
                errs.append(f"BUGS.md: duplicate bug id `{bid}`")
            seen.add(bid)
            cur_bug = bid
            fields = {}
            continue
        if cur_bug:
            fm = re.match(r"^\s*-\s+\*\*(Status|Root cause|Verification):\*\*\s*(.*)$", ln)
            if fm:
                fields[fm.group(1)] = fm.group(2).strip()
    flush_bug()
    return errs


def _validate_dec_blocks(lines: list[str], source_label: str, *, require_unique: bool = False) -> list[str]:
    errs: list[str] = []
    seen_decs: set[str] = set()
    dec_cur: str | None = None
    dec_buf: list[str] = []

    def flush_dec() -> None:
        if dec_cur is None:
            return
        joined = "\n".join(dec_buf)
        if "**Why:**" not in joined or "**Rejected:**" not in joined:
            errs.append(f"{source_label}: `{dec_cur}` must declare both `**Why:**` and `**Rejected:**`")

    for bln in lines:
        dm = DEC_RE.match(bln)
        if dm:
            flush_dec()
            did = dm.group(1)
            if require_unique and did in seen_decs:
                errs.append(f"{source_label}: duplicate decision id `{did}`")
            seen_decs.add(did)
            dec_cur = did
            dec_buf = [bln]
        elif dec_cur is not None:
            if bln.startswith("## ") or bln.startswith("### "):
                flush_dec()
                dec_cur = None
                dec_buf = []
            else:
                dec_buf.append(bln)
    flush_dec()
    return errs


def check_journal_kaizen(root: Path) -> list[str]:
    p = root / "JOURNAL.md"
    if not p.is_file():
        return ["JOURNAL.md: missing"]
    lines = p.read_text(encoding="utf-8").splitlines()
    errs: list[str] = []
    sessions: list[tuple[str, list[str]]] = []
    cur_date: str | None = None
    cur_body: list[str] = []

    for ln in lines:
        m = SESSION_RE.match(ln)
        if m:
            if cur_date is not None:
                sessions.append((cur_date, cur_body))
            cur_date = m.group(1)
            cur_body = []
        elif cur_date is not None:
            cur_body.append(ln)
    if cur_date is not None:
        sessions.append((cur_date, cur_body))

    if not sessions:
        return ["JOURNAL.md: no session entries found"]
    if len(sessions) > 10:
        errs.append(f"JOURNAL.md: {len(sessions)} entries exceeds rolling cap of 10")

    dates = [d for d, _ in sessions]
    if dates != sorted(dates, reverse=True):
        errs.append(f"JOURNAL.md: entries must be newest-first (got {dates})")

    for idx, (dt, body) in enumerate(sessions, 1):
        txt = "\n".join(body)
        for kfield in ("**Learned:**", "**Mistakes & mechanism:**", "**Next:**"):
            if kfield not in txt:
                errs.append(f"JOURNAL.md: session {dt} (#{idx}) missing Kaizen field `{kfield}`")
        errs.extend(_validate_dec_blocks(body, "JOURNAL.md"))

    decisions_file = root / "DECISIONS.md"
    if decisions_file.is_file():
        dlines = decisions_file.read_text(encoding="utf-8").splitlines()
        if not any(DEC_RE.match(ln) for ln in dlines):
            errs.append("DECISIONS.md: contains no `DEC-NNN` entries")
        errs.extend(_validate_dec_blocks(dlines, "DECISIONS.md", require_unique=True))
    return errs


def check_core_boundary(root: Path) -> list[str]:
    core_dir = root / "core"
    if not core_dir.is_dir():
        return ["core/: directory missing"]
    errs: list[str] = []
    for dp, dns, fns in os.walk(core_dir):
        dns[:] = [d for d in dns if d not in IGNORED_DIRS]
        for fn in fns:
            if not fn.endswith(".py"):
                continue
            p = Path(dp) / fn
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            except SyntaxError as exc:
                errs.append(f"{p.relative_to(root)}:{exc.lineno}: syntax error: {exc.msg}")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        if top in FORBIDDEN_CORE_IMPORTS:
                            errs.append(f"{p.relative_to(root)}:{node.lineno}: forbidden import `{alias.name}` inside `core/`")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".", 1)[0]
                    if top in FORBIDDEN_CORE_IMPORTS:
                        errs.append(f"{p.relative_to(root)}:{node.lineno}: forbidden import from `{node.module}` inside `core/`")
    return errs


def check_gate_honesty(root: Path) -> list[str]:
    errs: list[str] = []
    gates_doc = root / "docs" / "gates.md"
    doc_txt = gates_doc.read_text(encoding="utf-8") if gates_doc.is_file() else ""
    for g in GATES:
        if len(g.does_not_see.strip()) < 25:
            errs.append(f"tools/gate.py: gate `{g.id}` has too short `does_not_see` declaration")
        if doc_txt and g.id not in doc_txt:
            errs.append(f"docs/gates.md: missing blind-spot documentation for `{g.id}`")
    return errs


GATES: tuple[Gate, ...] = (
    Gate(
        "G01-agents-budget",
        "Cannot verify listed commands still pass, obsolete traps were retired, or new traps were recorded.",
        check_agents_budget,
    ),
    Gate(
        "G02-markdown-links",
        "Verifies file and heading anchor existence only, not semantic accuracy of surrounding prose.",
        check_markdown_links,
    ),
    Gate(
        "G03-work-wip-schema",
        "Cannot tell whether `Because:` states a real problem vs. a disguised fix, or if `Postcondition` was honestly verified.",
        check_work_wip_schema,
    ),
    Gate(
        "G04-bugs-schema",
        "Cannot catch defects patched silently without logging or prove a cited test fails when the fix is reverted.",
        check_bugs_schema,
    ),
    Gate(
        "G05-journal-kaizen",
        "Cannot detect empty `none` rationalizations hiding real mistakes or guarantee reflection changed behavior.",
        check_journal_kaizen,
    ),
    Gate(
        "G06-core-boundary",
        "Cannot detect dynamic importlib indirection or algorithmic performance regressions inside pure-Python `core/`.",
        check_core_boundary,
    ),
    Gate(
        "G07-gate-honesty",
        "Cannot guarantee declared blind-spot descriptions stay exhaustive as new subsystems appear.",
        check_gate_honesty,
    ),
)


def collect_advisory_lamps(root: Path) -> list[tuple[str, str]]:
    """Non-blocking advisory lamps for cold-start ledger size and vertical monolith growth."""
    lamps: list[tuple[str, str]] = []
    for name in ("WORK.md", "BUGS.md", "JOURNAL.md", "DECISIONS.md"):
        p = root / name
        if p.is_file():
            sz = p.stat().st_size
            if sz > COLD_START_LEDGER_WARN_BYTES:
                lamps.append(
                    (
                        "L01-cold-start-size",
                        f"{name} is {sz / 1024:.1f} KB (> {COLD_START_LEDGER_WARN_BYTES // 1024} KB; archive older history to keep cold starts fast)",
                    )
                )
    big_sources: list[tuple[int, str]] = []
    for sub in SOURCE_LAMP_ROOTS:
        base = root / sub
        if not base.is_dir():
            continue
        for dp, dns, fns in os.walk(base):
            dns[:] = [d for d in dns if d not in IGNORED_DIRS and not (sub == "ui" and d == "static")]
            for fn in fns:
                p = Path(dp) / fn
                if p.suffix not in SOURCE_LAMP_EXTS:
                    continue
                n_lines = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
                if n_lines > VERTICAL_SOURCE_WARN_LINES:
                    big_sources.append((n_lines, p.relative_to(root).as_posix()))
    for n_lines, rel in sorted(big_sources, reverse=True):
        lamps.append(
            (
                "L02-vertical-file-size",
                f"{rel} is {n_lines:,} lines (> {VERTICAL_SOURCE_WARN_LINES:,} L; candidate for modular extraction)",
            )
        )
    return lamps


def run_self_test(repo_root: Path) -> int:
    """Mutation-test every gate: inject each target violation into a temp copy and prove the gate turns RED."""
    tmp = Path(tempfile.mkdtemp(prefix="super-studio-gate-selftest-"))
    try:
        def make_copy(name: str) -> Path:
            dst = tmp / name
            shutil.copytree(
                repo_root,
                dst,
                ignore=shutil.ignore_patterns(*IGNORED_DIRS),
            )
            return dst

        mutations: list[tuple[str, str, Callable[[Path], None]]] = [
            ("G01-agents-budget", "G01-agents-budget", lambda r: (r / "AGENTS.md").write_text("\n".join(["line"] * 80), encoding="utf-8")),
            ("G02-markdown-links", "G02-markdown-links", lambda r: (r / "CHARTER.md").write_text("[broken](does/not/exist.md)\n", encoding="utf-8")),
            (
                "G03-work-wip-schema",
                "G03-work-wip-schema",
                lambda r: (r / "WORK.md").write_text(
                    "## Now\n### WRK-001: A\n- **Because:** x\n- **Postcondition:** y\n"
                    "### WRK-002: B\n- **Because:** x\n- **Postcondition:** y\n",
                    encoding="utf-8",
                ),
            ),
            (
                "G04-bugs-schema (bare fixed)",
                "G04-bugs-schema",
                lambda r: (r / "BUGS.md").write_text(
                    "### BUG-001: Bad fix\n- **Status:** fixed\n- **Root cause:** TBD\n- **Verification:** none\n",
                    encoding="utf-8",
                ),
            ),
            (
                "G04-bugs-schema (dated fixed BUG-056)",
                "G04-bugs-schema",
                lambda r: (r / "BUGS.md").write_text(
                    "### BUG-001: Dated bad fix\n- **Status:** fixed (2026-12-22)\n- **Root cause:** TBD\n- **Verification:** none\n",
                    encoding="utf-8",
                ),
            ),
            (
                "G04-bugs-schema (fail-closed unknown status)",
                "G04-bugs-schema",
                lambda r: (r / "BUGS.md").write_text(
                    "### BUG-001: Unknown status\n- **Status:** resolved\n- **Root cause:** real cause\n- **Verification:** pytest\n",
                    encoding="utf-8",
                ),
            ),
            (
                "G05-journal-kaizen (JOURNAL)",
                "G05-journal-kaizen",
                lambda r: (r / "JOURNAL.md").write_text(
                    "## 2026-12-19 — Session 001: Bad\n- **DEC-001**: X\n  - **Why:** good\n",
                    encoding="utf-8",
                ),
            ),
            (
                "G05-journal-kaizen (DECISIONS)",
                "G05-journal-kaizen",
                lambda r: (r / "DECISIONS.md").write_text(
                    "# Decisions\n- **DEC-001**: X\n  - **Why:** good\n",
                    encoding="utf-8",
                ),
            ),
            (
                "G06-core-boundary",
                "G06-core-boundary",
                lambda r: (r / "core" / "_bad_probe.py").write_text("import torch\n", encoding="utf-8"),
            ),
            (
                "G07-gate-honesty",
                "G07-gate-honesty",
                lambda r: (r / "docs" / "gates.md").write_text("# Empty\n", encoding="utf-8"),
            ),
        ]

        gate_map = {g.id: g for g in GATES}
        failures = 0
        for idx, (label, gid, mutate) in enumerate(mutations):
            sandbox = make_copy(f"{idx:02d}-{gid}")
            mutate(sandbox)
            errs = gate_map[gid].fn(sandbox)
            if errs:
                print(f"[SELF-TEST PASS] {label} caught injected violation ({errs[0]})")
            else:
                print(f"[SELF-TEST FAIL] {label} stayed GREEN despite injected violation!")
                failures += 1
        return 1 if failures else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Super Studio sub-second Lean Level 2 pre-commit gate")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--explain", action="store_true", help="Print declared blind spots for every gate")
    ap.add_argument("--self-test", action="store_true", help="Mutation-test every gate on temp fixtures")
    ap.add_argument("--no-lamps", action="store_true", help="Suppress non-blocking advisory lamps")
    args = ap.parse_args()

    if args.explain:
        for g in GATES:
            print(f"- {g.id}\n    does_not_see: {g.does_not_see}")
        print("- L01-cold-start-size (advisory lamp)\n    does_not_see: Flags file size (> 40 KB), not information density or relevance.")
        print("- L02-vertical-file-size (advisory lamp)\n    does_not_see: Flags line count (> 2,000 L), not cohesion or clean modular seams.")
        return 0
    if args.self_test:
        return run_self_test(args.root)

    t0 = time.perf_counter()
    bad = 0
    for g in GATES:
        errs = g.fn(args.root)
        status = "PASS" if not errs else "FAIL"
        print(f"[{status}] {g.id}")
        for e in errs:
            print(f"  violation:    {e}")
        if errs:
            print(f"  does_not_see: {g.does_not_see}")
            bad += 1
    ms = (time.perf_counter() - t0) * 1000.0
    if not args.no_lamps:
        lamps = collect_advisory_lamps(args.root)
        for lid, msg in lamps:
            print(f"[LAMP] {lid}: {msg}")
    print(f"Done in {ms:.1f} ms")
    if ms >= 1000.0:
        print("FAIL [G00-latency-budget]: gate suite exceeded 1000 ms budget")
        return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
