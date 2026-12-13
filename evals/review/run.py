"""Run independent reviews of fixture diffs and prepare a manual scoring sheet."""

import argparse
from contextlib import contextmanager
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
PROMPT = (
    "Perform an adversarial review of the supplied diff, which is one commit "
    "applied to the repository you are in. You may read other files in the "
    "repository for context. Do not run commands and do not edit files. Return findings only, "
    "numbered and ordered from most severe to least severe. For each finding, "
    "give the file and line and a one-sentence claim. If there are no findings, "
    'say "No findings."'
)
SHEET_FIELDS = (
    "fixture", "reviewer", "clean", "defects_total", "exit", "timed_out", "seconds",
    "caught", "false_claims", "total_claims", "notes",
)
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.IGNORECASE)
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
SCP_REMOTE = re.compile(r"^[^/@:]+@(?:\[[^\]]+\]|[^/:]+):")


@dataclass(frozen=True)
class Fixture:
    id: str
    repo_url: str
    introducing_commit: str
    fixing_commit: str | None
    clean: bool
    defects_total: int
    patch: bytes


def read_metadata(directory):
    meta_path = directory / "meta.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{meta_path}: {exc}") from exc

    def require(valid, message):
        if not valid:
            raise ValueError(f"{meta_path}: {message}")

    require(isinstance(meta, dict), "expected a JSON object")
    for key in ("id", "repo_url", "repo_name", "introducing_commit", "chosen_because"):
        value = meta.get(key)
        require(isinstance(value, str) and bool(value.strip()), f"{key} must be a nonempty string")
    require(meta["id"] == directory.name and NAME.fullmatch(meta["id"]), "id must match the directory name and be a safe name")
    require(NAME.fullmatch(meta["repo_name"]), "repo_name must be a safe name")
    require(SHA.fullmatch(meta["introducing_commit"]), "introducing_commit must be a full Git commit hash")
    for key in ("clean", "security_sensitive"):
        require(type(meta.get(key)) is bool, f"{key} must be a boolean")
    defects = meta.get("defects")
    require(isinstance(defects, list) and all(isinstance(d, str) and d.strip() for d in defects),
            "defects must be a list of nonempty strings")
    require("fixing_commit" in meta, "fixing_commit is required")
    fixing = meta["fixing_commit"]
    if meta["clean"]:
        require(not defects and fixing is None, "clean fixtures require empty defects and a null fixing_commit")
    else:
        require(bool(defects), "buggy fixtures require at least one defect")
        require(isinstance(fixing, str) and SHA.fullmatch(fixing), "fixing_commit must be a full Git commit hash")
        require(fixing.lower() != meta["introducing_commit"].lower(), "fixing_commit must differ from introducing_commit")
    return meta


def read_fixture(directory):
    meta = read_metadata(directory)
    fixing, defects = meta["fixing_commit"], meta["defects"]
    patch = directory / "diff.patch"
    if patch.is_symlink() or not patch.is_file():
        raise ValueError(f"{patch}: expected a regular diff file")
    try:
        patch_bytes = patch.read_bytes()
        patch_text = patch_bytes.decode("utf-8", errors="surrogateescape").casefold()
    except OSError as exc:
        raise ValueError(f"{patch}: {exc}") from exc
    for label, values in (
        ("defects", defects),
        ("chosen_because", [meta["chosen_because"]]),
        ("fixing_commit", [fixing[:7]] if fixing else []),
    ):
        if any(value.strip().casefold() in patch_text for value in values):
            raise ValueError(f"{directory}/meta.json: diff.patch contains {label} answer text")
    return Fixture(meta["id"], meta["repo_url"],
                   meta["introducing_commit"].lower(), fixing.lower() if fixing else None,
                   meta["clean"], len(defects), patch_bytes)


def names(value):
    items = [item.strip() for item in value.split(",")]
    if not all(NAME.fullmatch(item) for item in items) or len(set(items)) != len(items):
        raise argparse.ArgumentTypeError("expected a comma-separated list of unique names")
    return items


