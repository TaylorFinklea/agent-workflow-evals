import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/routing/cases.jsonl"
RUN = ROOT / "evals/routing/run.py"
TIERS = {"advanced", "standard", "light"}
LANES = {"codex", "claude"}
CLEANUP_BOUND = 3


def load_cases():
    return [json.loads(l) for l in CASES.read_text().splitlines()]


class CasesTest(unittest.TestCase):
    def test_cases(self):
        lines = CASES.read_text().splitlines()
        self.assertEqual(len(lines), 20)
        cases = [json.loads(l) for l in lines]
        self.assertEqual(len({c["id"] for c in cases}), 20)
        counts = {t: 0 for t in TIERS}
        short = 0
        for c in cases:
            cid = c["id"]
            t, l = c["expect"]["tier"], c["expect"]["lane"]
            self.assertIn(t, TIERS)
            self.assertIn(l, LANES)
            self.assertIn(c["lead"], {"fable", "opus"})
            counts[t] += 1
            s = c["split"]
            for lane in LANES:
                self.assertIsInstance(s[lane], int)
                self.assertGreaterEqual(s[lane], 0)
            total = s["codex"] + s["claude"]
            self.assertLessEqual(total, 20)
            short += total < 20
            self.assertTrue(c["job"] and c["why"])
            other = "claude" if l == "codex" else "codex"
            prior = c.get("prior")
            if prior:
                # retry: same lane, one tier up
                self.assertEqual(l, prior["lane"], cid)
                self.assertEqual(t, {"light": "standard", "standard": "advanced"}[prior["tier"]], cid)
            elif t == "advanced" and c["lead"] != "fable":
                # Claude has no eligible Advanced model unless the lead is Fable
                self.assertEqual(l, "codex", cid)
            else:
                self.assertLess(s[l], 12, cid)
                if s[l] != s[other]:
                    self.assertLess(s[l], s[other], cid)
            if s["codex"] == s["claude"]:
                self.assertEqual(c.get("tie_break"), l, cid)
            else:
                self.assertNotIn("tie_break", c, cid)
        self.assertLessEqual(short, 2)
        for t in TIERS:
            self.assertGreaterEqual(counts[t], 5, t)
        adv = [c for c in cases if c["expect"]["tier"] == "advanced"]
        self.assertTrue(any(c["expect"]["lane"] == "claude" and c["lead"] == "fable" for c in adv))
        self.assertTrue(any(c["expect"]["lane"] == "codex" and c["lead"] == "opus" and
                            c["split"]["claude"] < c["split"]["codex"] for c in adv))
        retry = [c for c in cases if c.get("prior")]
        self.assertTrue(any(c["split"][c["prior"]["lane"]] >
                            c["split"]["claude" if c["prior"]["lane"] == "codex" else "codex"] for c in retry))


class RunnerBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def write_cases(self, cases):
        p = self.dir / "cases.jsonl"
        p.write_text("".join(json.dumps(c) + "\n" for c in cases))
        return p

    def case(self, cid="c1", tier="standard", lane="codex"):
        return {"id": cid, "lead": "fable", "job": "a job", "split": {"codex": 10, "claude": 10},
                "expect": {"tier": tier, "lane": lane}, "tie_break": "codex"}

    def fake(self, body):
        self.n += 1
        p = self.dir / ("fake%d.py" % self.n)
        p.write_text("#!%s\nimport sys, os, time\n%s\n" % (sys.executable, body))
        p.chmod(0o755)
        return p

    def run_eval(self, fake, cases, timeout="5", expect_code=0, extra=()):
        out = self.dir / "out"
        env = dict(os.environ)
        if fake is not None:
            env["ROUTING_EVAL_FAKE"] = str(fake)
        r = subprocess.run(
            [sys.executable, str(RUN), "--model", "luna", "--cases", str(self.write_cases(cases)),
             "--out", str(out), "--timeout", timeout, *extra],
            capture_output=True, text=True, env=env, timeout=90)
        self.assertEqual(r.returncode, expect_code, r.stdout + r.stderr)
        rows = []
        if (out / "results.jsonl").exists():
            rows = [json.loads(l) for l in (out / "results.jsonl").read_text().splitlines()]
        return r.stdout, rows


def ans(tier, lane, reason="ok"):
    return json.dumps({"tier": tier, "lane": lane, "reason": reason})


