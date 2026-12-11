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
LEADS = {"opus", "astra"}
MODEL_FOR = {
    ("codex", "advanced"): "gpt-6.3-astra", ("codex", "standard"): "gpt-6.3-astra",
    ("codex", "light"): "gpt-6-luna",
    ("claude", "advanced"): "opus", ("claude", "standard"): "opus", ("claude", "light"): "haiku",
}
CLEANUP_BOUND = 3
sys.path.insert(0, str(ROOT / "evals/routing"))
import run as routing_run  # noqa: E402


def load_cases():
    return [json.loads(l) for l in CASES.read_text().splitlines()]


class CasesTest(unittest.TestCase):
    def test_cases(self):
        lines = CASES.read_text().splitlines()
        self.assertEqual(len(lines), 20)
        cases = [json.loads(l) for l in lines]
        self.assertEqual(len({c["id"] for c in cases}), 20)
        counts = {t: 0 for t in TIERS}
        for c in cases:
            cid = c["id"]
            t, l = c["expect"]["tier"], c["expect"]["lane"]
            self.assertIn(t, TIERS)
            self.assertIn(l, LANES)
            self.assertIn(c["lead"], LEADS)
            self.assertEqual(c["expect"]["model"], MODEL_FOR[(l, t)], cid)
            counts[t] += 1
            s = c["split"]
            for lane in LANES:
                self.assertIsInstance(s[lane], int)
                self.assertGreaterEqual(s[lane], 0)
            self.assertEqual(s["codex"] + s["claude"], 20, cid)
            self.assertTrue(c["job"] and c["why"])
            other = "claude" if l == "codex" else "codex"
            prior = c.get("prior")
            if prior:
                # retry: same lane, one tier up
                self.assertEqual(l, prior["lane"], cid)
                self.assertEqual(t, {"light": "standard", "standard": "advanced"}[prior["tier"]], cid)
            elif s[l] != s[other]:
                # the lane with fewer of the last 20 gets it, whatever the lead
                self.assertLess(s[l], s[other], cid)
            if s["codex"] == s["claude"]:
                self.assertEqual(c.get("tie_break"), l, cid)
            else:
                self.assertNotIn("tie_break", c, cid)
        for t in TIERS:
            self.assertGreaterEqual(counts[t], 5, t)
        adv = [c for c in cases if c["expect"]["tier"] == "advanced"]
        for lane in LANES:
            self.assertGreaterEqual(sum(c["expect"]["lane"] == lane for c in adv), 2, lane)
        # no lead-based exception: Claude takes Advanced work under an Astra lead too
        self.assertTrue(any(c["expect"]["lane"] == "claude" and c["lead"] == "astra" for c in adv))
        self.assertTrue(any(c["lead"] == "astra" for c in cases))
        self.assertTrue(any(c["lead"] == "opus" for c in cases))
        self.assertEqual({c["tie_break"] for c in cases if "tie_break" in c}, LANES)
        retry = [c for c in cases if c.get("prior")]
        self.assertEqual(len(retry), 2)
        for c in retry:
            # the retry lane has more, so ordinary balancing would pick the other lane
            lane = c["prior"]["lane"]
            other = "claude" if lane == "codex" else "codex"
            self.assertGreater(c["split"][lane], c["split"][other], c["id"])

    def test_cases_validate_in_runner(self):
        self.assertEqual(len(routing_run.validate_cases(CASES.read_text().splitlines())), 20)

    def test_routing_doc_sections(self):
        rules = routing_run.extract_sections((ROOT / "docs/routing.md").read_text())
        self.assertTrue(rules.startswith("### Model tiers"))
        self.assertIn("### Who builds", rules)
        for absent in ("### Roles", "### Dispatching", "### Diff review", "### Advisor", "### The lead"):
            self.assertNotIn(absent, rules)


