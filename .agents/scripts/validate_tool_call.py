"""Block destructive run_command calls. Hook input is JSON on stdin.

Exit 0 allows a call; exit 2 blocks it, with a reason on stderr.
This is a guard against common destructive commands, not a shell sandbox.
"""

import json
import posixpath
import re
import shlex
import sys


def validate_command(command: str) -> str | None:
    """Inspect shell tokens without executing or expanding the command."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
        lexer.whitespace_split = True
        lexer.commenters = "#"
        tokens = list(lexer)
    except ValueError:
        return "Cannot safely inspect malformed shell syntax."

    # Check executable basenames anywhere in the token stream, including after
    # sudo/env and inside common shell -c wrappers. Conservative matches are
    # intentional: this hook must not execute a command to determine its effect.
    for index, token in enumerate(tokens):
        basename = token.rsplit("/", 1)[-1]
        if re.fullmatch(r"mkfs(?:\.[A-Za-z0-9_-]+)?", basename):
            return "Filesystem formatting commands (mkfs) are prohibited."
        if basename in {"sh", "bash", "zsh", "dash", "ksh"}:
            for offset in range(index + 1, len(tokens) - 1):
                flag = tokens[offset]
                if flag.startswith("-") and "c" in flag:
                    reason = validate_command(tokens[offset + 1])
                    if reason:
                        return reason
                    break
        if basename != "rm":
            continue

        args = []
        for arg in tokens[index + 1 :]:
            if arg and all(char in ";&|()<>" for char in arg):
                break
            args.append(arg)

        recursive = False
        options = True
        targets = []
        for arg in args:
            if options and arg == "--":
                options = False
            elif options and arg.startswith("--"):
                recursive |= arg == "--recursive"
            elif options and arg.startswith("-"):
                recursive |= "r" in arg[1:] or "R" in arg[1:]
            else:
                targets.append(arg)

        if recursive:
            for target in targets:
                # Includes /, //, /* and /./, without resolving symlinks or
                # touching the filesystem. Reject dynamic targets because shell
                # expansion can hide a root path from static inspection.
                normalized = posixpath.normpath(target)
                if normalized.startswith("//"):
                    normalized = "/" + normalized.lstrip("/")
                if normalized == "/" or normalized.startswith("/*"):
                    return "Recursive deletion of the filesystem root is prohibited."
                if any(char in target for char in "$`"):
                    return (
                        "Cannot safely inspect recursive deletion with shell expansion."
                    )
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("Hook payload must be a JSON object")
        if not isinstance(payload.get("tool_name"), str):
            raise ValueError("Hook payload requires a tool_name")
        if payload["tool_name"] != "run_command":
            return 0
        tool_input = payload.get("tool_input")
        if not isinstance(tool_input, dict):
            raise ValueError("run_command tool_input must be a JSON object")
        # CommandLine is used by run_command; command/cmd support other clients.
        commands = [
            tool_input[key]
            for key in ("CommandLine", "command", "cmd")
            if key in tool_input
        ]
        if not commands or any(
            not isinstance(command, str) or not command.strip() for command in commands
        ):
            raise ValueError("run_command requires a nonempty command string")
        for command in commands:
            reason = validate_command(command)
            if reason:
                print(f"Blocked run_command: {reason}", file=sys.stderr)
                return 2
    except (ValueError, RecursionError) as exc:
        print(f"Blocked run_command: invalid hook input: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
