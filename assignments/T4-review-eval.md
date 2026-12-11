Claude Code dispatch: task T4-review-eval (tier: standard, lane: codex)

Repository: agent-workflow-evals. You are in a dedicated git worktree. Implement this one task, run the checks, leave everything UNCOMMITTED, and report. Do not plan other work, do not touch files outside `evals/review/`, `tests/test_review_eval.py`, and the `commands.review` key of `config.json`; do not commit or push; do not run any real model command (tests use fakes).

## Goal

A "review eval": each reviewer model independently reviews the same diff that contains a known defect (or is clean), and a person scores the outputs. Version 1 has NO model judge: scoring is by hand on a generated sheet, and a script summarizes the sheet.

## Fixture format: `evals/review/fixtures/<id>/`

- `meta.json`: `{"id":"hd-001","repo_url":"https://github.com/...","repo_name":"harness-deck","introducing_commit":"<sha>","fixing_commit":"<sha>","clean":false,"security_sensitive":false,"defects":["<one sentence each>"],"chosen_because":"<one sentence>"}`. For a clean fixture: `"clean":true`, `"defects":[]`, `"fixing_commit":null`.
- `diff.patch`: the diff of the introducing commit (what a reviewer would have been shown).
- Reviewers must never see `meta.json`, the fixing commit, or the defect statements.

Add `evals/review/fixtures/README.md` describing the format and two tiny synthetic example fixtures under `evals/review/examples/` (not real repos) used only by tests.

## `evals/review/run.py` (Python 3 standard library only)

`python3 evals/review/run.py --reviewers astra,sonnet [--fixtures DIR] [--only ID,...] [--checkout-root DIR] [--out DIR] [--dry-run]`

- Reviewer commands come from `config.json` `commands.review.<name>`: an argv list with placeholders `{prompt}`, `{repo}` (a checkout of the fixture's repository at the introducing commit) and `{diff}` (path to diff.patch), plus `"stdin": "diff"` when the diff should be passed on stdin. Add these three entries to config.json:
  - `astra`: `{"argv":["codex","exec","-m","gpt-6.2-astra","-c","model_reasoning_effort=high","-s","read-only","-C","{repo}","{prompt}"],"stdin":"diff"}`
  - `sonnet`: `{"argv":["claude","-p","--model","sonnet","--permission-mode","plan","--add-dir","{repo}","{prompt}"],"stdin":"diff"}`
  - `hydrogen`: `{"argv":["agy","--print","{prompt} The diff is the file {diff}.","--model","gemini-4-hydrogen-high","--add-dir","{repo}","--output-format","json","--print-timeout","10m","--sandbox","--mode","plan"],"stdin":null}`
- The one fixed review prompt (a constant in run.py, identical for every reviewer): ask for an adversarial review of the diff, findings only, numbered, each with file and line and a one-sentence claim, most severe first, and to say "No findings." if there are none.
- Checkout: for each fixture, ensure a bare clone of `repo_url` under `--checkout-root` (default `runs/review/checkouts/`), then a detached worktree at `introducing_commit`; reuse them when present. With `--dry-run`, or when `repo_url` starts with `file:` or is a local path, never touch the network. Never write inside the fixture directory.
- Before running, print the number of model calls (fixtures x reviewers). Run each call with a 15-minute timeout; record exit code, wall seconds, stdout, stderr to `--out` (default `runs/review/<UTC timestamp>/<fixture>/<reviewer>.{out,err,json}`). A failed or timed-out call is recorded and the run continues.
- After the run, write `--out/sheet.csv` with one row per (fixture, reviewer): `fixture,reviewer,clean,defects_total,exit,seconds,caught,false_claims,total_claims,notes`, with the last four columns empty for the person to fill in (`caught` = number of the fixture's defect statements the review identified; `false_claims` = claims that are wrong or not real problems). The sheet must not contain the defect text.
- `--dry-run` prints each command it would run and creates nothing.

## `evals/review/score.py`

`python3 evals/review/score.py SHEET.csv` validates the filled sheet (integers, `caught` <= `defects_total`, `false_claims` <= `total_claims`; blank rows reported as unscored and excluded) and prints per reviewer, as counts only: fixtures reviewed, failed runs, defects caught of defects shown, buggy fixtures where it caught at least one, clean fixtures with zero claims of clean fixtures, false claims on buggy fixtures, false claims on clean fixtures, total claims, median seconds. Then, per fixture, which reviewers caught it, and the list of fixtures no reviewer caught. `--json` emits the same as JSON.

## Tests: `tests/test_review_eval.py` (unittest)

Use the example fixtures with local git repositories created in a temp dir, and fake reviewer executables (override the config path with `--config`). Cover: meta.json validation errors; reviewers never receive meta.json content (assert the fake's captured argv and stdin contain no defect text); `{repo}` is a checkout at the introducing commit; a failing and a timing-out reviewer do not stop the run (make the timeout configurable); the sheet has the right rows and blank scoring columns; `--dry-run` creates nothing; score.py on a filled sheet gives the expected counts and rejects impossible values.

## Done when

`python3 -m unittest discover -s tests -p 'test_review_eval.py'` passes and `python3 -m py_compile evals/review/run.py evals/review/score.py` passes. Report: files changed, test output, and anything ambiguous and how you resolved it.