class ExtractTest(unittest.TestCase):
    def test_section_ends_at_same_or_higher_heading(self):
        text = ("# Top\nintro\n## Group\n### Model tiers\ntiers body\n#### Detail\ndetail\n"
                "### Other\nother body\n## Who builds\nbuild body\n### Sub\nsub body\n# Next\nnext body\n")
        rules = routing_run.extract_sections(text)
        for want in ("tiers body", "detail", "build body", "sub body"):
            self.assertIn(want, rules)
        for unwanted in ("intro", "other body", "next body", "## Group"):
            self.assertNotIn(unwanted, rules)

    def test_fenced_heading_ignored(self):
        text = ("## Model tiers\ntiers body\n```\n# example\n## Who builds\n```\nafter fence\n"
                "~~~\n# tilde example\n~~~\nstill tiers\n## Who builds\nbuild body\n")
        rules = routing_run.extract_sections(text)
        for want in ("# example", "after fence", "# tilde example", "still tiers", "build body"):
            self.assertIn(want, rules)
        # the fenced "## Who builds" alone does not count as the section
        with self.assertRaises(routing_run.SetupError):
            routing_run.extract_sections("## Model tiers\nx\n```\n## Who builds\n```\n")

    def test_indented_heading_not_a_heading(self):
        text = "## Model tiers\ntiers body\n  # indented\nmore\n## Who builds\nbuild body\n"
        rules = routing_run.extract_sections(text)
        self.assertIn("  # indented\nmore", rules)
        with self.assertRaises(routing_run.SetupError):
            routing_run.extract_sections("## Model tiers\nx\n   ## Who builds\ny\n")

    def test_nested_required_section(self):
        text = "# Top\nintro\n## Model tiers\ntiers body\n### Who builds\nbuild body\n## Other\nother\n"
        rules = routing_run.extract_sections(text)
        self.assertIn("tiers body", rules)
        self.assertIn("build body", rules)
        self.assertNotIn("other", rules)
        self.assertNotIn("intro", rules)

    def test_missing_section_is_setup_error(self):
        for text in ("## Group\n### Model tiers\nx\n", "## Group\n### Who builds\nx\n", "nothing\n"):
            with self.assertRaises(routing_run.SetupError):
                routing_run.extract_sections(text)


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

    def case(self, cid="c1", tier="standard", lane="codex", model=None):
        return {"id": cid, "lead": "opus", "job": "a job", "split": {"codex": 10, "claude": 10},
                "expect": {"tier": tier, "lane": lane, "model": model or MODEL_FOR[(lane, tier)]},
                "tie_break": lane}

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


def ans(tier, lane, reason="ok", model=None):
    return json.dumps({"tier": tier, "lane": lane, "model": model or MODEL_FOR[(lane, tier)],
                       "reason": reason})