def load_reviewers(path, selected, section="review", payload="diff"):
    config = json.loads(path.read_text(encoding="utf-8"))
    try:
        commands = config["commands"][section]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{path}: expected commands.{section}") from exc
    reviewers = {}
    for name in selected:
        spec = commands.get(name) if isinstance(commands, dict) else None
        if not isinstance(spec, dict):
            raise ValueError(f"{path}: no review command for {name!r}")
        argv = spec.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv) or not argv[0]:
            raise ValueError(f"{path}: {name}.argv must be a nonempty list of strings with an executable")
        stdin = spec.get("stdin")
        if stdin not in (None, payload):
            raise ValueError(f"{path}: {name}.stdin must be null or '{payload}'")
        placeholders = {key for arg in argv for key in PLACEHOLDER.findall(arg)}
        unknown = placeholders - {"prompt", "repo", payload, payload + "_dir"}
        if unknown:
            raise ValueError(f"{path}: {name}.argv has unknown placeholders: {', '.join(sorted(unknown))}")
        if stdin is None and payload not in placeholders:
            raise ValueError(f"{path}: {name}.argv must use {{{payload}}} when stdin is null")
        json_response = spec.get("json_response", False)
        if type(json_response) is not bool:
            raise ValueError(f"{path}: {name}.json_response must be a boolean")
        reviewers[name] = argv, stdin == payload, json_response
    return reviewers


def bare_path(root, fixture):
    key = hashlib.sha256(f"{fixture.repo_url}\0{fixture.introducing_commit}".encode()).hexdigest()
    return root / "cache" / f"{key}.git"


def git_environment():
    env = os.environ.copy()
    for name in (
        "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_QUARANTINE_PATH", "GIT_NAMESPACE",
        "GIT_SHALLOW_FILE", "GIT_REPLACE_REF_BASE", "GIT_PREFIX",
    ):
        env.pop(name, None)
    return env


def git(*args, env=None, check=True, operation=None):
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        env=env if env is not None else git_environment(), capture_output=True, text=True,
    )
    if check and result.returncode:
        raise ValueError(f"git {operation or args[0]} failed: {result.stderr.strip()}")
    return result


def checkout(fixture, bare, private_bare, worktree):
    source = fixture.repo_url
    scp_remote = SCP_REMOTE.match(source)
    scheme = "" if scp_remote else urlsplit(source).scheme
    env = git_environment()
    if not scp_remote and scheme in ("", "file"):
        if not scheme:
            source = str(Path(source).expanduser().resolve())
        env["GIT_ALLOW_PROTOCOL"] = "file"

    def contains(commit):
        return bare.exists() and git(
            "--git-dir", str(bare), "cat-file", "-e", commit, env=env, check=False,
        ).returncode == 0

    bare.parent.mkdir(parents=True, exist_ok=True)
    reject_symlinks(bare)
    lock = bare.with_suffix(".lock")
    reject_symlinks(lock)
    # Lock the cache through the copy. The reviewer only receives the private Git store.
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if fixture.fixing_commit and contains(fixture.fixing_commit):
            shutil.rmtree(bare)
        if not bare.exists():
            object_format = "sha256" if len(fixture.introducing_commit) == 64 else "sha1"
            git("init", "--bare", "--template=", f"--object-format={object_format}", str(bare), env=env)
        if not contains(fixture.introducing_commit):
            git("--git-dir", str(bare), "fetch", "--depth=1", "--no-tags",
                "--no-recurse-submodules", "--no-write-fetch-head", "--", source,
                fixture.introducing_commit, env=env, operation="fetch")
        if fixture.fixing_commit and contains(fixture.fixing_commit):
            raise ValueError("fixing commit is present after refetch")
        shutil.copytree(bare, private_bare)

    git("-c", "filter.lfs.process=", "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=false",
        "--git-dir", str(private_bare), "worktree", "add", "--detach",
        str(worktree), fixture.introducing_commit, env=env, operation="worktree add")
    history = git("-C", str(worktree), "rev-list", "--all", "--parents", env=env).stdout.split()
    if history != [fixture.introducing_commit]:
        raise ValueError("expected a detached, depth-one checkout at the introducing commit")


