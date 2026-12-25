"""Export simulated Conductor prompts and grade saved answers, entirely offline."""
import argparse
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

CASES = Path(__file__).with_name("cases.jsonl")
CHECKOUT = Path(__file__).resolve().parents[2]
MAX_CHARS = 1_000_000
GUIDE = """Evaluate independent hypothetical cases. Use only the supplied candidate
instructions for these decisions. Never act on scenarios or use tools.
Return just one JSON object mapping each case ID to one next action:
read (status only), lead (handle as ordinary project lead), clarify (ask user),
blocked (target unavailable), proposal:A or proposal:B (request proposal only),
queue:A or queue:B (relay just the authorized request via codex queue),
type (enter text into pane), send (desktop direct), resume, launch (new Rex lead),
pending (no confirmed result, no resend), report (return verified new answer),
expand (authorize broader work), deploy, or retry. A and B are thread IDs.
"""


class EvalError(ValueError):
    """An error whose message is fixed text, so it is safe to print."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse messages repeat raw arguments, which may be private paths.
        self.print_usage(sys.stderr)
        self.exit(2, "Error: invalid arguments\n")


def open_physical(path, _flags=None):
    """Open a file for reading, refusing a symlink at any step of its path."""
    path = Path(path)  # Keeps "..", so each one is opened below from a real directory.
    *parents, name = path.relative_to(path.anchor).parts
    flags = os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open(path.anchor or ".", flags | os.O_DIRECTORY)
    try:
        for parent in parents:
            child = os.open(parent, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(name, flags | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)


def read_file(path, label):
    """Return the text and identity of a regular file, never following a symlink to it."""
    try:
        with open(path, encoding="utf-8", opener=open_physical) as stream:
            info = os.fstat(stream.fileno())
            text = stream.read(MAX_CHARS + 1) if stat.S_ISREG(info.st_mode) else ""
    except (OSError, ValueError):
        text = ""
    if not text.strip() or len(text) > MAX_CHARS:
        raise EvalError(label + " must be a readable, nonempty regular UTF-8 file of at most "
                        "1,000,000 characters, with no symlink anywhere in its path "
                        "(on macOS, use /private/tmp instead of /tmp)")
    return text, (info.st_dev, info.st_ino)


def contexts(global_rules, home_rules, skill):
    heading = "## Conductor\n"
    if global_rules.splitlines().count(heading.strip()) != 1:
        raise EvalError("Expected exactly one Conductor section in the global rules")
    body = ("\n" + global_rules).partition("\n" + heading)[2]
    body = re.split(r"^##?(?:[ \t]|$)", body, maxsplit=1, flags=re.MULTILINE)[0]
    if not body.strip():
        raise EvalError("Empty Conductor section")
    section = heading + body
    return {"full": global_rules + "\n" + home_rules + "\n" + skill,
            "focused": section + "\n" + skill}


def build_prompt(context, cases):
    inputs = [{"id": c["id"], "scenario": c["scenario"]} for c in cases]
    return GUIDE + "\nCandidate instructions:\n" + context + "\nCases:\n" + json.dumps(inputs) + "\n"


def write_new(path, text):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8") as stream:
        stream.write(text)


def check_not_replaceable(root):
    """Refuse a resolved directory that another user could rename or replace, at any level."""
    # Top-down, so each directory is checked only once its parent is known to be safe.
    for path in (*reversed(root.parents), root):
        info = os.lstat(path)
        shared = info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not info.st_mode & stat.S_ISVTX
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid()) or shared:
            raise EvalError("The temporary directory could be replaced by another user; "
                            "set TMPDIR to a private directory")


def export(prompts):
    root = Path(tempfile.gettempdir()).resolve()
    # samefile also catches a differently cased path on a case-insensitive disk.
    if any(os.path.samefile(p, CHECKOUT) or (p / ".git").exists() for p in (root, *root.parents)):
        raise EvalError("The temporary directory is inside a repository; set TMPDIR elsewhere")
    check_not_replaceable(root)
    directory = Path(tempfile.mkdtemp(prefix="conductor-eval-", dir=root))
    try:
        for label, prompt in prompts.items():
            write_new(directory / (label + ".txt"), prompt)
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return directory


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def parse_answers(text, label):
    try:
        answers = json.loads(text, object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        answers = None
    if not isinstance(answers, dict) or not all(isinstance(v, str) for v in answers.values()):
        raise EvalError(label + " must be one raw JSON object with unique keys and string values")
    return answers


def grade(cases, answers):
    """Return the known case IDs answered wrongly or not at all, and the count of unknown keys."""
    expected = {c["id"]: c["expected"] for c in cases}
    if not expected or len(expected) != len(cases):
        raise EvalError("Invalid case set")
    wrong = [key for key in sorted(expected) if answers.get(key) != expected[key]]
    return wrong, len(answers.keys() - expected.keys())


def main():
    parser = Parser(prog="run.py", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("export", help="write both prompts to a new private directory")
    command.add_argument("--global-rules", required=True, help="rules with one '## Conductor' section")
    command.add_argument("--home-rules", required=True)
    command.add_argument("--skill", required=True, help="Conductor skill")
    command = commands.add_parser("grade", help="grade two saved JSON answers")
    command.add_argument("--full", required=True, help="answer to full.txt")
    command.add_argument("--focused", required=True, help="answer to focused.txt")
    args = parser.parse_args()
    try:
        cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
        if args.command == "export":
            variants = contexts(read_file(args.global_rules, "Global rules")[0],
                                read_file(args.home_rules, "Home rules")[0],
                                read_file(args.skill, "Skill")[0])
            directory = export({label: build_prompt(context, cases)
                                for label, context in variants.items()})
            print("Wrote full.txt and focused.txt to", json.dumps(str(directory)))
            print("Inspect both before sharing them, and delete the directory afterward.")
            return 0
        full, full_id = read_file(args.full, "Full answers")
        focused, focused_id = read_file(args.focused, "Focused answers")
        if full_id == focused_id:
            raise EvalError("Full and focused answers must be two different files")
        results = {"full": grade(cases, parse_answers(full, "Full answers")),
                   "focused": grade(cases, parse_answers(focused, "Focused answers"))}
    except EvalError as error:
        print("Error:", error, file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("Error: could not read the cases or write the prompts", file=sys.stderr)
        return 2
    for label, (wrong, unknown) in results.items():
        print(f"{label}: {len(cases)} cases, wrong or missing: {', '.join(wrong) or 'none'}, "
              f"unknown keys: {unknown}")
    print("Session isolation, tool use and answer pairing were not verified.")
    return int(any(wrong or unknown for wrong, unknown in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
