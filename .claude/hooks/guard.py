#!/usr/bin/env python3
"""PreToolUse guard: repo rules that must hold every time, so they live in code, not prose.

Exit 2 blocks the tool call and shows stderr to the agent. Add a rule here only after
a mistake happened (or would be costly); each message names the fix.
"""
import json
import re
import sys

ARCHIVE = "HANDOFF-DONE.md"
ARCHIVE_HINT = (
    f"{ARCHIVE} is an append-only archive; never read it whole. "
    f"Index it with: grep -n '^## ' {ARCHIVE}  then Read with offset/limit, "
    f"or grep -n -A20 '<keyword>' {ARCHIVE}."
)

BASH_RULES = [
    (re.compile(rf"\b(cat|less|more|bat|nl)\b[^|;&]*{re.escape(ARCHIVE)}"), ARCHIVE_HINT),
    (re.compile(r"\bgit\b[^;&|]*\b(commit|push|merge|rebase)\b[^;&|]*--no-verify"),
     "Hooks are the safety net (secrets scan, conventional commits). Fix what the hook reports instead of skipping it."),
    (re.compile(r"\b(curl|wget)\b[^;&]*\|\s*(sudo\s+)?(ba|z|da)?sh\b"),
     "Piping a download into a shell runs unreviewed code. Download to a new empty dir, read it, then ask the user."),
]


def block(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(2)


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    tool = event.get("tool_name", "")
    args = event.get("tool_input", {}) or {}

    if tool == "Read":
        path = str(args.get("file_path", ""))
        if path.endswith(ARCHIVE) and not args.get("limit"):
            block(ARCHIVE_HINT)
    elif tool == "Bash":
        cmd = str(args.get("command", ""))
        for pattern, msg in BASH_RULES:
            if pattern.search(cmd):
                block(msg)


if __name__ == "__main__":
    main()
