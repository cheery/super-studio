"""Headless CommandBus `.ss` Batch Script CLI Runner (`ui/cli.py`, `WRK-075` / `SPEC-065`).

Executes Super Studio `.ss` command scripts or one-shot commands directly through the exact same
`StudioApp` + `CommandBus` validation, canonical transcripts, and atomic Undo/Redo stack as Gesso UI.

Examples:
  # Run a multi-command `.ss` song script atomically against a project
  python3 -m ui.cli run song.ss --project ~/super-studio-projects/my_song --atomic

  # Validate a script without modifying studio.json on disk
  python3 -m ui.cli check song.ss --project ~/super-studio-projects/my_song

  # Execute a single CommandBus verb headless and emit JSON
  python3 -m ui.cli exec 'phrase.set_notes phrase_piano notes="[{\"b\":0,\"d\":1,\"p\":60}]"' --project ./proj --json

  # Pipe commands via stdin and write canonical replayable transcript
  cat edits.ss | python3 -m ui.cli run - --project ./proj --atomic --emit-transcript replay.ss
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from ui.commands import CommandBus
from ui.server import StudioApp


def _read_script_source(script_arg: str) -> tuple[str, str]:
    if script_arg == "-":
        return sys.stdin.read(), "<stdin>"
    p = Path(script_arg).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"Script file not found: {p}")
    return p.read_text(encoding="utf-8"), str(p)


def _cmd_run(args: argparse.Namespace, *, force_dry_run: bool = False) -> int:
    try:
        script_text, src_label = _read_script_source(str(args.script))
    except FileNotFoundError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2

    proj_dir = Path(args.project).expanduser().resolve()
    app = StudioApp(proj_dir)
    bus = CommandBus(app)

    dry_run = bool(force_dry_run or getattr(args, "dry_run", False))
    atomic = bool(force_dry_run or getattr(args, "atomic", False))
    stop_on_error = not bool(getattr(args, "continue_on_error", False))
    label = str(getattr(args, "label", "") or f"CLI {Path(src_label).name if src_label != '<stdin>' else 'stdin'}")

    res = bus.execute_script(
        script_text,
        atomic=atomic,
        stop_on_error=stop_on_error,
        dry_run=dry_run,
        label=label,
    )

    emit_path = getattr(args, "emit_transcript", None)
    if emit_path and res.ok:
        out_p = Path(emit_path).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(bus.export_transcript(include_view=False), encoding="utf-8")

    if args.json:
        payload = res.to_dict()
        payload["project"] = str(proj_dir)
        payload["source"] = src_label
        if emit_path and res.ok:
            payload["transcript_path"] = str(Path(emit_path).expanduser().resolve())
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for ln, cr in zip(res.line_numbers, res.results):
            tag = "OK " if cr.ok else "ERR"
            print(f"[{tag}] L{ln:03d}: {cr.summary}")
        mode_tag = "DRY-RUN " if dry_run else ("ATOMIC " if atomic else "")
        if res.ok:
            print(f"{mode_tag}PASS: {len(res.results)} command(s) executed on {proj_dir.name}")
        else:
            rb_note = " (rolled back; studio.json untouched)" if res.rolled_back else ""
            print(
                f"{mode_tag}FAIL at line {res.failed_line}: {res.error}{rb_note}",
                file=sys.stderr,
            )
    return 0 if res.ok else 1


def _cmd_exec(args: argparse.Namespace) -> int:
    proj_dir = Path(args.project).expanduser().resolve()
    app = StudioApp(proj_dir)
    bus = CommandBus(app)
    cr = bus.execute(str(args.command))
    if args.json:
        print(
            json.dumps(
                {
                    "ok": cr.ok,
                    "verb": cr.verb,
                    "line": cr.line,
                    "summary": cr.summary,
                    "error": cr.error,
                    "project": str(proj_dir),
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        if cr.ok:
            print(f"[OK] {cr.summary}")
        else:
            print(f"[ERR] {cr.error or cr.summary}", file=sys.stderr)
    return 0 if cr.ok else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python3 -m ui.cli",
        description="Super Studio Headless CommandBus `.ss` Batch Runner (SPEC-065)",
    )
    sub = ap.add_subparsers(dest="subcmd", required=True)

    p_run = sub.add_parser("run", help="Execute a `.ss` script file (or `-` for stdin) against a project")
    p_run.add_argument("script", help="Path to `.ss` script file, or `-` to read from stdin")
    p_run.add_argument("--project", "-p", required=True, help="Target Super Studio project directory")
    p_run.add_argument("--atomic", action="store_true", help="Wrap entire script in an atomic rollback transaction")
    p_run.add_argument("--dry-run", action="store_true", help="Validate & execute in memory without modifying studio.json")
    p_run.add_argument("--continue-on-error", action="store_true", help="Continue non-atomic run after an error")
    p_run.add_argument("--emit-transcript", metavar="FILE", help="Write canonical replayable `.ss` transcript on success")
    p_run.add_argument("--label", default="", help="Optional Undo transaction label")
    p_run.add_argument("--json", action="store_true", help="Output structured JSON report")

    p_chk = sub.add_parser("check", help="Dry-run & validate a `.ss` script without modifying disk")
    p_chk.add_argument("script", help="Path to `.ss` script file, or `-` to read from stdin")
    p_chk.add_argument("--project", "-p", required=True, help="Target Super Studio project directory")
    p_chk.add_argument("--json", action="store_true", help="Output structured JSON report")

    p_exec = sub.add_parser("exec", help="Execute a single 1-line CommandBus command headless")
    p_exec.add_argument("command", help="Single CommandBus command string")
    p_exec.add_argument("--project", "-p", required=True, help="Target Super Studio project directory")
    p_exec.add_argument("--json", action="store_true", help="Output structured JSON report")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.subcmd == "run":
        return _cmd_run(args, force_dry_run=False)
    if args.subcmd == "check":
        return _cmd_run(args, force_dry_run=True)
    if args.subcmd == "exec":
        return _cmd_exec(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