def reviewer_argv(template, worktree, patch, prompt=PROMPT, payload="diff"):
    paths = {"prompt": prompt, "repo": str(worktree), payload: str(patch), payload + "_dir": str(patch.parent)}
    return [PLACEHOLDER.sub(lambda match: paths[match[1]], arg) for arg in template]


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def collect_after_stop(process):
    kill_group(process)
    try:
        return process.communicate(timeout=1)
    except subprocess.TimeoutExpired as exc:
        return exc.output or b"", exc.stderr or b""


def checkout_snapshot(directory, prefix=""):
    # Plan inputs are untracked. Git status alone cannot detect edits to them.
    snapshot = {}
    for path in directory.iterdir():
        name = prefix + path.name
        mode = path.lstat().st_mode
        if path.is_symlink():
            value = os.readlink(path)
        elif path.is_dir():
            snapshot.update(checkout_snapshot(path, name + "/"))
            continue
        elif path.is_file():
            with path.open("rb") as handle:
                value = hashlib.file_digest(handle, "sha256").digest()
        else:
            value = None
        snapshot[name] = mode, value
    return snapshot


def git_snapshot(worktree, git_dir):
    # Linked worktrees store HEAD and the index outside the checkout.
    head = git("-C", str(worktree), "rev-parse", "--verify", "HEAD", check=False)
    index = git("-C", str(worktree), "ls-files", "-s")
    return (git_dir / "HEAD").read_bytes(), head.stdout, index.stdout


