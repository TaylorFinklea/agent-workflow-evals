# Plan review

Compare Neon, Astra, Opus and Sonnet on the same eight synthetic projects.
Six plans have one known flaw each. Two controls measure false alarms.
For Neon, look especially at catches missed by both Astra and Opus, alongside
claims on the controls and median review time.

From the repository root, preview all 32 calls without invoking a reviewer.

```sh
python3 evals/plan_review/run.py --reviewers neon,astra63-high,opus-high,sonnet-high --dry-run
```

Each call gets a temporary Git repository containing only `plan.md` and the
files from `context/` at its root. The request includes the same text inline
for shell-free review. Codex and Claude read it on stdin. Neon receives a
private packet path. Even previews create and remove these directories.
No fixture needs a remote checkout. The [metadata](../review/fixtures/README.md)
uses the synthetic examples' placeholder hashes, which are never fetched.

Remove `--dry-run` to invoke reviewers. Use `--only plan-001,plan-003` for a
subset. The runner prints its results directory under the user's state
directory, or use `--out` with a fresh path outside the repository.

## Blind grading

1. Give the grader only `blind/` and the fixtures. Successful responses have
   shuffled labels per fixture. Keep `key.json`, raw logs and `sheet.csv` separate.
2. Record each label's total findings, false claims and whether it identifies
   the specific defect in `meta.json`. Credit the mechanism or consequence,
   not a generic warning. On controls, every finding counts as a false claim.
3. After grading, use `key.json` to transfer counts to `total_claims`,
   `false_claims` and `caught` (0 or 1) in `sheet.csv`. Leave failed rows blank.
   The key and score summary list failed reviewers under `failed` for each
   fixture. A buggy fixture counts as missed when at least one review succeeds,
   every successful review is scored and none caught a defect. Only unscored
   successful reviews put a buggy fixture in `not_fully_scored`.

```sh
python3 evals/review/score.py "$OUT/sheet.csv" --json
```

Here `OUT` is the printed results directory. Omit `--json` for a text summary.