class RunnerTest(RunnerBase):
    def test_correct(self):
        out, rows = self.run_eval(self.fake("print(%r)" % ans("standard", "codex")), [self.case()])
        self.assertIn("Using fake command", out)
        self.assertIn("Will make 1 model calls", out)
        self.assertIn("tier agreement: 1/1", out)
        self.assertIn("lane agreement: 1/1", out)
        self.assertIn("both: 1/1", out)
        self.assertEqual(rows[0]["status"], "ok")

    def test_prose_before_json(self):
        out, _ = self.run_eval(self.fake("print('Thinking {about} it...')\nprint(%r)" % ans("standard", "codex")),
                               [self.case()])
        self.assertIn("both: 1/1", out)

    def test_multiline_json(self):
        body = "print('''{\n  \"tier\": \"standard\",\n  \"lane\": \"codex\",\n  \"reason\": \"x\"\n}''')"
        out, _ = self.run_eval(self.fake(body), [self.case()])
        self.assertIn("both: 1/1", out)

    def test_trailing_invalid_object_is_invalid(self):
        body = "print(%r)\nprint(%r)" % (ans("standard", "codex"), '{"tier": "bogus", "lane": "codex", "reason": "x"}')
        out, rows = self.run_eval(self.fake(body), [self.case()])
        self.assertIn("invalid answers (ran, unusable answer): 1", out)
        self.assertIn("both: 0/1", out)
        self.assertEqual(rows[0]["status"], "invalid")

    def test_invalid_enum(self):
        out, _ = self.run_eval(self.fake("print(%r)" % ans("expert", "codex")), [self.case()])
        self.assertIn("invalid answers (ran, unusable answer): 1", out)

    def test_garbage_is_invalid_not_failed(self):
        out, _ = self.run_eval(self.fake("print('no json here')"), [self.case()])
        self.assertIn("invalid answers (ran, unusable answer): 1", out)
        self.assertIn("failed calls (did not run to completion): 0", out)

    def test_mixed_batch(self):
        cases = [self.case("a", "standard", "codex"), self.case("b", "standard", "codex"),
                 self.case("c", "standard", "codex")]
        ctr = str(self.dir / "ctr")
        body = (
            "n = int(open(%r).read()) if os.path.exists(%r) else 0\n"
            "open(%r, 'w').write(str(n + 1))\n"
            "print([%r, %r, 'garbage'][n])\n"
        ) % (ctr, ctr, ctr, ans("standard", "claude", "tier only"), ans("light", "codex", "lane only"))
        out, rows = self.run_eval(self.fake(body), cases)
        self.assertIn("completed calls: 3", out)
        self.assertIn("invalid answers (ran, unusable answer): 1", out)
        self.assertIn("failed calls (did not run to completion): 0", out)
        self.assertIn("tier agreement: 1/3", out)
        self.assertIn("lane agreement: 1/3", out)
        self.assertIn("both: 0/3", out)
        self.assertEqual([r["status"] for r in rows], ["ok", "ok", "invalid"])
        self.assertEqual(rows[0]["got"], {"tier": "standard", "lane": "claude"})
        self.assertEqual(rows[1]["got"], {"tier": "light", "lane": "codex"})

    def test_nonzero_exit_is_failed(self):
        out, rows = self.run_eval(self.fake("print(%r)\nsys.exit(3)" % ans("standard", "codex")),
                                  [self.case(), self.case("c2")], expect_code=1)
        self.assertIn("failed calls (did not run to completion): 2", out)
        self.assertIn("exit code 3", out)
        self.assertEqual({r["status"] for r in rows}, {"failed"})

    def test_missing_executable_is_failed(self):
        out, _ = self.run_eval(self.dir / "does-not-exist", [self.case()], expect_code=1)
        self.assertIn("failed calls (did not run to completion): 1", out)

    def test_timeout(self):
        out, rows = self.run_eval(self.fake("time.sleep(30)"), [self.case()], timeout="1", expect_code=1)
        self.assertIn("timeout", out)
        self.assertEqual(rows[0]["status"], "failed")

    def test_descendant_holding_pipe(self):
        body = (
            "import subprocess\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'], start_new_session=True)\n"
            "time.sleep(30)\n"
        )
        t = time.time()
        out, rows = self.run_eval(self.fake(body), [self.case()], timeout="1", expect_code=1)
        elapsed = time.time() - t
        self.assertLess(elapsed, 1 + CLEANUP_BOUND + 3)
        self.assertEqual(rows[0]["status"], "failed")

    def test_non_utf8_does_not_stop_later_cases(self):
        body = "sys.stdout.buffer.write(b'\\xff\\xfe junk\\n')\nprint(%r)" % ans("standard", "codex")
        out, rows = self.run_eval(self.fake(body), [self.case(), self.case("c2")])
        self.assertIn("both: 2/2", out)
        self.assertEqual(len(rows), 2)

    def test_command_cwd_is_empty_and_not_repo(self):
        rec = self.dir / "rec.json"
        body = (
            "import json\n"
            "json.dump({'cwd': os.getcwd(), 'ls': os.listdir('.')}, open(%r, 'w'))\n"
            "print(%r)\n"
        ) % (str(rec), ans("standard", "codex"))
        self.run_eval(self.fake(body), [self.case()])
        info = json.loads(rec.read_text())
        self.assertEqual(info["ls"], [])
        self.assertNotEqual(os.path.realpath(info["cwd"]), os.path.realpath(ROOT))
        self.assertFalse(os.path.exists(info["cwd"]))

    def test_unsafe_and_duplicate_ids(self):
        for bad in ("../x", "A b", ""):
            c = self.case()
            c["id"] = bad
            self.run_eval(self.fake("print(1)"), [c], expect_code=1)
        self.run_eval(self.fake("print(1)"), [self.case("dup"), self.case("dup")], expect_code=1)

    def test_prompt_contents(self):
        rec = self.dir / "prompt.txt"
        body = "open(%r, 'w').write(sys.argv[1])\nprint(%r)" % (str(rec), ans("standard", "codex"))
        c = self.case()
        c["prior"] = {"lane": "codex", "tier": "light"}
        c["split"] = {"codex": 3, "claude": 2}
        del c["tie_break"]
        self.run_eval(self.fake(body), [c])
        p = rec.read_text()
        self.assertIn("Model tiers", p)
        self.assertIn("Who builds", p)
        self.assertNotIn("Not adopted", p)
        self.assertNotIn("Review (amendments)", p)
        self.assertIn("lead session is Fable", p)
        self.assertIn("last 5 worker-assigned tasks", p)
        self.assertIn("whole history", p)
        self.assertIn("retry", p)

    def test_truncated_object_after_valid_answer(self):
        body = "print(%r)\nprint('Final answer: {\"tier\":')" % ans("standard", "codex")
        out, rows = self.run_eval(self.fake(body), [self.case()])
        self.assertEqual(rows[0]["status"], "invalid")
        self.assertIn("invalid answers (ran, unusable answer): 1", out)

    def test_out_must_be_empty(self):
        o = self.dir / "out"
        o.mkdir()
        (o / "x").write_text("x")
        r = subprocess.run([sys.executable, str(RUN), "--model", "luna", "--cases",
                            str(self.write_cases([self.case()])), "--out", str(o)],
                           capture_output=True, text=True,
                           env=dict(os.environ, ROUTING_EVAL_FAKE=str(self.fake("print(1)"))))
        self.assertEqual(r.returncode, 1)

    def test_extra_expect_keys_ignored(self):
        c = self.case()
        c["expect"]["note"] = "extra"
        out, _ = self.run_eval(self.fake("print(%r)" % ans("standard", "codex")), [c])
        self.assertIn("both: 1/1", out)

    def test_bad_limit(self):
        for v in ("-1", "0", "x"):
            r = subprocess.run([sys.executable, str(RUN), "--model", "luna", "--limit", v,
                                "--cases", str(self.write_cases([self.case()])),
                                "--out", str(self.dir / ("o" + v))], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, v)
            self.assertNotEqual(r.returncode, 130)

    def test_case_validation_rejections(self):
        def bad(**kw):
            c = self.case()
            c.update(kw)
            self.run_eval(self.fake("print(1)"), [c], expect_code=1)
            self.dir.joinpath("out").exists() and __import__("shutil").rmtree(self.dir / "out")
        bad(split={"codex": 15, "claude": 10}, tie_break="codex")
        bad(split={"codex": 9, "claude": 10}, tie_break="codex")  # tie_break on non-tie
        c = self.case(); del c["tie_break"]
        self.run_eval(self.fake("print(1)"), [c], expect_code=1)
        bad(prior={"lane": "codex", "tier": "advanced"})
        bad(lead="opus", prior={"lane": "claude", "tier": "standard"},
            split={"codex": 9, "claude": 10}, expect={"tier": "advanced", "lane": "claude"})

    def test_stderr_saved(self):
        body = "sys.stderr.write('warn-text')\nprint(%r)" % ans("standard", "codex")
        self.run_eval(self.fake(body), [self.case()])
        raw = (self.dir / "out" / "c1.txt").read_text()
        self.assertIn("warn-text", raw)
        self.assertIn("=== stderr ===", raw)

    def test_prompt_has_only_rules_sentence_and_note(self):
        rec = self.dir / "p.txt"
        body = "open(%r, 'w').write(sys.argv[1])\nprint(%r)" % (str(rec), ans("standard", "codex"))
        out, _ = self.run_eval(self.fake(body), [self.case()])
        self.assertTrue(rec.read_text().startswith("These are the only routing rules"))
        self.assertIn("globally installed agent instructions", out)

    def test_unknown_model(self):
        r = subprocess.run([sys.executable, str(RUN), "--model", "nope", "--cases",
                            str(self.write_cases([self.case()])), "--out", str(self.dir / "o")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