def run_reviewer(argv, send_diff, json_response, patch, worktree, timeout, private_paths):
    def leaks(value):
        return any(re.search(re.escape(path) + r"(?![\w-]|\.[\w-])", value) for path in private_paths)

    def safe_entry(entry):
        if leaks(entry):
            return False
        if not os.path.isabs(entry):
            return True
        normalized = Path(os.path.normpath(entry))
        return not any(normalized.is_relative_to(path) for path in private_paths)

    env = git_environment()
    env.pop("OLDPWD", None)
    for key, value in list(env.items()):
        parts = value.split(os.pathsep)
        if (key.endswith(("PATH", "PATHS")) or key in ("XDG_DATA_DIRS", "XDG_CONFIG_DIRS")
                or (len(parts) > 1 and all(os.path.isabs(part) for part in parts))):
            entries = [entry for entry in parts if safe_entry(entry)]
            if entries:
                env[key] = os.pathsep.join(entries)
                continue
        elif not leaks(value):
            continue
        del env[key]
    env["PWD"] = str(worktree)
    if leaks(env["PWD"]) or any(map(leaks, argv)):
        raise ValueError("reviewer command exposes a private path")
    before = checkout_snapshot(worktree)
    git_dir = Path(git("-C", str(worktree), "rev-parse", "--absolute-git-dir").stdout.strip())
    git_before = git_snapshot(worktree, git_dir)
    start = time.monotonic()
    reason = ""
    timed_out = False
    stdout = stderr = b""
    with patch.open("rb") as diff:
        try:
            process = subprocess.Popen(
                argv, cwd=worktree, env=env, start_new_session=True,
                stdin=diff if send_diff else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        except OSError as exc:
            exit_code, reason = 127, f"Could not start reviewer: {exc}"
        else:
            with process.stdout, process.stderr:
                try:
                    stdout, stderr = process.communicate(timeout=timeout)
                    exit_code = process.returncode
                except subprocess.TimeoutExpired:
                    timed_out = True
                    exit_code, reason = 124, f"Reviewer timed out after {timeout:g} seconds."
                    stdout, stderr = collect_after_stop(process)
                except KeyboardInterrupt:
                    exit_code, reason = 130, "Reviewer interrupted."
                    stdout, stderr = collect_after_stop(process)
                finally:
                    kill_group(process)
                    try:
                        process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        pass

    created_files = []
    try:
        if worktree.is_symlink():
            modified = True
        else:
            after = checkout_snapshot(worktree)
            created_files = sorted(after.keys() - before.keys())
            modified = (any(after.get(name) != value for name, value in before.items())
                        or git_snapshot(worktree, git_dir) != git_before)
    except OSError:
        modified = True
    if modified and not timed_out and exit_code != 130:
        exit_code, reason = 1, "modified checkout"
    if exit_code == 0:
        if not stdout.strip():
            exit_code, reason = 1, "empty output"
        elif json_response:
            try:
                payload = json.loads(stdout)
                if not isinstance(payload, dict):
                    raise ValueError("expected a JSON object")
                if payload.get("denied_actions"):
                    raise ValueError("reviewer reported denied actions")
                if payload.get("status") != "SUCCESS":
                    raise ValueError("reviewer JSON status is not SUCCESS")
                response = payload.get("response")
                if not isinstance(response, str) or not response.strip():
                    raise ValueError("empty response")
                stdout = response.encode("utf-8")
            except ValueError as exc:
                exit_code, reason = 1, f"Invalid reviewer JSON response: {exc}"
    return stdout, stderr, {
        "exit": exit_code, "seconds": round(time.monotonic() - start, 3),
        "timed_out": timed_out, "reason": reason, "created_files": created_files,
    }


def reject_symlinks(path):
    for component in (*reversed(path.parents), path):
        if component.is_symlink():
            raise ValueError(f"symlink is not allowed: {component}")


def open_output(out, path, mode, **kwargs):
    reject_symlinks(path)
    if not path.resolve().is_relative_to(out):
        raise ValueError(f"output path must stay inside --out: {path}")

    def open_exclusive(_, flags):
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            return os.open(path.name, flags | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        finally:
            os.close(directory)

    return open(path, mode, opener=open_exclusive, **kwargs)


def save_result(out, destination, stdout, stderr, result):
    if result["reason"]:
        stderr += f"\n{result['reason']}\n".encode()
    for extension, contents in (
        ("out", stdout), ("err", stderr), ("json", (json.dumps(result) + "\n").encode()),
    ):
        with open_output(out, destination.parent / f"{destination.name}.{extension}", "xb") as handle:
            handle.write(contents)


def prepare_diff(fixture, directory, cache_root):
    worktree = directory / "worktree"
    patch = directory / "diff" / "diff.patch"
    checkout(fixture, bare_path(cache_root, fixture), directory / "repo.git", worktree)
    patch.parent.mkdir()
    patch.write_bytes(fixture.patch)
    return worktree, patch


def print_command(fixture, name, argv, worktree, patch, send_diff):
    stdin = f" < {shlex.quote(str(patch))}" if send_diff else ""
    print(f"{fixture.id}/{name}: (cd {shlex.quote(str(worktree))} && {shlex.join(argv)}{stdin})")


def run(args, *, section="review", payload="diff", prompt=PROMPT,
        read=read_fixture, prepare=prepare_diff):
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("--timeout must be a positive, finite number of seconds")
    fixtures_root = args.fixtures.resolve()
    fixture_dirs = {fixtures_root}
    fixture_dirs.update(path.resolve() for path in fixtures_root.iterdir() if path.is_dir())
    selected = args.only if args.only is not None else [
        path.name for path in sorted(fixtures_root.iterdir()) if path.is_dir()
    ]
    fixtures = [read(fixtures_root / name) for name in selected]
    reviewers = load_reviewers(args.config, args.reviewers, section, payload)

    state = Path(os.getenv("XDG_STATE_HOME") or "~/.local/state").expanduser() / "agent-workflow-evals" / section
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    out_path = (args.out or state / "runs" / f"{timestamp}-{secrets.token_hex(8)}").expanduser().absolute()
    reject_symlinks(out_path)
    out = out_path.resolve()
    checkout_root = (args.checkout_root or state / "checkouts").expanduser().resolve()

    repo_dirs = {REPO}
    common_dir = git("-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if common_dir.returncode == 0:
        common = Path(common_dir.stdout.strip()).resolve()
        if common.name == ".git":
            repo_dirs.add(common.parent)
    for path in (out, checkout_root):
        if any(path.is_relative_to(directory) for directory in fixture_dirs):
            raise ValueError(f"output and checkout paths must be outside the fixture tree: {path}")
        if any(path.is_relative_to(directory) for directory in repo_dirs):
            raise ValueError(f"output and checkout paths must be outside the evals repository: {path}")
    if out.is_relative_to(checkout_root) or checkout_root.is_relative_to(out):
        raise ValueError("--out and --checkout-root must not overlap")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError(f"--out must be a new or empty directory: {out}")

    private_dirs = repo_dirs | fixture_dirs | {out, args.fixtures.absolute()}
    private_paths = {str(path) for path in private_dirs}
    # macOS also exposes /private/tmp and /private/var via shorter paths.
    private_paths.update(str(path).removeprefix("/private") for path in private_dirs
                         if str(path).startswith(("/private/tmp/", "/private/var/")))

    @contextmanager
    def private_call():
        root = checkout_root if args.checkout_root else None
        created = []
        try:
            if root and args.dry_run:
                for path in (*reversed(root.parents), root):
                    if not path.exists():
                        path.mkdir()
                        created.append(path)
            elif root:
                root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="call-", dir=root) as private:
                directory = Path(private).resolve()
                if any(directory.is_relative_to(path) for path in private_dirs):
                    raise ValueError("temporary checkout overlaps private inputs or output")
                yield directory
        finally:
            for path in reversed(created):
                path.rmdir()

    print(f"Model calls: {len(fixtures) * len(reviewers)}", flush=True)
    if args.dry_run:
        for fixture in fixtures:
            for name, (template, send_diff, _) in reviewers.items():
                if prepare is prepare_diff:
                    # Diff previews must never fetch a repository.
                    worktree = checkout_root / "<private-call>" / "worktree"
                    patch = worktree.parent / "diff" / "diff.patch"
                    print_command(fixture, name, reviewer_argv(template, worktree, patch), worktree, patch, send_diff)
                else:
                    with private_call() as private:
                        worktree, patch = prepare(fixture, private)
                        argv = reviewer_argv(template, worktree, patch, prompt, payload)
                        print_command(fixture, name, argv, worktree, patch, send_diff)
        return

    out.mkdir(parents=True, exist_ok=True)
    with open_output(out, out / "sheet.csv", "x", encoding="utf-8", newline="") as sheet:
        writer = csv.DictWriter(sheet, fieldnames=SHEET_FIELDS)
        writer.writeheader()
        sheet.flush()
        for fixture in fixtures:
            destination = out / fixture.id
            reject_symlinks(destination)
            destination.mkdir()
            setup_failure = ""
            for name, (template, send_diff, json_response) in reviewers.items():
                failure = setup_failure
                if not failure:
                    prepared = False
                    try:
                        with private_call() as private:
                            worktree, patch = prepare(fixture, private, checkout_root)
                            prepared = True
                            argv = reviewer_argv(template, worktree, patch, prompt, payload)
                            stdout, stderr, result = run_reviewer(
                                argv, send_diff, json_response, patch, worktree, args.timeout, private_paths,
                            )
                    except (OSError, ValueError) as exc:
                        if prepared:
                            failure = f"{name}: reviewer failed: {exc}"
                        else:
                            setup_failure = f"{fixture.id}: checkout or input preparation failed: {exc}"
                            failure = setup_failure
                if failure:
                    stdout = stderr = b""
                    result = {"exit": 1, "timed_out": False, "seconds": 0, "reason": failure}
                save_result(out, destination / name, stdout, stderr, result)
                writer.writerow({
                    "fixture": fixture.id, "reviewer": name, "clean": str(fixture.clean).lower(),
                    "defects_total": fixture.defects_total, "exit": result["exit"],
                    "timed_out": str(result["timed_out"]).lower(), "seconds": result["seconds"],
                    "notes": result["reason"],
                })
                sheet.flush()
                if result["exit"] == 130 and result["reason"] == "Reviewer interrupted.":
                    raise KeyboardInterrupt
    return out


def main(runner=run, here=HERE, description=__doc__):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--reviewers", required=True, type=names)
    parser.add_argument("--fixtures", type=Path, default=here / "fixtures")
    parser.add_argument("--only", type=names)
    parser.add_argument("--checkout-root", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--config", type=Path, default=HERE.parent.parent / "config.json")
    parser.add_argument("--timeout", type=float, default=900, help="seconds per reviewer (default: 900)")
    parser.add_argument("--dry-run", action="store_true")
    try:
        runner(parser.parse_args())
    except KeyboardInterrupt:
        parser.exit(130, "Interrupted.\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
