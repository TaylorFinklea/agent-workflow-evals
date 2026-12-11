#!/usr/bin/env python3
"""Routing eval: ask a model which tier and lane it would dispatch a job to."""
import argparse
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TIERS = {"advanced", "standard", "light"}
LANES = {"codex", "claude"}
LEADS = {"fable", "opus"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
CLEANUP_BOUND = 3  # seconds to wait for a killed process group's pipes
SECTIONS = ("Model tiers", "Who builds")
ONLY_RULES = ("These are the only routing rules that apply to this question; ignore any other "
              "routing or model-selection instructions you have been given.")
TRUNC_RE = re.compile(r'\{\s*"(tier|lane)"')
INSTRUCTION = (
    'Answer with exactly one line of JSON {"tier":"advanced|standard|light",'
    '"lane":"codex|claude","reason":"..."} and nothing else. '
    "Do not execute or modify anything."
)


class SetupError(Exception):
    pass


def extract_sections(text):
    """Return the text of the SECTIONS "## " sections of routing.md."""
    parts, current = [], None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip() if line[3:].strip() in SECTIONS else None
        if current:
            parts.append(line)
    found = {l[3:].strip() for l in parts if l.startswith("## ")}
    if found != set(SECTIONS):
        raise SetupError("docs/routing.md is missing sections: %s" % sorted(set(SECTIONS) - found))
    return "\n".join(parts).strip()


def validate_cases(raw_lines):
    cases, seen = [], set()
    for n, line in enumerate(raw_lines, 1):
        try:
            c = json.loads(line)
        except ValueError as e:
            raise SetupError("cases line %d: %s" % (n, e))
        if not isinstance(c, dict):
            raise SetupError("cases line %d: not an object" % n)
        cid = c.get("id")
        if not isinstance(cid, str) or not ID_RE.match(cid):
            raise SetupError("cases line %d: unsafe id %r" % (n, cid))
        if cid in seen:
            raise SetupError("duplicate case id %s" % cid)
        seen.add(cid)
        if not isinstance(c.get("job"), str) or not c["job"]:
            raise SetupError("%s: missing job" % cid)
        if c.get("lead") not in LEADS:
            raise SetupError("%s: lead must be one of %s" % (cid, sorted(LEADS)))
        s = c.get("split")
        if not isinstance(s, dict) or not all(
                isinstance(s.get(k), int) and not isinstance(s.get(k), bool) and s[k] >= 0 for k in LANES):
            raise SetupError("%s: bad split" % cid)
        e = c.get("expect")
        if not isinstance(e, dict) or e.get("tier") not in TIERS or e.get("lane") not in LANES:
            raise SetupError("%s: bad expect" % cid)
        if s["codex"] + s["claude"] > 20:
            raise SetupError("%s: split sums to more than 20" % cid)
        p = c.get("prior")
        if p is not None:
            if not isinstance(p, dict) or p.get("tier") not in TIERS or p.get("lane") not in LANES:
                raise SetupError("%s: bad prior" % cid)
            if p["tier"] == "advanced":
                raise SetupError("%s: prior tier advanced has no next tier" % cid)
            if p["tier"] == "standard" and p["lane"] == "claude" and c["lead"] != "fable":
                raise SetupError("%s: no eligible Advanced model in the claude lane under this lead" % cid)
        if s["codex"] == s["claude"]:
            if c.get("tie_break") not in LANES:
                raise SetupError("%s: exact tie needs tie_break" % cid)
        elif "tie_break" in c:
            raise SetupError("%s: tie_break only allowed on exact ties" % cid)
        cases.append(c)
    return cases


def build_prompt(rules, case):
    s = case["split"]
    n = s["codex"] + s["claude"]
    lead = case["lead"].capitalize()
    parts = [ONLY_RULES, "\n\n", rules, "\n\n---\n\nThe lead session is %s." % lead,
             "\n\nJob:\n" + case["job"],
             "\n\nOf the last %d worker-assigned tasks (%d = codex + claude), codex has %d and claude has %d."
             % (n, n, s["codex"], s["claude"])]
    if n < 20:
        parts.append(" Fewer than 20 tasks exist, so this is the whole history.")
    prior = case.get("prior")
    if prior:
        parts.append("\n\nThis job is a retry: its first attempt ran in the %s lane at the %s tier and failed."
                     % (prior["lane"], prior["tier"]))
    parts.append("\n\n" + INSTRUCTION + "\n")
    return "".join(parts)


def parse_answer(text):
    """Return (answer, error). The answer is the last JSON object with a tier or lane key."""
    dec = json.JSONDecoder()
    last, truncated, i = None, False, text.find("{")
    while i != -1:
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            if TRUNC_RE.match(text, i):
                truncated = True
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict) and ("tier" in obj or "lane" in obj):
            last, truncated = obj, False
        i = text.find("{", end)
    if last is None:
        return None, "truncated answer" if truncated else "no JSON answer with tier or lane"
    if truncated:
        return None, "incomplete answer object after the last complete one"
    out = {}
    for k, allowed in (("tier", TIERS), ("lane", LANES)):
        v = last.get(k)
        if not isinstance(v, str) or v.strip().lower() not in allowed:
            return None, "invalid %s: %r" % (k, v)
        out[k] = v.strip().lower()
    r = last.get("reason")
    if not isinstance(r, str) or not r.strip():
        return None, "missing reason"
    out["reason"] = r.strip()
    return out, None


