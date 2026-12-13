import csv
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


REVIEW = Path(__file__).resolve().parents[1] / "evals" / "review"
FIELDS = (
    "fixture", "reviewer", "clean", "defects_total", "exit", "timed_out", "seconds",
    "caught", "false_claims", "total_claims", "notes",
)
FAKE_REVIEWER = """
import json
from pathlib import Path
import subprocess
import sys
import time

mode, repo, prompt, patch, diff_dir = sys.argv[1:]
if mode == "timeout":
    print("started", flush=True)
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    sys.exit()
if mode == "interrupt":
    Path(__file__).with_name("ready").touch()
    time.sleep(30)
if mode == "failed":
    print("fake reviewer failed", file=sys.stderr)
    sys.exit(9)
if mode == "empty":
    print("  ")
    sys.exit()
if mode.startswith("json."):
    print(json.dumps({
        "status": "ERROR" if mode == "json.status" else "SUCCESS",
        "response": "" if mode == "json.empty" else "No findings.",
        "denied_actions": ["read"] if mode == "json.denied" else [],
    }))
    sys.exit()
cwd = Path.cwd()
nearby = [cwd, cwd.parent]
answer_reachable = (
    any((parent / "meta.json").exists() for parent in (cwd, *cwd.parents))
    or any(parent.joinpath("evals", "review", "fixtures").exists() for parent in (cwd, *cwd.parents))
    or any(path.name == "meta.json" for parent in nearby for path in parent.rglob("meta.json"))
)
prior_files = [
    path.name for parent in nearby for path in parent.rglob("*")
    if path.name in {"first-review-marker", "fake.stdin.out", "sheet.csv"}
]
if mode == "fake.stdin":
    (cwd / "first-review-marker").touch()
    # Also mutate the Git store reached from this worktree.
    subprocess.run(["git", "branch", "first-review-marker"], check=True)
print(json.dumps({
    "argv": sys.argv[1:],
    "answer_reachable": answer_reachable,
    "prior_files": prior_files,
    "patch_dir_files": sorted(path.name for path in Path(diff_dir).iterdir()),
    "stdin": sys.stdin.read(),
    "patch": Path(patch).read_text() if patch else "",
    "cwd": str(Path.cwd()),
    "commits": subprocess.check_output([
        "git", "-C", repo, "cat-file", "--batch-all-objects",
        "--batch-check=%(objecttype) %(objectname)",
    ], text=True).splitlines(),
    "head": subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip(),
    "branch": subprocess.check_output(["git", "-C", repo, "branch", "--show-current"], text=True).strip(),
    "log": subprocess.check_output(["git", "-C", repo, "log", "--all", "--format=%H"], text=True).splitlines(),
    "branches": subprocess.check_output([
        "git", "-C", repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/",
    ], text=True).splitlines(),
    "source": (Path(repo) / "arithmetic.py").read_text(),
}))
"""


class ReviewEvalTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.fixtures = self.root / "fixtures"
        self.out = self.root / "out"
        self.checkouts = self.root / "checkouts"
        self.config = self.root / "config.json"
        self.repo = self.root / "local repo"
        shutil.copytree(REVIEW / "examples", self.fixtures)
        self.fake = self.root / "fake.py"
        self.fake.write_text(FAKE_REVIEWER, encoding="utf-8")
        self.config.write_text(json.dumps({"commands": {"review": {
            name: {
                "argv": [sys.executable, str(self.fake), name, "{repo}", "{prompt}", patch, "{diff_dir}"],
                "stdin": stdin,
                "json_response": name.startswith("json."),
            }
            for name, patch, stdin in (
                ("fake.stdin", "", "diff"), ("file", "{diff}", None),
                ("failed", "", "diff"), ("timeout", "", "diff"), ("interrupt", "", "diff"),
                ("empty", "", "diff"), ("json.denied", "", "diff"), ("json.good", "", "diff"),
                ("json.status", "", "diff"), ("json.empty", "", "diff"),
            )
        }}}), encoding="utf-8")

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                                text=True, capture_output=True)
        return result.stdout.strip()

    def commit(self, message):
        self.git("add", "arithmetic.py")
        self.git("-c", "user.name=Review Eval", "-c", "user.email=review@example.invalid",
                 "-c", "commit.gpgSign=false", "commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def make_repository(self):
        self.repo.mkdir()
        self.git("init", "-q")
        source = self.repo / "arithmetic.py"
        source.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.commit("Base")
        buggy_patch = self.fixtures / "buggy" / "diff.patch"
        self.git("apply", str(buggy_patch))
        introducing = self.commit("Change arithmetic")
        self.git("apply", "-R", str(buggy_patch))
        fixing = self.commit("Restore arithmetic")
        self.git("apply", str(self.fixtures / "clean" / "diff.patch"))
        clean_commit = self.commit("Document addition")
        for name, commit, fix, source_url in (
            ("buggy", introducing, fixing, str(self.repo)),
            ("clean", clean_commit, None, self.repo.as_uri()),
        ):
            meta = self.meta(name)
            meta.update(repo_url=source_url, introducing_commit=commit, fixing_commit=fix)
            self.write_meta(name, meta)

    def meta(self, name):
        return json.loads((self.fixtures / name / "meta.json").read_text(encoding="utf-8"))

    def write_meta(self, name, meta):
        (self.fixtures / name / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def eval_command(self, reviewers, *args):
        return [
            sys.executable, str(REVIEW / "run.py"), "--config", str(self.config),
            "--fixtures", str(self.fixtures), "--checkout-root", str(self.checkouts),
            "--out", str(self.out), "--reviewers", reviewers, *args,
        ]

    def run_eval(self, reviewers="fake.stdin", *args):
        return subprocess.run(self.eval_command(reviewers, *args), cwd=self.root,
                              text=True, capture_output=True, timeout=15)

    def rows(self):
        return self.read_rows(self.out)

    def read_rows(self, out):
        with (out / "sheet.csv").open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def score(self, *args):
        return subprocess.run([
            sys.executable, str(REVIEW / "score.py"), str(self.out / "sheet.csv"), *args,
        ], cwd=self.root, text=True, capture_output=True, timeout=5)

    def test_validation_errors(self):
        original = self.meta("buggy")
        for change, expected in (
            ({"id": "other"}, "id must match"),
            ({"introducing_commit": "HEAD"}, "introducing_commit must be a full Git commit hash"),
            ({"security_sensitive": 0}, "security_sensitive must be a boolean"),
            ({"defects": [""]}, "defects must be a list of nonempty strings"),
            ({"defects": []}, "buggy fixtures require at least one defect"),
            ({"fixing_commit": None}, "fixing_commit must be a full Git commit hash"),
            ({"clean": True}, "clean fixtures require empty defects"),
        ):
            with self.subTest(change=change):
                self.write_meta("buggy", {**original, **change})
                result = self.run_eval("fake.stdin", "--dry-run")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)

    def test_reviewers_receive_only_diff_and_introducing_checkout(self):
        self.make_repository()
        self.install_fixing_commit_probe()
        result = self.run_eval("fake.stdin,file")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Model calls: 4", result.stdout)
        prompts = set()
        inputs = set()
        for name in ("buggy", "clean"):
            meta = self.meta(name)
            patch = (self.fixtures / name / "diff.patch").read_text(encoding="utf-8")
            for reviewer in ("fake.stdin", "file"):
                captured = (self.out / name / f"{reviewer}.out").read_text(encoding="utf-8")
                self.assertTrue(captured, (self.out / name / f"{reviewer}.err").read_text())
                data = json.loads(captured)
                for private in (*meta["defects"], meta["chosen_because"], meta["fixing_commit"]):
                    if private:
                        self.assertNotIn(private, captured)
                self.assertNotIn(str(self.fixtures), captured)
                self.assertEqual(data["argv"][1], data["cwd"])
                self.assertFalse(data["answer_reachable"])
                self.assertEqual(data["prior_files"], [])
                self.assertEqual(data["patch_dir_files"], ["diff.patch"])
                cwd, diff = Path(data["cwd"]), Path(data["argv"][4]) / "diff.patch"
                for path in (cwd, diff):
                    self.assertFalse(path.is_relative_to(REVIEW.parents[1]))
                    self.assertFalse(path.is_relative_to(self.out))
                    self.assertNotIn(path, inputs)
                    self.assertFalse(path.exists())
                    inputs.add(path)
                self.assertEqual(data["head"], meta["introducing_commit"])
                self.assertEqual(data["branch"], "")
                self.assertEqual(data["log"], [meta["introducing_commit"]])
                self.assertTrue(data["fixing_absent"])
                self.assertEqual(data["branches"], ["first-review-marker"] if reviewer == "fake.stdin" else [])
                self.assertEqual([obj for obj in data["commits"] if obj.startswith("commit ")],
                                 [f"commit {meta['introducing_commit']}"])
                self.assertIn("return a - b" if name == "buggy" else "return a + b", data["source"])
                self.assertEqual(data["stdin"], patch if reviewer == "fake.stdin" else "")
                self.assertEqual(data["patch"], patch if reviewer == "file" else "")
                prompts.add(data["argv"][2])
        self.assertEqual(len(prompts), 1)
        sheet = self.out / "sheet.csv"
        with sheet.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(tuple(reader.fieldnames), FIELDS)
            rows = list(reader)
        expected = [(name, reviewer, clean, defects) for name, clean, defects in
                    (("buggy", "false", "1"), ("clean", "true", "0")) for reviewer in ("fake.stdin", "file")]
        self.assertEqual([(r["fixture"], r["reviewer"], r["clean"], r["defects_total"]) for r in rows], expected)
        for row in rows:
            self.assertEqual(row["exit"], "0")
            self.assertEqual(row["notes"], "")
            self.assertTrue(all(row[field] == "" for field in FIELDS[-4:-1]))
        self.assertNotIn(self.meta("buggy")["defects"][0], sheet.read_text(encoding="utf-8"))
        # A fresh worktree can be created from the cache when the source is unavailable.
        self.repo.rename(self.root / "offline")
        result = self.run_eval("file", "--out", str(self.root / "offline-out"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all(row["exit"] == "0" for row in self.read_rows(self.root / "offline-out")))

    def install_fixing_commit_probe(self):
        fixing = self.meta("buggy")["fixing_commit"]
        self.fake.write_text(FAKE_REVIEWER.replace(
            '    "argv": sys.argv[1:],',
            f'''    "fixing_absent": subprocess.run(
        ["git", "cat-file", "-e", {fixing!r}], stderr=subprocess.DEVNULL,
    ).returncode != 0,
    "argv": sys.argv[1:],''',
        ), encoding="utf-8")

    def test_cache_with_fixing_commit_is_rebuilt(self):
        self.make_repository()
        self.install_fixing_commit_probe()
        result = self.run_eval("file", "--only", "buggy")
        self.assertEqual(result.returncode, 0, result.stderr)
        bare, = self.checkouts.glob("cache/*.git")
        fixing = self.meta("buggy")["fixing_commit"]
        subprocess.run(["git", "--git-dir", str(bare), "fetch", "--depth=1", str(self.repo), fixing],
                       check=True, capture_output=True)
        second = self.root / "second"
        result = self.run_eval("file", "--only", "buggy", "--out", str(second))
        self.assertEqual(result.returncode, 0, result.stderr)
        review = json.loads((second / "buggy" / "file.out").read_text())
        self.assertTrue(review["fixing_absent"])
        self.assertEqual(review["log"], [self.meta("buggy")["introducing_commit"]])

    def test_status_with_untracked_cache_is_read_only(self):
        self.make_repository()
        self.fake.write_text("""
import subprocess
subprocess.run(["git", "-c", "core.untrackedCache=true", "status"], check=True)
""")
        result = self.run_eval("file", "--only", "buggy")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.out / "buggy/file.json").read_text())
        self.assertEqual(data["exit"], 0, data)

    def test_linked_checkout_head_and_index_changes_fail(self):
        self.make_repository()
        self.fake.write_text("""
import subprocess, sys
if sys.argv[1] == "file":
    subprocess.run(["git", "rm", "--cached", "arithmetic.py"], check=True)
else:
    subprocess.run(["git", "switch", "-c", "changed"], check=True)
print("No findings.")
""")
        result = self.run_eval("fake.stdin,file", "--only", "buggy")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("fake.stdin", "file"):
            data = json.loads((self.out / "buggy" / f"{name}.json").read_text())
            self.assertEqual(data["reason"], "modified checkout")

    def test_failure_and_timeout_keep_partial_logs_and_continue(self):
        self.make_repository()
        start = time.monotonic()
        result = self.run_eval("failed,timeout,file", "--timeout", "0.7", "--only", "buggy")
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Model calls: 3", result.stdout)
        for reviewer, exit_code, timed_out in (("failed", 9, False), ("timeout", 124, True), ("file", 0, False)):
            folder = self.out / "buggy"
            data = json.loads((folder / f"{reviewer}.json").read_text(encoding="utf-8"))
            self.assertEqual(data["exit"], exit_code)
            self.assertIs(data["timed_out"], timed_out)
            self.assertGreaterEqual(data["seconds"], 0)
            if timed_out:
                self.assertLess(data["seconds"], 1.65)
        self.assertIn("fake reviewer failed", (folder / "failed.err").read_text(encoding="utf-8"))
        self.assertIn("started", (folder / "timeout.out").read_text(encoding="utf-8"))
        self.assertIn("timed out", (folder / "timeout.err").read_text(encoding="utf-8"))
        self.assertEqual([(row["exit"], row["timed_out"]) for row in self.rows()],
                         [("9", "false"), ("124", "true"), ("0", "false")])

    def test_dry_run_prints_commands_and_creates_nothing(self):
        before = sorted(self.root.rglob("*"))
        result = self.run_eval("fake.stdin,file", "--dry-run", "--only", "buggy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(self.root.rglob("*")), before)
        self.assertIn("Model calls: 2", result.stdout)
        self.assertIn("buggy/fake.stdin:", result.stdout)
        self.assertIn("buggy/file:", result.stdout)
        self.assertIn(" < ", result.stdout)
        self.assertNotIn(self.meta("buggy")["defects"][0], result.stdout)

    def test_output_path_cannot_write_into_an_unselected_fixture(self):
        before = sorted(self.fixtures.rglob("*"))
        result = self.run_eval("file", "--only", "buggy", "--out", str(self.fixtures / "clean"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be outside the fixture tree", result.stderr)
        self.assertEqual(sorted(self.fixtures.rglob("*")), before)

    def test_fixture_answers_in_patch_are_setup_errors_before_any_call(self):
        meta = self.meta("buggy")
        patch = self.fixtures / "buggy" / "diff.patch"
        original = patch.read_text()
        for answer, label in (
            (meta["defects"][0], "defects"),
            (meta["chosen_because"], "chosen_because"),
            (meta["fixing_commit"], "fixing_commit"),
            (meta["fixing_commit"][:12].upper(), "fixing_commit"),
        ):
            with self.subTest(label=label, answer=answer):
                patch.write_text(original + "\n+" + answer)
                result = self.run_eval("file", "--only", "clean,buggy")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("buggy/meta.json", result.stderr)
                self.assertIn(f"diff.patch contains {label}", result.stderr)
                self.assertFalse(self.out.exists())
                self.assertFalse(self.checkouts.exists())

    def test_default_paths_use_external_xdg_state(self):
        self.make_repository()
        state = self.root / "xdg-state"
        command = [
            sys.executable, str(REVIEW / "run.py"), "--config", str(self.config),
            "--fixtures", str(self.fixtures), "--reviewers", "file", "--only", "buggy",
        ]
        for _ in range(2):
            result = subprocess.run(command, cwd=self.root, text=True, capture_output=True,
                                    env={**os.environ, "XDG_STATE_HOME": str(state)}, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
        review_state = state / "agent-workflow-evals" / "review"
        self.assertTrue((review_state / "checkouts" / "cache").is_dir())
        runs = list((review_state / "runs").iterdir())
        self.assertEqual(len(runs), 2)
        for run in runs:
            self.assertRegex(run.name, r"^\d{8}T\d{6}\.\d{6}Z-[a-f0-9]+$")
            self.assertEqual(self.read_rows(run)[0]["exit"], "0")

    def test_refuses_repository_overlapping_and_symlink_paths(self):
        link = self.root / "out-link"
        link.symlink_to(self.out, target_is_directory=True)
        for option, path, reason in (
            ("--out", REVIEW / "test-output", "outside the evals repository"),
            ("--checkout-root", REVIEW / "test-checkout", "outside the evals repository"),
            ("--out", self.checkouts / "nested", "must not overlap"),
            ("--checkout-root", self.out / "nested", "must not overlap"),
            ("--out", link, "symlink is not allowed"),
        ):
            with self.subTest(option=option, path=path):
                result = self.run_eval("file", option, str(path))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(reason, result.stderr)
        self.assertFalse(self.out.exists())

    def test_refuses_to_overwrite_existing_sheet_or_follow_output_symlink(self):
        self.out.mkdir()
        sheet = self.out / "sheet.csv"
        original = self.root / "original.csv"
        original.write_text("scored data")
        sheet.symlink_to(original)
        result = self.run_eval("file")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("new or empty directory", result.stderr)
        self.assertTrue(sheet.is_symlink())
        self.assertEqual(original.read_text(), "scored data")
        sheet.unlink()
        sheet.write_text("filled sheet")
        result = self.run_eval("file")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(sheet.read_text(), "filled sheet")

    def test_missing_commit_fails_each_reviewer_and_continues(self):
        self.make_repository()
        meta = self.meta("buggy")
        self.write_meta("buggy", {**meta, "introducing_commit": "a" * 40})
        result = self.run_eval("json.good,file")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([(row["fixture"], row["exit"]) for row in self.rows()],
                         [("buggy", "1"), ("buggy", "1"), ("clean", "0"), ("clean", "0")])
        for row in self.rows()[:2]:
            self.assertIn("fetch", row["notes"])

    def test_scp_style_remote_uses_ssh_transport(self):
        meta = self.meta("buggy")
        self.write_meta("buggy", {**meta, "repo_url": "user@example.invalid:project"})
        ssh = self.root / "fake-ssh"
        ssh.write_text("#!/bin/sh\nprintf 'fake ssh invoked\\n' >&2\nexit 1\n")
        ssh.chmod(0o700)
        env = {**os.environ, "GIT_SSH": str(ssh), "GIT_SSH_VARIANT": "ssh", "GIT_ALLOW_PROTOCOL": "ssh"}
        env.pop("GIT_SSH_COMMAND", None)
        result = subprocess.run(
            self.eval_command("file", "--only", "buggy"), cwd=self.root,
            env=env, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        row, = self.rows()
        self.assertEqual(row["exit"], "1")
        self.assertIn("fake ssh invoked", row["notes"])

    def test_empty_and_invalid_json_fail_and_valid_json_saves_only_response(self):
        self.make_repository()
        result = self.run_eval("empty,json.denied,json.status,json.empty,json.good", "--only", "buggy")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.rows()
        self.assertEqual([row["exit"] for row in rows], ["1", "1", "1", "1", "0"])
        for row, reason in zip(rows, ("empty output", "denied actions", "status", "empty response")):
            self.assertIn(reason, row["notes"])
        self.assertEqual((self.out / "buggy" / "json.good.out").read_text(), "No findings.")

    def test_invalid_command_templates_fail_at_startup(self):
        original = json.loads(self.config.read_text())
        for change, reason in (
            ({"argv": ["unused", "{unknown}"]}, "unknown placeholders: unknown"),
            ({"argv": ["unused", "{diff_dir}"], "stdin": None}, "must use {diff}"),
        ):
            with self.subTest(change=change):
                spec = original["commands"]["review"]["file"]
                spec.update(change)
                self.config.write_text(json.dumps(original))
                result = self.run_eval("file")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertFalse(self.out.exists())

    def test_interrupt_keeps_flushed_rows_and_cleans_up(self):
        self.make_repository()
        with subprocess.Popen(self.eval_command("file,interrupt,empty", "--only", "buggy"),
                              cwd=self.root, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                deadline = time.monotonic() + 8
                while not (self.root / "ready").exists():
                    self.assertIsNone(process.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                self.assertEqual([(row["reviewer"], row["exit"]) for row in self.rows()], [("file", "0")])
                process.send_signal(signal.SIGINT)
                _, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 130, stderr)
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    process.communicate(timeout=5)
        self.assertEqual([(row["reviewer"], row["exit"]) for row in self.rows()],
                         [("file", "0"), ("interrupt", "130")])
        self.assertEqual(list(self.checkouts.glob("call-*")), [])

    def write_sheet(self, rows):
        self.out.mkdir(exist_ok=True)
        with (self.out / "sheet.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(FIELDS)
            writer.writerows(rows)

    def test_score_counts_and_exclusions(self):
        self.write_sheet([
            ("buggy", "one", "false", 2, 0, "false", 2, 1, 1, 2, ""),
            ("clean", "one", "true", 0, 0, "false", 6, 0, 0, 0, ""),
            ("missed", "one", "false", 1, 9, "false", 4, 1, 0, 1, ""),
            ("missed", "two", "false", 1, 0, "false", 17, 0, 0, 0, ""),
            ("buggy", "two", "false", 2, 0, "false", 17, 2, 0, 2, ""),
            ("clean", "two", "true", 0, 0, "false", 3, 0, 1, 1, ""),
            ("mixed", "one", "false", 1, 0, "false", 20, "", "", "", ""),
            ("mixed", "two", "false", 1, 0, "false", 3, 0, 0, 0, ""),
            ("unscored-failure", "one", "false", 1, 124, "true", 900, "", "", "", ""),
            ("unscored-timeout", "three", "false", 1, 0, "true", 800, "", "", "", ""),
        ])
        result = self.score("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["reviewers"]["one"], {
            "fixtures_reviewed": 2, "failed_runs": 2, "defects_caught": 1, "defects_shown": 2,
            "buggy_fixtures_caught": 1, "clean_fixtures_zero_claims": 1, "clean_fixtures": 1,
            "false_claims_buggy": 1, "false_claims_clean": 0, "total_claims": 2, "median_seconds": 6,
        })
        self.assertEqual(summary["reviewers"]["two"]["false_claims_clean"], 1)
        self.assertEqual(summary["reviewers"]["two"]["median_seconds"], 10)
        self.assertEqual(summary["reviewers"]["three"]["failed_runs"], 1)
        self.assertIsNone(summary["reviewers"]["three"]["median_seconds"])
        self.assertEqual(summary["fixtures"], {"buggy": ["one", "two"], "clean": [], "missed": [], "mixed": []})
        self.assertEqual(summary["uncaught_fixtures"], ["missed"])
        self.assertEqual(summary["failed"], {
            "missed": ["one"], "unscored-failure": ["one"], "unscored-timeout": ["three"],
        })
        self.assertEqual(summary["not_fully_scored"], ["mixed"])
        self.assertEqual(summary["unscored"], [{"fixture": "mixed", "reviewer": "one"}])
        result = self.score()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Defects caught: 1 of 2", result.stdout)
        self.assertIn("Buggy fixtures not fully scored: mixed", result.stdout)
        self.assertIn("missed failed: one", result.stdout)
        self.assertIn("buggy: one, two", result.stdout)

    def test_score_rejects_impossible_or_partially_filled_values(self):
        for counts, expected in (
            ((2, 0, 2), "caught cannot exceed defects_total"),
            ((1, 1, 1), "caught needs at least one claim that is not false"),
            ((1, 0, 0), "caught needs at least one claim that is not false"),
            ((-1, 0, 1), "caught must be a nonnegative integer"),
            ((0, "", 1), "false_claims must be a nonnegative integer"),
            ((0, 0, "1.5"), "total_claims must be a nonnegative integer"),
        ):
            with self.subTest(counts=counts):
                self.write_sheet([("buggy", "one", "false", 1, 0, "false", 1, *counts, "")])
                result = self.score("--json")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("line 2 (buggy/one)", result.stderr)
                self.assertIn(expected, result.stderr)
        for counts in ((1, 0, 1), (0, 0, 1)):
            with self.subTest(clean_counts=counts):
                self.write_sheet([("clean", "one", "true", 0, 0, "false", 1, *counts, "")])
                result = self.score("--json")
                self.assertEqual(result.returncode, 1)
                self.assertIn("line 2 (clean/one)", result.stderr)
                self.assertIn("clean fixtures require caught == 0 and false_claims == total_claims", result.stderr)


if __name__ == "__main__":
    unittest.main()
