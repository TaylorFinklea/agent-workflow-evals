import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from evals.plan_review import run


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evals" / "plan_review" / "fixtures"
REVIEWERS = ["neon", "astra63-high", "opus-high", "sonnet-high"]
FAKE = """
import json
from pathlib import Path
import sys

cwd = Path.cwd()
packet, = (cwd.parent / "packet").iterdir()
data = json.dumps({
    "cwd": str(cwd),
    "argv": sys.argv[1:],
    "files": sorted(str(p.relative_to(cwd.parent)) for p in cwd.parent.rglob("*")
                    if p.is_file() and ".git" not in p.parts),
    "stdin": sys.stdin.read(),
    "packet": packet.read_text(),
    "source": (cwd / "schema.sql").read_text(),
    "plan": (cwd / "plan.md").read_text(),
})
if sys.argv[1] == "agy":
    print(json.dumps({"status": "SUCCESS", "response": data}))
else:
    print(data)
"""


class PlanReviewTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.out = self.root / "out"
        self.checkouts = self.root / "checkouts"
        self.fake = self.root / "fake.py"
        self.fake.write_text(FAKE)
        config = json.loads((ROOT / "config.json").read_text())
        for spec in config["commands"]["plan_review"].values():
            spec["argv"][:0] = [sys.executable, str(self.fake)]
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps(config))

    def evaluate(self, *args, env=None, default_root=False):
        return subprocess.run([
            sys.executable, str(FIXTURES.parent / "run.py"), "--config", str(self.config),
            "--reviewers", ",".join(REVIEWERS), "--out", str(self.out),
            *([] if default_root else ["--checkout-root", str(self.checkouts)]), *args,
        ], cwd=self.root, capture_output=True, text=True, timeout=60, check=True, env=env)

    def test_fixtures(self):
        fixtures = [run.read_fixture(p) for p in FIXTURES.iterdir() if p.is_dir()]
        self.assertEqual(len(fixtures), 8)
        self.assertEqual(sum(f.clean for f in fixtures), 2)
        for fixture in fixtures:
            self.assertTrue(fixture.plan.strip())
            self.assertTrue(fixture.context)
            self.assertEqual(fixture.defects_total, 0 if fixture.clean else 1)

    def test_rejects_extra_defect_and_link_to_answers(self):
        folder = self.root / "plan-001"
        shutil.copytree(FIXTURES / folder.name, folder)
        meta = folder / "meta.json"
        link = folder / "context" / "source.py"
        link.symlink_to(meta)
        with self.assertRaisesRegex(ValueError, "regular file"):
            run.read_fixture(folder)
        link.unlink()
        data = json.loads(meta.read_text())
        data["defects"].append("Second defect")
        meta.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "exactly one"):
            run.read_fixture(folder)

    def test_rejects_verbatim_defect_in_plan(self):
        folder = self.root / "plan-001"
        shutil.copytree(FIXTURES / folder.name, folder)
        defect, = json.loads((folder / "meta.json").read_text())["defects"]
        with (folder / "plan.md").open("a") as plan:
            plan.write(defect)
        with self.assertRaisesRegex(ValueError, "plan.md: contains answer text"):
            run.read_fixture(folder)

    def test_rejects_answers_in_context(self):
        folder = self.root / "plan-001"
        shutil.copytree(FIXTURES / folder.name, folder)
        meta = json.loads((folder / "meta.json").read_text())
        for answer in (*meta["defects"], meta["chosen_because"]):
            with self.subTest(answer=answer):
                (folder / "context/schema.sql").write_text("-- " + answer)
                with self.assertRaisesRegex(ValueError, "schema.sql: contains answer text"):
                    run.read_fixture(folder)

    def test_private_command_path_only_fails_that_reviewer(self):
        config = json.loads(self.config.read_text())
        config["commands"]["plan_review"]["opus-high"]["argv"].append(str(FIXTURES))
        self.config.write_text(json.dumps(config))
        self.evaluate("--only", "plan-001", "--reviewers", "opus-high,sonnet-high")
        folder = self.out / "plan-001"
        failure = json.loads((folder / "opus-high.json").read_text())
        self.assertNotEqual(failure["exit"], 0)
        self.assertIn("private path", failure["reason"])
        self.assertEqual(json.loads((folder / "sonnet-high.json").read_text())["exit"], 0)

    def test_private_path_delimiters_in_arguments(self):
        for value in ("--dirs=/tmp/run,/opt", "--dirs=/tmp/run:/opt", "cat '/tmp/run' > x",
                      "/tmp/run\n", '{"directory":"/tmp/run"}', "Read /tmp/run.", "/tmp/run.\n"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "private path"):
                run.review.run_reviewer([value], False, False, self.fake, self.checkouts,
                                        1, ["/tmp/run"])

    def test_sibling_paths_in_arguments_and_path(self):
        self.out = self.root / "run"
        self.checkouts = self.root / "run.checkouts"
        siblings = [str(self.root / name) for name in ("run-tools", "run_x", "run.v2")]
        self.fake.write_text("""
import os, sys
print(*sys.argv[-3:], sep="\\n")
print(os.environ["PATH"])
""")
        config = json.loads(self.config.read_text())
        args = [f"--tools={sibling}" for sibling in siblings]
        config["commands"]["plan_review"]["opus-high"]["argv"].extend(args)
        self.config.write_text(json.dumps(config))
        path = os.pathsep.join([str(self.out), str(self.root / "x/../run/bin"),
                                str(self.out / "../tools"), f"relative{self.out}/bin",
                                *siblings, "/usr/bin"])
        self.evaluate("--only", "plan-001", "--reviewers", "opus-high",
                      env={**os.environ, "PATH": path})
        lines = (self.out / "plan-001/opus-high.out").read_text().splitlines()
        self.assertEqual(lines, [*args, os.pathsep.join([*siblings, "/usr/bin"])])

    def test_default_checkout_and_environment_hide_private_paths(self):
        self.fake.write_text("""
import json, os, sys
print(json.dumps(dict(env=dict(os.environ), argv=sys.argv, cwd=os.getcwd())))
""")
        fixtures = self.root / "inputs"
        shutil.copytree(FIXTURES, fixtures)
        env = {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": os.pathsep.join(["/usr/bin", str(ROOT / ".venv/bin"), "/bin"]),
            "SEARCH_DIRS": os.pathsep.join([str(ROOT), "/usr/share"]),
            "PWD": str(ROOT), "OLDPWD": str(ROOT.parent),
            "SOURCE": f"prefix={ROOT}/config.json", "ANSWERS": str(fixtures / "plan-001"),
            "LOG": str(self.out / "sheet.csv"), "XDG_STATE_HOME": str(self.root / "state"),
        }
        self.evaluate("--only", "plan-001", "--fixtures", str(fixtures),
                      "--reviewers", "opus-high", env=env, default_root=True)
        raw = (self.out / "plan-001/opus-high.out").read_text()
        data = json.loads(raw)
        self.assertEqual(data["env"]["PWD"], data["cwd"])
        self.assertNotIn("OLDPWD", data["env"])
        self.assertNotIn("SOURCE", data["env"])
        self.assertEqual(data["env"]["SEARCH_DIRS"], "/usr/share")
        self.assertEqual(data["env"]["PATH"], os.pathsep.join(["/usr/bin", "/bin"]))
        for path in (ROOT, fixtures, self.out):
            self.assertNotIn(str(path), raw)
        self.assertFalse(Path(data["cwd"]).is_relative_to(self.root))

    def test_new_state_file_is_recorded_and_review_succeeds(self):
        self.fake.write_text(FAKE + '\n(cwd / ".state").mkdir()\n(cwd / ".state/log").touch()')
        self.evaluate("--only", "plan-001", "--reviewers", "opus-high")
        result = json.loads((self.out / "plan-001/opus-high.json").read_text())
        self.assertEqual(result["exit"], 0)
        self.assertEqual(result["created_files"], [".state/log"])

    def test_modified_checkout_is_excluded_from_blind_grading(self):
        self.fake.write_text(FAKE + '\n(cwd / "plan.md").write_text("changed")')
        self.evaluate("--only", "plan-001", "--reviewers", "opus-high")
        result = json.loads((self.out / "plan-001/opus-high.json").read_text())
        self.assertNotEqual(result["exit"], 0)
        self.assertEqual(result["reason"], "modified checkout")
        self.assertFalse((self.out / "blind").exists())
        self.assertEqual(json.loads((self.out / "key.json").read_text()),
                         {"failed": {"plan-001": ["opus-high"]}})

    def test_failed_reviewers_do_not_hide_a_scored_miss(self):
        self.fake.write_text("""
import sys, time
if sys.argv[1] == "fail":
    sys.exit(9)
if sys.argv[1] == "slow":
    time.sleep(30)
print("No findings.")
""")
        commands = {name: {"argv": [sys.executable, str(self.fake), name], "stdin": "packet"}
                    for name in ("ok", "slow", "fail")}
        self.config.write_text(json.dumps({"commands": {"plan_review": commands}}))
        self.evaluate("--only", "plan-001", "--reviewers", "ok,slow,fail", "--timeout", "2")
        failed = {"plan-001": ["fail", "slow"]}
        self.assertEqual(json.loads((self.out / "key.json").read_text()),
                         {"plan-001/R1": "ok", "failed": failed})
        self.assertEqual(len(list((self.out / "blind").rglob("*.out"))), 1)
        sheet = self.out / "sheet.csv"
        with sheet.open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([r["exit"] for r in rows], ["0", "124", "9"])
        rows[0].update(caught="0", false_claims="0", total_claims="0")
        with sheet.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=run.review.SHEET_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        summary = json.loads(subprocess.check_output([
            sys.executable, str(ROOT / "evals/review/score.py"), str(sheet), "--json",
        ], timeout=60))
        self.assertEqual(summary["failed"], failed)
        self.assertEqual(summary["not_fully_scored"], [])
        self.assertEqual(summary["uncaught_fixtures"], ["plan-001"])
        report = subprocess.check_output([
            sys.executable, str(ROOT / "evals/review/score.py"), str(sheet),
        ], text=True, timeout=60)
        self.assertIn("Buggy fixtures not fully scored: none\n\nFailed reviewers:\n  plan-001 failed: fail, slow", report)
        for name in ("fail", "slow"):
            self.assertEqual(summary["reviewers"][name]["fixtures_reviewed"], 0)
            self.assertEqual(summary["reviewers"][name]["failed_runs"], 1)

    def test_private_inputs_blind_labels_and_shared_scorer(self):
        self.evaluate("--only", "plan-001")
        folder = FIXTURES / "plan-001"
        meta = json.loads((folder / "meta.json").read_text())
        packets, paths = set(), set()
        for name in REVIEWERS:
            raw = (self.out / folder.name / f"{name}.out").read_text()
            data = json.loads(raw)
            for answer in (*meta["defects"], meta["chosen_because"], str(FIXTURES), "meta.json"):
                self.assertNotIn(answer, raw)
            self.assertEqual(data["files"], [
                "packet/request.md", "worktree/plan.md", "worktree/schema.sql",
            ])
            cwd = Path(data["cwd"])
            paths.add(cwd)
            self.assertFalse(cwd.exists())
            self.assertIn(str(cwd), data["argv"])
            self.assertEqual(data["plan"], (folder / "plan.md").read_text())
            self.assertEqual(data["source"], (folder / "context/schema.sql").read_text())
            for text in (run.PROMPT, data["plan"], data["source"]):
                self.assertIn(text, data["packet"])
            packets.add(data["packet"])
            if name == "neon":
                self.assertEqual(data["stdin"], "")
                self.assertIn(str(cwd.parent / "packet/request.md"), data["argv"][2])
            else:
                self.assertEqual(data["stdin"], data["packet"])
        self.assertEqual(len(paths), 4)
        self.assertEqual(len(packets), 1)
        key = json.loads((self.out / "key.json").read_text())
        self.assertCountEqual(key.values(), REVIEWERS)
        for label, name in key.items():
            self.assertRegex(label, r"^plan-001/R[1-4]$")
            self.assertEqual((self.out / "blind" / f"{label}.out").read_bytes(),
                             (self.out / folder.name / f"{name}.out").read_bytes())
        sheet = self.out / "sheet.csv"
        with sheet.open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r["exit"] == "0" and r["caught"] == "" for r in rows))
        result = subprocess.check_output([
            sys.executable, str(ROOT / "evals/review/score.py"), str(sheet), "--json",
        ], text=True, timeout=60)
        self.assertNotIn("failed", json.loads(result))
        self.assertEqual(len(json.loads(result)["unscored"]), 4)

    def test_dry_run_prepares_and_cleans_all_calls_without_invoking_reviewers(self):
        self.fake.write_text('from pathlib import Path\nPath(__file__).with_suffix(".ran").touch()')
        self.checkouts = self.checkouts / "nested"
        output = self.evaluate("--dry-run").stdout
        self.assertIn("Model calls: 32", output)
        for name in REVIEWERS:
            self.assertEqual(output.count(f"/{name}:"), 8)
        self.assertEqual(output.count(" < "), 24)
        self.assertEqual(output.count("packet/request.md"), 32)
        self.assertIn("gemini-4-neon-high", output)
        self.assertIn("-s read-only", output)
        self.assertNotIn("meta.json", output)
        self.assertFalse(self.fake.with_suffix(".ran").exists())
        self.assertFalse(self.out.exists())
        self.assertFalse(self.checkouts.parent.exists())


if __name__ == "__main__":
    unittest.main()