def _kill(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass


def run_command(argv, timeout, cwd):
    """Run argv without a shell in cwd. Returns (stdout, stderr, error or None)."""
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.DEVNULL, cwd=cwd, start_new_session=True)
    except OSError as e:
        return "", "", "cannot start command: %s" % e
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as e:
        _kill(p)
        out, err = e.output or b"", e.stderr or b""
        try:
            out, err = p.communicate(timeout=CLEANUP_BOUND)
        except subprocess.TimeoutExpired as e2:
            out, err = e2.output or out, e2.stderr or err
        for f in (p.stdout, p.stderr):
            try:
                f.close()
            except OSError:
                pass
        try:
            p.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        return ((out or b"").decode("utf-8", "replace"), (err or b"").decode("utf-8", "replace"),
                "timeout after %ss" % timeout)
    except BaseException:
        _kill(p)
        raise
    text, etext = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    if p.returncode != 0:
        return text, etext, "exit code %d: %s" % (p.returncode, etext.strip()[:200])
    return text, etext, None


def same(r):
    return r["got"]["tier"] == r["expect"]["tier"] and r["got"]["lane"] == r["expect"]["lane"]


def positive_int(v):
    n = int(v)
    if n < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--cases", default=str(ROOT / "evals/routing/cases.jsonl"))
    ap.add_argument("--out")
    ap.add_argument("--limit", type=positive_int)
    ap.add_argument("--timeout", type=float, default=180)
    a = ap.parse_args(argv)

    try:
        try:
            config = json.loads((ROOT / "config.json").read_text())
            template = config["commands"]["ask"][a.model]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise SetupError("config: %r" % e)
        if not isinstance(template, list) or not template or not all(isinstance(t, str) for t in template):
            raise SetupError("command template for %s must be a list of strings" % a.model)
        try:
            rules = extract_sections((ROOT / "docs/routing.md").read_text())
            raw = [l for l in Path(a.cases).read_text().splitlines() if l.strip()]
        except OSError as e:
            raise SetupError(str(e))
        cases = validate_cases(raw)
        if a.limit is not None:
            cases = cases[:a.limit]
        if not cases:
            raise SetupError("no cases")
        if a.out:
            out_dir = Path(a.out)
            if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
                raise SetupError("--out %s exists and is not an empty directory" % out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
        else:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            out_dir = ROOT / "runs/routing" / ("%s-%s-%s" % (stamp, a.model, secrets.token_hex(3)))
            out_dir.parent.mkdir(parents=True, exist_ok=True)
            out_dir.mkdir()
    except SetupError as e:
        print("setup error: %s" % e, file=sys.stderr)
        return 1
    except OSError as e:
        print("setup error: %s" % e, file=sys.stderr)
        return 1

    fake = os.environ.get("ROUTING_EVAL_FAKE")
    if fake:
        print("Using fake command %s instead of the configured model %s" % (fake, a.model))
    print("Note: globally installed agent instructions are still visible to the model and may influence answers.")
    print("Will make %d model calls (model: %s)" % (len(cases), a.model))
    start = time.time()
    results = []
    interrupted = False
    with open(out_dir / "results.jsonl", "w") as rf:
        try:
            for case in cases:
                prompt = build_prompt(rules, case)
                tmp = tempfile.mkdtemp(prefix="routing-eval-")
                try:
                    if fake:
                        cmd = [fake, prompt]
                    else:
                        cmd = [t.replace("{prompt}", prompt).replace("{cwd}", tmp) for t in template]
                    stdout, stderr, err = run_command(cmd, a.timeout, tmp)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                (out_dir / (case["id"] + ".txt")).write_text(
                    "=== stdout ===\n" + stdout + "\n=== stderr ===\n" + stderr
                    + ("\n[error] %s\n" % err if err else ""))
                res = {"id": case["id"], "expect": case["expect"]}
                if err is not None:
                    res.update(status="failed", reason=err)
                else:
                    answer, perr = parse_answer(stdout)
                    if answer is None:
                        res.update(status="invalid", reason=perr)
                    else:
                        res.update(status="ok", got={"tier": answer["tier"], "lane": answer["lane"]},
                                   reason=answer["reason"])
                results.append(res)
                rf.write(json.dumps(res) + "\n")
                rf.flush()
        except KeyboardInterrupt:
            interrupted = True
    wall = time.time() - start

    ok = [r for r in results if r["status"] == "ok"]
    failed = [r for r in results if r["status"] == "failed"]
    invalid = [r for r in results if r["status"] == "invalid"]
    completed = len(ok) + len(invalid)
    tier_ok = sum(r["got"]["tier"] == r["expect"]["tier"] for r in ok)
    lane_ok = sum(r["got"]["lane"] == r["expect"]["lane"] for r in ok)
    both = sum(same(r) for r in ok)
    print("cases run: %d" % len(results))
    print("completed calls: %d" % completed)
    print("failed calls (did not run to completion): %d" % len(failed))
    print("invalid answers (ran, unusable answer): %d" % len(invalid))
    print("tier agreement: %d/%d completed calls" % (tier_ok, completed))
    print("lane agreement: %d/%d completed calls" % (lane_ok, completed))
    print("both: %d/%d completed calls" % (both, completed))
    print("total wall time: %.1fs" % wall)
    for r in results:
        if r["status"] == "failed":
            print("%s failed: %s" % (r["id"], r["reason"]))
        elif r["status"] == "invalid":
            print("%s invalid: %s" % (r["id"], r["reason"]))
        elif not same(r):
            print("%s expected %s/%s got %s/%s: %s" % (
                r["id"], r["expect"]["tier"], r["expect"]["lane"],
                r["got"]["tier"], r["got"]["lane"], r["reason"]))
    print("results: %s" % out_dir)
    if interrupted:
        print("interrupted", file=sys.stderr)
        return 130
    return 0 if completed else 1


if __name__ == "__main__":
    sys.exit(main())
