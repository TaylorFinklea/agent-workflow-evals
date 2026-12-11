import fcntl
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import tempfile
import unittest
from unittest import mock


AWL = Path(__file__).resolve().parents[1] / "ledger" / "awl"


class LedgerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "nested" / "state" / "ledger.jsonl"
        self.config = Path(directory.name) / "config.json"
        self.config.write_text(json.dumps({"split": {"window": 20, "cap": 12}}))
        self.env = dict(os.environ, AWL_LEDGER=str(self.path), AWL_CONFIG=str(self.config))

    def awl(self, *args, status=0, as_json=True):
        command = [AWL, *args]
        if as_json:
            command.append("--json")
        result = subprocess.run(
            command, env=self.env, text=True, capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
            return result.stderr
        return json.loads(result.stdout) if as_json else result.stdout

    def start_args(self, task, lane):
        return (
            "task", "start", "--id", task, "--repo", "example", "--tier", "standard",
            "--lane", lane, "--model", "test-model",
        )

    def start(self, task, lane="codex", *args, **kwargs):
        return self.awl(*self.start_args(task, lane), *args, **kwargs)

    def start_many(self, lane, count):
        for index in range(count):
            self.start(f"{lane}-{index}", lane)

    def review(self, task, name):
        return self.awl("review", "done", "--task", task, "--reviewer", name)

    def finding(self, task, reviewers, **kwargs):
        return self.awl(
            "finding", "add", "--task", task, "--reviewers", reviewers,
            "--severity", "bug", "--claim", "An adopted finding", **kwargs,
        )

    def test_duplicate_id_leaves_ledger_unchanged(self):
        event = self.start("sample")
        self.assertEqual(event["v"], 1)
        self.assertEqual(event["event"], "task.start")
        self.assertTrue(event["ts"].endswith("Z"))
        before = self.path.read_bytes()
        self.assertIn("already exists", self.start("sample", "lead", status=1))
        self.assertEqual(self.path.read_bytes(), before)

    def test_cap_at_twelve_of_twenty_and_force(self):
        below_cap = self.start("below-cap", "codex", "--force", "Capacity exception")
        self.assertNotIn("forced", below_cap)
        self.start_many("codex", 11)
        self.start_many("claude", 8)
        self.assertIn("claude", self.start("blocked", status=1))
        self.start("blank-reason", "codex", "--force", " ", status=2)
        event = self.start("override", "codex", "--force", "Capacity exception")
        self.assertEqual(event["forced"], "Capacity exception")
        self.assertEqual(self.awl("report")["lanes"]["codex"]["forced"], 1)

    def test_missing_config_uses_defaults_with_ledger_override(self):
        self.env["AWL_CONFIG"] = str(self.config.with_name("missing.json"))
        split = self.awl("split")
        self.assertEqual((split["window"], split["cap"]), (20, 12))
        self.start("sample")
        self.assertTrue(self.path.is_file())

    def test_alternative_config_sets_window_and_cap(self):
        del self.env["AWL_LEDGER"]
        self.config.write_text(json.dumps({
            "ledger_path": str(self.path.relative_to(self.config.parent)),
            "split": {"window": 6, "cap": 4},
        }))
        self.start_many("codex", 4)
        self.start_many("claude", 2)
        split = self.awl("split")
        self.assertEqual((split["window"], split["cap"]), (6, 4))
        self.assertIn("at the cap (4)", self.start("blocked", status=1))
        self.start("next-claude", "claude")
        self.assertEqual(self.awl("split")["counts"], {"codex": 3, "claude": 3})
        self.start("next-codex")
        self.assertEqual(len(self.path.read_bytes().splitlines()), 8)

    def test_lead_tasks_do_not_count_and_are_never_capped(self):
        self.start_many("codex", 12)
        self.start_many("lead", 21)
        self.assertEqual(self.awl("split")["counts"], {"codex": 12, "claude": 0})
        self.assertIn("claude", self.start("blocked", status=1))

    def test_abandoned_task_releases_capacity(self):
        self.start_many("codex", 12)
        self.awl("task", "abandon", "--id", "codex-0", "--reason", "Launch failed")
        self.assertEqual(self.awl("split")["counts"]["codex"], 11)
        self.start("replacement")
        self.assertEqual(self.awl("report")["lanes"]["codex"]["abandoned"], 1)
        self.assertIn("abandoned", self.awl(
            "task", "finish", "--id", "codex-0", "--check", "pass", status=1
        ))

    def test_window_slides_and_backfills_after_abandonment(self):
        self.start_many("codex", 12)
        self.start_many("claude", 9)
        self.assertEqual(self.awl("split")["counts"], {"codex": 11, "claude": 9})
        self.awl("task", "abandon", "--id", "claude-8", "--reason", "Dropped")
        self.assertEqual(self.awl("split")["counts"], {"codex": 12, "claude": 8})
        self.start("next-claude", "claude")
        self.start("next-codex")
        self.assertEqual(self.awl("split")["counts"], {"codex": 11, "claude": 9})

    def test_split_equal_unequal_and_capped(self):
        self.assertEqual(self.awl("split")["next_lane"], "either")
        self.start("first", "claude")
        unequal = self.awl("split")
        self.assertEqual(unequal["next_lane"], "codex")
        self.assertEqual(unequal["at_cap"], {"codex": False, "claude": False})
        self.start("second")
        self.assertEqual(self.awl("split")["next_lane"], "either")
        self.start_many("claude", 11)
        capped = self.awl("--json", "split", as_json=False)
        self.assertEqual(json.loads(capped)["at_cap"], {"codex": False, "claude": True})
        self.assertIn("claude: 12 (at cap)", self.awl("split", as_json=False))

    def test_finding_requires_all_reviewers_and_assigns_sequential_ids(self):
        self.start("sample")
        self.review("sample", "A")
        self.assertIn("B", self.finding("sample", "A,B", status=1))
        self.assertEqual(self.finding("sample", "A", as_json=False).strip(), "F1")
        self.review("sample", "B")
        finding = self.finding("sample", "A, B,A")
        self.assertEqual(finding["finding_id"], "F2")
        self.assertEqual(finding["reviewers"], ["A", "B"])

    def test_reviewer_names_are_normalized_and_validated_in_all_commands(self):
        self.start("sample")
        name = "A.2_team-review"
        self.assertEqual(self.review("sample", f"  {name}\t")["reviewer"], name)
        self.assertEqual(self.finding("sample", f" {name} ")["reviewers"], [name])
        self.assertEqual(self.awl(
            "finding", "rejected", "--task", "sample", "--reviewer", f" {name} ", "--count", "1"
        )["reviewer"], name)
        before = self.path.read_bytes()
        for invalid in (" ", "-leading", "two words", "Åsa"):
            with self.subTest(reviewer=invalid):
                self.awl("review", "done", "--task", "sample", "--reviewer", invalid, status=2)
                self.finding("sample", invalid, status=2)
                self.awl(
                    "finding", "rejected", "--task", "sample", "--reviewer", invalid,
                    "--count", "1", status=2,
                )
        self.finding("sample", f"{name},", status=2)
        self.assertEqual(self.path.read_bytes(), before)

    def test_rejected_finding_requires_reviewer_to_have_reviewed_that_task(self):
        self.start("sample")
        self.start("another")
        self.review("another", "A")
        before = self.path.read_bytes()
        self.assertIn("no review done", self.awl(
            "finding", "rejected", "--task", "sample", "--reviewer", "A", "--count", "1", status=1
        ))
        self.assertEqual(self.path.read_bytes(), before)

    def test_duplicate_reviews_are_accepted_but_counted_once_per_task(self):
        self.start("sample")
        self.start("another")
        self.review("sample", "A")
        self.review("sample", "A")
        self.review("another", "A")
        self.assertEqual(len(self.path.read_bytes().splitlines()), 5)
        self.assertEqual(self.awl("report")["reviewers"]["A"]["reviews_done"], 2)

    def test_reviewer_counts_and_miss_attribution(self):
        self.start("sample")
        self.start("another")
        self.review("sample", "A")
        self.review("sample", "B")
        self.review("another", "C")
        self.finding("sample", "A")
        self.finding("sample", "A,B")
        self.awl("finding", "rejected", "--task", "sample", "--reviewer", "A", "--count", "3")
        self.awl("miss", "add", "--task", "sample", "--fix", "abc123", "--note", "Later bug")
        self.review("sample", "D")
        reviewers = self.awl("report")["reviewers"]
        self.assertEqual(reviewers["A"], {
            "reviews_done": 1, "adopted": 2, "unique": 1, "shared": 1,
            "rejected": 3, "misses": 1,
        })
        self.assertEqual(reviewers["B"], {
            "reviews_done": 1, "adopted": 1, "unique": 0, "shared": 1,
            "rejected": 0, "misses": 1,
        })
        for name in ("C", "D"):
            self.assertEqual(reviewers[name]["reviews_done"], 1)
            self.assertEqual(reviewers[name]["misses"], 0)

    def test_miss_without_completed_reviews_charges_nobody(self):
        self.start("sample")
        miss = self.awl("miss", "add", "--task", "sample", "--fix", "abc123", "--note", "Later bug")
        self.assertNotIn("reviewers", miss)
        self.review("sample", "A")
        self.assertEqual(self.awl("report")["reviewers"]["A"]["misses"], 0)

    def test_first_try_rate_and_no_check(self):
        for index, (check, retries) in enumerate((
            ("pass", "0"), ("pass", "1"), ("fail", "0"), ("none", "0")
        )):
            task = f"T{index}"
            self.start(task)
            self.awl("task", "finish", "--id", task, "--check", check, "--retries", retries)
        self.start("open")
        self.assertEqual(self.awl("report")["lanes"]["codex"], {
            "started": 5, "finished": 4, "abandoned": 0, "forced": 0,
            "first_try_passed": 1, "finished_with_check": 3, "first_try_rate": "1/3",
            "check_none": ["T3"],
        })
        self.assertIn("No done-check: T3", self.awl("report", as_json=False))

    def test_lifecycle_and_open_list(self):
        self.start("first")
        self.start("second")
        self.start("third", "lead")
        self.awl("task", "launched", "--id", "first", "--pid", "123", "--log", "/tmp/run")
        self.awl("task", "finish", "--id", "third", "--check", "pass")
        self.awl("task", "abandon", "--id", "second", "--reason", "Dropped")
        self.assertIn("finished", self.awl(
            "task", "finish", "--id", "third", "--check", "pass", status=1
        ))
        tasks = self.awl("task", "list")
        self.assertEqual([task["status"] for task in tasks], ["open", "abandoned", "finished"])
        self.assertEqual(tasks[0]["pid"], 123)
        self.assertEqual(tasks[0]["log"], "/tmp/run")
        self.assertEqual(self.awl("task", "list", "--open"), [tasks[0]])

    def test_closed_tasks_refuse_abandon_and_launch_without_appending(self):
        self.start("finished")
        self.start("abandoned")
        self.awl("task", "finish", "--id", "finished", "--check", "pass")
        self.awl("task", "abandon", "--id", "abandoned", "--reason", "Dropped")
        before = self.path.read_bytes()
        for task in ("finished", "abandoned"):
            for action, options in (("abandon", ("--reason", "Dropped")), ("launched", ())):
                with self.subTest(task=task, action=action):
                    self.assertIn(f"already {task}", self.awl(
                        "task", action, "--id", task, *options, status=1
                    ))
                    self.assertEqual(self.path.read_bytes(), before)

    def test_invalid_ledger_line_refuses_to_append(self):
        self.start("sample")
        prefix = self.path.read_bytes()
        header = {"v": 1, "ts": "2000-01-01T00:00:00Z"}
        finding = {
            "event": "finding.add", "id": "sample", "severity": "bug",
            "claim": "Example", "finding_id": "F1",
        }
        cases = (
            (b'{"v":1', "incomplete line"),
            (b"\xff\n", "utf-8"),
            ({**finding, "reviewers": "A"}, "invalid field 'reviewers'"),
            ({**finding, "reviewers": []}, "invalid field 'reviewers'"),
            ({**finding, "reviewers": ["bad name"]}, "invalid field 'reviewers'"),
            ({"event": "miss.add", "id": "sample", "fix": "abc123", "note": "Example",
              "reviewers": []}, "invalid field 'reviewers'"),
            ({"event": "review.done", "reviewer": "A"}, "missing field 'id'"),
            ({"event": "review.done", "id": "missing", "reviewer": "A"}, "unknown task"),
            ({"event": "task.finish", "id": "sample", "check": "bad", "retries": 0},
             "invalid field 'check'"),
            ({"event": "task.launched", "id": "sample", "pid": True}, "invalid field 'pid'"),
            ({"event": "unknown", "id": "sample"}, "unknown event"),
        )
        for event, message in cases:
            with self.subTest(event=event):
                line = event if isinstance(event, bytes) else (
                    json.dumps({**header, **event}) + "\n"
                ).encode("utf-8")
                before = prefix + line
                self.path.write_bytes(before)
                error = self.start("would-append", status=1)
                self.assertTrue(error.startswith("awl: ledger line 2: "), error)
                self.assertIn(message, error)
                self.assertEqual(self.path.read_bytes(), before)

    def test_unknown_ids_and_usage_errors(self):
        for command in (
            ("task", "launched", "--id", "missing"),
            ("task", "finish", "--id", "missing", "--check", "none"),
            ("task", "abandon", "--id", "missing", "--reason", "Dropped"),
            ("review", "done", "--task", "missing", "--reviewer", "A"),
            ("finding", "add", "--task", "missing", "--reviewers", "A",
             "--severity", "bug", "--claim", "Claim"),
            ("finding", "rejected", "--task", "missing", "--reviewer", "A", "--count", "1"),
            ("miss", "add", "--task", "missing", "--fix", "abc123", "--note", "Later bug"),
        ):
            with self.subTest(command=command[:2]):
                self.assertIn("unknown task", self.awl(*command, status=1))
        self.awl("task", "start", status=2)
        self.awl("report", "--since", "2026-02-30", status=2)
        self.assertEqual(self.path.read_bytes(), b"")

    def test_report_since_filters_each_event_on_its_utc_date(self):
        self.start("sample")
        self.review("sample", "Older")
        self.review("sample", "A")
        self.review("sample", "A")
        self.awl("task", "finish", "--id", "sample", "--check", "pass")
        events = [json.loads(line) for line in self.path.read_text().splitlines()]
        for index, event in enumerate(events):
            event["ts"] = "2000-01-01T23:59:59Z" if index < 3 else "2000-01-02T00:00:00Z"
        self.path.write_text("".join(json.dumps(event) + "\n" for event in events))
        report = self.awl("report", "--since", "2000-01-02")
        self.assertEqual(report["lanes"]["codex"]["started"], 0)
        self.assertEqual(report["lanes"]["codex"]["finished"], 1)
        self.assertEqual(set(report["reviewers"]), {"A"})
        self.assertEqual(report["reviewers"]["A"]["reviews_done"], 1)

    def test_private_file_and_parent_modes(self):
        self.start("sample")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.parent.parent.stat().st_mode), 0o700)
        lock = self.path.with_name(self.path.name + ".lock")
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)

    def test_appends_sync_flushed_data_and_sync_parent_only_on_creation(self):
        run = runpy.run_path(str(AWL))["run"]
        synced = []
        real_fsync = os.fsync

        def record_fsync(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                self.assertTrue(os.path.samestat(os.fstat(descriptor), self.path.parent.stat()))
                synced.append("parent")
            else:
                synced.append([json.loads(line)["id"] for line in self.path.read_bytes().splitlines()])
            real_fsync(descriptor)

        fields = {"repo": "example", "tier": "standard", "lane": "codex", "model": "test-model"}
        with mock.patch.dict(os.environ, self.env), mock.patch.object(os, "fsync", record_fsync):
            for task_id in ("first", "second"):
                run("task.start", {"id": task_id, **fields})
        self.assertEqual(synced, [["first"], "parent", ["first", "second"]])

    def race_starts(self, paths):
        lock_path = self.path.with_name(self.path.name + ".lock")
        processes = []
        try:
            with lock_path.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                for index, path in enumerate(paths):
                    processes.append(subprocess.Popen(
                        [AWL, *self.start_args(f"racing-{index}", "codex")],
                        env=dict(self.env, AWL_LEDGER=str(path)), text=True,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    ))
            for process in processes:
                _, stderr = process.communicate(timeout=10)
                self.assertIn(process.returncode, (0, 1), stderr)
                if process.returncode == 1:
                    self.assertIn("claude", stderr)
            return sum(process.returncode == 0 for process in processes)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_concurrent_starts_enforce_cap(self):
        self.path.parent.mkdir(parents=True)
        self.assertEqual(self.race_starts([self.path] * 30), 12)
        self.assertEqual(len(self.path.read_text().splitlines()), 12)
        self.assertEqual(self.awl("split")["counts"]["codex"], 12)

    def test_concurrent_starts_through_symlink_share_the_same_lock(self):
        self.start_many("codex", 11)
        alias = self.config.parent / "alias.jsonl"
        alias.symlink_to(self.path)
        self.assertEqual(self.race_starts([self.path, alias]), 1)
        self.assertFalse(alias.with_name(alias.name + ".lock").exists())
        self.assertEqual(len(self.path.read_bytes().splitlines()), 12)


if __name__ == "__main__":
    unittest.main()
