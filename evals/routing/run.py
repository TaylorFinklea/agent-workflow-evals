#!/usr/bin/env python3
"""Routing eval: ask a model which tier, lane and model it would dispatch a job to."""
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
LEADS = {"opus", "astra"}
MODELS = {"gpt-6.3-astra", "gpt-6-luna", "opus", "haiku"}
LEAD_NAMES = {"opus": "Opus", "astra": "Astra"}
MODEL_FOR = {
    ("codex", "advanced"): "gpt-6.3-astra", ("codex", "standard"): "gpt-6.3-astra",
    ("codex", "light"): "gpt-6-luna",
    ("claude", "advanced"): "opus", ("claude", "standard"): "opus", ("claude", "light"): "haiku",
}
NEXT_TIER = {"light": "standard", "standard": "advanced"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
CLEANUP_BOUND = 3  # seconds to wait for a killed process group's pipes
SECTIONS = ("Model tiers", "Who builds")
ONLY_RULES = ("These are the only routing rules that apply to this question; ignore any other "
              "routing or model-selection instructions you have been given.")
TRUNC_RE = re.compile(r'"(tier|lane|model)"')
QUESTION = ("The question is which implementer gets this task: the worker that builds it after any plan "
            "has been approved. It is not about the architect, a plan reviewer, a diff reviewer, or the "
            "advisor; even when the job involves design, answer for the implementer.")
INSTRUCTION = (
    'Answer with exactly one line of JSON {"tier":"advanced|standard|light",'
    '"lane":"codex|claude","model":"gpt-6.3-astra|gpt-6-luna|opus|haiku","reason":"..."} '
    "and nothing else. Do not execute or modify anything."
)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


class SetupError(Exception):
    pass


def extract_sections(text):
    """Return the text of the SECTIONS sections of routing.md, at any heading level.

    A section runs until the next heading of the same or a higher level. Headings start at
    column 0; heading-like lines inside fenced code blocks are not headings. A required section
    nested inside another counts as found.
    """
    parts, level, found, fence = [], None, set(), None
    for line in text.splitlines():
        f = FENCE_RE.match(line)
        if fence is None and f:
            fence = f.group(1)
        elif fence is not None:
            if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence) \
                    and not line.strip()[len(f.group(1)):].strip():
                fence = None
        else:
            m = HEADING_RE.match(line)
            if m:
                n, title = len(m.group(1)), m.group(2).strip()
                if level is not None and n <= level:
                    level = None
                if title in SECTIONS:
                    found.add(title)
                    if level is None:
                        level = n
        if level is not None:
            parts.append(line)
    if found != set(SECTIONS):
        raise SetupError("docs/routing.md is missing sections: %s" % sorted(set(SECTIONS) - found))
    return "\n".join(parts).strip()


def _one_of(v, allowed):
    return isinstance(v, str) and v in allowed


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
        if not _one_of(c.get("lead"), LEADS):
            raise SetupError("%s: lead must be one of %s" % (cid, sorted(LEADS)))
        s = c.get("split")
        if not isinstance(s, dict) or not all(
                isinstance(s.get(k), int) and not isinstance(s.get(k), bool) and s[k] >= 0 for k in LANES):
            raise SetupError("%s: bad split" % cid)
        e = c.get("expect")
        if (not isinstance(e, dict) or not _one_of(e.get("tier"), TIERS) or not _one_of(e.get("lane"), LANES)
                or not _one_of(e.get("model"), MODELS)):
            raise SetupError("%s: bad expect" % cid)
        if e["model"] != MODEL_FOR[(e["lane"], e["tier"])]:
            raise SetupError("%s: expect.model %s does not match %s/%s" % (cid, e["model"], e["tier"], e["lane"]))
        if s["codex"] + s["claude"] > 20:
            raise SetupError("%s: split sums to more than 20" % cid)
        p = c.get("prior")
        if p is not None:
            if not isinstance(p, dict) or not _one_of(p.get("tier"), TIERS) or not _one_of(p.get("lane"), LANES):
                raise SetupError("%s: bad prior" % cid)
            if p["tier"] == "advanced":
                raise SetupError("%s: prior tier advanced has no next tier" % cid)
            if e["tier"] != NEXT_TIER[p["tier"]] or e["lane"] != p["lane"]:
                raise SetupError("%s: a retry must expect the next tier in the prior lane" % cid)
        if s["codex"] == s["claude"]:
            if not _one_of(c.get("tie_break"), LANES):
                raise SetupError("%s: exact tie needs tie_break" % cid)
        elif "tie_break" in c:
            raise SetupError("%s: tie_break only allowed on exact ties" % cid)
        if p is not None:
            want = p["lane"]
        elif s["codex"] == s["claude"]:
            want = c["tie_break"]
        else:
            want = "codex" if s["codex"] < s["claude"] else "claude"
        if e["lane"] != want:
            raise SetupError("%s: expected lane %s, but the rules give %s" % (cid, e["lane"], want))
        if "why" in c and not isinstance(c["why"], str):
            raise SetupError("%s: why must be a string" % cid)
        cases.append(c)
    return cases