class RunnerTest(RunnerBase):
    def test_correct(self):
        out, rows = self.run_eval(self.fake("print(%r)" % ans("standard", "codex")), [self.case()])
        self.assertIn("Using fake command", out)
        self.assertIn("Will make 1 model calls", out)
        self.assertIn("tier agreement: 1/1", out)
        self.assertIn("lane agreement: 1/1", out)
        self.assertIn("model agreement: 1/1", out)
        self.assertIn("both: 1/1", out)
        self.assertIn("all three: 1/1", out)
        self.assertEqual(rows[0]["status"], "ok")
        self.assertEqual(rows[0]["got"], {"tier": "standard", "lane": "codex", "model": "gpt-6.3-astra"})

    def test_wrong_listed_model_is_model_disagreement(self):
        out, rows = self.run_eval(self.fake("print(%r)" % ans("standard", "codex", model="gpt-6-luna")),
                                  [self.case()])
        self.assertEqual(rows[0]["status"], "ok")
        self.assertIn("model agreement: 0/1", out)
        self.assertIn("both: 1/1", out)
        self.assertIn("all three: 0/1", out)
        self.assertIn("c1 expected standard/codex/gpt-6.3-astra got standard/codex/gpt-6-luna", out)

    def test_off_list_model_is_disagreement_not_invalid(self):
        for i, m in enumerate(("fable", "sonnet", "gpt-6.2-sol", "GPT-6.1-Terra")):
            out, rows = self.run_eval(self.fake("print(%r)" % ans("advanced", "claude", model=m)),
                                      [self.case("c%d" % i, "advanced", "claude")])
            self.assertEqual(rows[0]["status"], "ok", m)
            self.assertEqual(rows[0]["got"]["model"], m.lower())
            self.assertIn("invalid answers (ran, unusable answer): 0", out)
            self.assertIn("model agreement: 0/1", out)
            self.assertIn("both: 1/1", out)
            self.assertIn("all three: 0/1", out)
            __import__("shutil").rmtree(self.dir / "out")

    def test_model_case_and_space_insensitive(self):
        body = "print(%r)" % json.dumps({"tier": "light", "lane": "claude", "model": " Haiku ", "reason": "x"})
        out, _ = self.run_eval(self.fake(body), [self.case(tier="light", lane="claude")])
        self.assertIn("all three: 1/1", out)

    def test_missing_model_is_invalid(self):
        for m in (None, "", 3):
            obj = {"tier": "standard", "lane": "codex", "reason": "x"}
            if m is not None:
                obj["model"] = m
            out, rows = self.run_eval(self.fake("print(%r)" % json.dumps(obj)), [self.case()])
            self.assertEqual(rows[0]["status"], "invalid", m)
            self.assertIn("model", rows[0]["reason"])
            __import__("shutil").rmtree(self.dir / "out")

    def test_prose_before_json(self):
        out, _ = self.run_eval(self.fake("print('Thinking {about} it...')\nprint(%r)" % ans("standard", "codex")),
                               [self.case()])
        self.assertIn("both: 1/1", out)

    def test_multiline_json(self):
        body = ("print('''{\n  \"tier\": \"standard\",\n  \"lane\": \"codex\",\n"
                "  \"model\": \"gpt-6.3-astra\",\n  \"reason\": \"x\"\n}''')")
        out, _ = self.run_eval(self.fake(body), [self.case()])
        self.assertIn("both: 1/1", out)

    def test_trailing_invalid_object_is_invalid(self):
        body = "print(%r)\nprint(%r)" % (ans("standard", "codex"),
                                          '{"tier": "bogus", "lane": "codex", "model": "opus", "reason": "x"}')
        out, rows = self.run_eval(self.fake(body), [self.case()])
        self.assertIn("invalid answers (ran, unusable answer): 1", out)
        self.assertIn("both: 0/1", out)
        self.assertEqual(rows[0]["status"], "invalid")

    def test_invalid_enum(self):
        out, _ = self.run_eval(self.fake("print(%r)" % ans("expert", "codex", model="opus")), [self.case()])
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
        ) % (ctr, ctr, ctr, ans("standard", "claude", "tier only", model="gpt-6.3-astra"),
             ans("light", "codex", "lane only"))
        out, rows = self.run_eval(self.fake(body), cases)
        self.assertIn("completed calls: 3", out)
        self.assertIn("invalid answers (ran, unusable answer): 1", out)
        self.assertIn("failed calls (did not run to completion): 0", out)
        self.assertIn("tier agreement: 1/3", out)
        self.assertIn("lane agreement: 1/3", out)
        self.assertIn("model agreement: 1/3", out)
        self.assertIn("both: 0/3", out)
        self.assertIn("all three: 0/3", out)
        self.assertEqual([r["status"] for r in rows], ["ok", "ok", "invalid"])
        self.assertEqual(rows[0]["got"], {"tier": "standard", "lane": "claude", "model": "gpt-6.3-astra"})
        self.assertEqual(rows[1]["got"], {"tier": "light", "lane": "codex", "model": "gpt-6-luna"})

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
        self.assertNotIn("### Roles", p)
        self.assertNotIn("### Diff review", p)
        self.assertNotIn("### Advisor", p)
        self.assertIn("lead session is Opus", p)
        self.assertIn("which implementer gets this task", p)
        self.assertIn("after any plan has been approved", p)
        self.assertIn("not about the architect", p)
        self.assertIn('"model":"gpt-6.3-astra|gpt-6-luna|opus|haiku"', p)
        self.assertIn("last 5 worker-assigned tasks", p)
        self.assertIn("whole history", p)
        self.assertIn("retry", p)

    def test_truncated_object_without_colon(self):
        for tail in ('Final answer: {"tier"', '{"reason":"revised","lane"'):
            body = "print(%r)\nprint(%r)" % (ans("standard", "codex"), tail)
            out, rows = self.run_eval(self.fake(body), [self.case()])
            self.assertEqual(rows[0]["status"], "invalid", tail)
            self.assertIn("incomplete", rows[0]["reason"])
            __import__("shutil").rmtree(self.dir / "out")

    def test_truncated_object_any_key_order(self):
        body = "print(%r)\nprint(%r)" % (ans("standard", "codex"), '{"reason":"revised","model":"opus","tier":')
        out, rows = self.run_eval(self.fake(body), [self.case()])
        self.assertEqual(rows[0]["status"], "invalid")
        self.assertIn("incomplete", rows[0]["reason"])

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
        bad(lead="fable")
        bad(expect={"tier": "standard", "lane": "codex"})
        bad(expect={"tier": "standard", "lane": "codex", "model": "sonnet"})
        # model must follow tier and lane
        for tier, lane, model in (("standard", "codex", "gpt-6-luna"), ("advanced", "codex", "opus"),
                                  ("light", "codex", "gpt-6.3-astra"), ("standard", "claude", "haiku"),
                                  ("advanced", "claude", "gpt-6.3-astra"), ("light", "claude", "opus")):
            bad(expect={"tier": tier, "lane": lane, "model": model})
        # a retry must expect the next tier in the prior lane
        nt = dict(split={"codex": 9, "claude": 11})
        for prior, tier, lane in ((("claude", "light"), "advanced", "claude"),
                                  (("claude", "light"), "light", "claude"),
                                  (("codex", "standard"), "advanced", "claude"),
                                  (("codex", "light"), "standard", "claude")):
            c = self.case(tier=tier, lane=lane)
            c.update(prior={"lane": prior[0], "tier": prior[1]}, **nt)
            del c["tie_break"]
            self.run_eval(self.fake("print(1)"), [c], expect_code=1)

    def test_expected_lane_must_follow_rules(self):
        c = self.case(lane="codex")
        c["split"] = {"codex": 12, "claude": 8}
        del c["tie_break"]
        with self.assertRaises(routing_run.SetupError):
            routing_run.validate_cases([json.dumps(c)])
        self.run_eval(self.fake("print(1)"), [c], expect_code=1)
        c = self.case(lane="codex")
        c["tie_break"] = "claude"
        with self.assertRaises(routing_run.SetupError):
            routing_run.validate_cases([json.dumps(c)])
        # accepted: fewer wins, tie follows tie_break, retry stays in the prior lane even with more
        ok = [self.case("a", lane="claude"), dict(self.case("b", lane="claude"), split={"codex": 12, "claude": 8}),
              dict(self.case("c", tier="standard", lane="codex"), split={"codex": 12, "claude": 8},
                   prior={"lane": "codex", "tier": "light"})]
        for o in ok[1:]:
            del o["tie_break"]
        self.assertEqual(len(routing_run.validate_cases([json.dumps(o) for o in ok])), 3)

    def test_malformed_cases_are_setup_errors(self):
        lines = ['[1, 2]', '"text"', '3']
        base = self.case()
        variants = []
        for k, v in (("lead", ["opus"]), ("lead", {"a": 1}), ("job", 5), ("why", 3), ("tie_break", ["codex"]),
                     ("expect", {"tier": ["standard"], "lane": "codex", "model": "gpt-6.3-astra"}),
                     ("expect", {"tier": "standard", "lane": {"x": 1}, "model": "gpt-6.3-astra"}),
                     ("expect", {"tier": "standard", "lane": "codex", "model": ["opus"]}),
                     ("expect", "standard"), ("prior", {"lane": ["codex"], "tier": "light"}),
                     ("prior", "light"), ("split", {"codex": "10", "claude": 10}), ("id", 7)):
            c = json.loads(json.dumps(base))
            c[k] = v
            variants.append(json.dumps(c))
        for raw in lines + variants:
            with self.assertRaises(routing_run.SetupError, msg=raw):
                routing_run.validate_cases([raw])
        p = self.dir / "bad.jsonl"
        p.write_text('[1, 2]\n')
        r = subprocess.run([sys.executable, str(RUN), "--model", "luna", "--cases", str(p),
                            "--out", str(self.dir / "o")], capture_output=True, text=True,
                           env=dict(os.environ, ROUTING_EVAL_FAKE=str(self.fake("print(1)"))))
        self.assertEqual(r.returncode, 1)
        self.assertIn("setup error", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_astra_lead_and_claude_advanced_retry_accepted(self):
        rec = self.dir / "prompt.txt"
        c = self.case(tier="advanced", lane="claude")
        c.update(lead="astra", prior={"lane": "claude", "tier": "standard"}, split={"codex": 9, "claude": 11})
        del c["tie_break"]
        body = "open(%r, 'w').write(sys.argv[1])\nprint(%r)" % (str(rec), ans("advanced", "claude"))
        out, _ = self.run_eval(self.fake(body), [c])
        self.assertIn("all three: 1/1", out)
        self.assertIn("lead session is Astra", rec.read_text())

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
