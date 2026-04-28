#!/usr/bin/env python3
"""
Save a compact context snapshot from the current Claude Code session.

Reads the most-recent JSONL session file for a project directory (defaults to
cwd) and writes a `.context/session-summary.json` file the user can paste into
a new chat to resume without re-explaining the situation.

Usage:
    python3 save-context.py                        # snapshot current project
    python3 save-context.py --cwd /path/to/project
    python3 save-context.py --messages 30          # how many recent turns (default 20)
    python3 save-context.py --out summary.json     # custom output path
    python3 save-context.py --print                # print instead of write

Output format (JSON):
    {
      "saved_at": "2026-04-27T12:00:00Z",
      "project": "/path/to/project",
      "session_file": "~/.claude/projects/.../abc123.jsonl",
      "turns": 42,
      "window_turns": 20,
      "models_used": ["claude-sonnet-4-6"],
      "recent_messages": [
        {"role": "user",      "text": "..."},
        {"role": "assistant", "text": "..."}
      ],
      "resume_prompt": "..."   # one-paragraph summary to paste into a new chat
    }
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


def _jsonl_files(projects_dir: Path) -> list[Path]:
    return list(projects_dir.glob("*/*.jsonl"))


def _project_key(cwd: str) -> str:
    """Convert an absolute path to the hashed dir name Claude Code uses."""
    return cwd.replace("/", "-").lstrip("-")


def _find_session_file(projects_dir: Path, cwd: str) -> Path | None:
    """Return the most-recently-modified JSONL file whose records mention cwd."""
    candidates = []
    for p in _jsonl_files(projects_dir):
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if rec.get("cwd") == cwd:
                        candidates.append(p)
                        break
        except OSError:
            continue
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _extract_messages(session_file: Path, window: int) -> tuple[list[dict], int]:
    """Read all messages from the JSONL file; return (last `window` messages, total count)."""
    all_msgs: list[dict] = []
    try:
        with session_file.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                msg = rec.get("message") or {}
                role = msg.get("role") or rec.get("type") or ""
                if role not in ("user", "assistant"):
                    continue
                content = msg.get("content") or ""
                if isinstance(content, list):
                    # content blocks — extract text parts
                    parts = [
                        b.get("text", "") for b in content
                        if isinstance(b, dict) and b.get("type") == "text"
                    ]
                    content = " ".join(parts).strip()
                if not content:
                    continue
                all_msgs.append({"role": role, "text": str(content)[:2000]})
    except OSError:
        pass
    return all_msgs[-window:], len(all_msgs)


def _build_resume_prompt(project: str, total_turns: int, recent: list[dict]) -> str:
    lines = [
        f"Resuming work on project: {project}",
        f"Previous session had {total_turns} turns.",
        "",
        "Recent context:",
    ]
    for m in recent[-6:]:
        prefix = "User" if m["role"] == "user" else "Claude"
        snippet = m["text"][:400].replace("\n", " ")
        lines.append(f"  {prefix}: {snippet}")
    lines.append("")
    lines.append("Please continue from here without needing me to re-explain the background.")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cwd", default=os.getcwd(),
                    help="Project directory to snapshot (default: current dir)")
    ap.add_argument("--messages", type=int, default=20, metavar="N",
                    help="Number of recent messages to include (default: 20)")
    ap.add_argument("--out", default=None,
                    help="Output file path (default: <cwd>/.context/session-summary.json)")
    ap.add_argument("--print", dest="print_only", action="store_true",
                    help="Print JSON to stdout instead of writing to disk")
    ap.add_argument("--projects-dir", default=str(Path.home() / ".claude" / "projects"))
    args = ap.parse_args()

    projects_dir = Path(args.projects_dir)
    if not projects_dir.exists():
        print(f"No Claude Code logs at {projects_dir}", file=sys.stderr)
        return 1

    cwd = str(Path(args.cwd).resolve())
    session_file = _find_session_file(projects_dir, cwd)
    if session_file is None:
        print(f"No session found for {cwd!r} under {projects_dir}", file=sys.stderr)
        return 1

    recent, total_turns = _extract_messages(session_file, args.messages)
    models = []
    try:
        with session_file.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    m = (rec.get("message") or {}).get("model")
                    if m and m not in models:
                        models.append(m)
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass

    snapshot = {
        "saved_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "project": cwd,
        "session_file": str(session_file).replace(str(Path.home()), "~"),
        "turns": total_turns,
        "window_turns": len(recent),
        "models_used": models,
        "recent_messages": recent,
        "resume_prompt": _build_resume_prompt(cwd, total_turns, recent),
    }

    out_json = json.dumps(snapshot, indent=2, ensure_ascii=False)

    if args.print_only:
        print(out_json)
        return 0

    out_path = Path(args.out) if args.out else Path(cwd) / ".context" / "session-summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(out_json, encoding="utf-8")
    print(f"Context snapshot saved to {out_path}")
    print(f"  turns={total_turns}  recent={len(recent)}  models={models}")
    print()
    print("To resume in a new session, paste this into your first message:")
    print("-" * 60)
    print(snapshot["resume_prompt"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