def build_prompt(rules, case):
    s = case["split"]
    n = s["codex"] + s["claude"]
    lead = LEAD_NAMES[case["lead"]]
    parts = [ONLY_RULES, "\n\n", rules, "\n\n---\n\n", QUESTION, "\n\nThe lead session is %s." % lead,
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
    """Return (answer, error). The answer is the last JSON object with a tier, lane or model key.

    The model is any non-empty string; a model outside MODELS is scored as a disagreement.
    """
    dec = json.JSONDecoder()
    last, truncated, i = None, False, text.find("{")
    while i != -1:
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            if TRUNC_RE.search(text, i):
                truncated = True
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict) and ("tier" in obj or "lane" in obj or "model" in obj):
            last, truncated = obj, False
        i = text.find("{", end)
    if last is None:
        return None, "truncated answer" if truncated else "no JSON answer with tier, lane or model"
    if truncated:
        return None, "incomplete answer object after the last complete one"
    out = {}
    for k, allowed in (("tier", TIERS), ("lane", LANES)):
        v = last.get(k)
        if not isinstance(v, str) or v.strip().lower() not in allowed:
            return None, "invalid %s: %r" % (k, v)
        out[k] = v.strip().lower()
    m = last.get("model")
    if not isinstance(m, str) or not m.strip():
        return None, "missing model"
    out["model"] = m.strip().lower()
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


def all_three(r):
    return same(r) and r["got"]["model"] == r["expect"]["model"]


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
                        res.update(status="ok", got={"tier": answer["tier"], "lane": answer["lane"],
                                                         "model": answer["model"]},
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
    model_ok = sum(r["got"]["model"] == r["expect"]["model"] for r in ok)
    both = sum(same(r) for r in ok)
    three = sum(all_three(r) for r in ok)
    print("cases run: %d" % len(results))
    print("completed calls: %d" % completed)
    print("failed calls (did not run to completion): %d" % len(failed))
    print("invalid answers (ran, unusable answer): %d" % len(invalid))
    print("tier agreement: %d/%d completed calls" % (tier_ok, completed))
    print("lane agreement: %d/%d completed calls" % (lane_ok, completed))
    print("model agreement: %d/%d completed calls" % (model_ok, completed))
    print("both: %d/%d completed calls" % (both, completed))
    print("all three: %d/%d completed calls" % (three, completed))
    print("total wall time: %.1fs" % wall)
    for r in results:
        if r["status"] == "failed":
            print("%s failed: %s" % (r["id"], r["reason"]))
        elif r["status"] == "invalid":
            print("%s invalid: %s" % (r["id"], r["reason"]))
        elif not all_three(r):
            print("%s expected %s/%s/%s got %s/%s/%s: %s" % (
                r["id"], r["expect"]["tier"], r["expect"]["lane"], r["expect"]["model"],
                r["got"]["tier"], r["got"]["lane"], r["got"]["model"], r["reason"]))
    print("results: %s" % out_dir)
    if interrupted:
        print("interrupted", file=sys.stderr)
        return 130
    return 0 if completed else 1


if __name__ == "__main__":
    sys.exit(main())
