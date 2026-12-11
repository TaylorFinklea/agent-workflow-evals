Claude Code dispatch: task T1-ledger (tier: standard, lane: codex)

Repository: agent-workflow-evals. You are in a dedicated git worktree. Implement this one task, run the checks, leave everything UNCOMMITTED, and report. Do not plan other work, do not touch files outside `ledger/` and `tests/`, do not commit or push.

## Goal

`ledger/awl`: one executable Python 3 script (standard library only) that keeps an append-only JSONL ledger of dispatched tasks and review findings. The ledger answers two questions: is building split evenly between two lanes (codex, claude), and which reviewer caught or missed which defect.

## Storage

- Path: `$AWL_LEDGER` if set, else `ledger_path` from `config.json` at the repository root (expand `~`). Create the parent directory with mode 700 and the file with mode 600.
- One JSON object per line: `{"v":1,"ts":"<UTC RFC3339>","event":"<name>",...}`. Never rewrite or delete lines; state is derived by replaying events.
- Every command that reads then appends does so under one exclusive `fcntl.flock` on a sibling `.lock` file, so a check and its append are atomic across processes.

## Commands (all support `--json` for machine output; errors go to stderr with exit 1; usage errors exit 2)

- `awl task start --id ID --repo NAME --tier advanced|standard|light --lane codex|claude|lead --model M [--effort E] [--force REASON]`
  Refuses a duplicate id. For lanes codex and claude it enforces the cap inside the lock: looking at the last `window` (config `split.window`, default 20) tasks whose lane is codex or claude, ordered by start, excluding abandoned ones, if the requested lane already holds `cap` (config `split.cap`, default 12) or more, refuse with a message naming the other lane, unless `--force REASON` is given (then record `forced: REASON`). Lane `lead` records work the lead did itself; it is never capped and never counted in the window.
- `awl task launched --id ID [--pid N] [--log PATH] [--worktree PATH]`
- `awl task finish --id ID --check pass|fail|none [--retries N] [--note TEXT]`  (`none` means no done-check was run; it is distinct from fail)
- `awl task abandon --id ID --reason TEXT`  (launch failed or the task was dropped; removes it from the split window)
- `awl review done --task ID --reviewer NAME`  (records that this reviewer completed a review of the task's diff, whether or not it found anything)
- `awl finding add --task ID --reviewers A[,B,...] --severity blocker|bug|risk|nit --claim TEXT`  (one canonical adopted finding with every reviewer that raised it; prints the finding id `F<n>`; each named reviewer must have a `review done` for that task, else refuse)
- `awl finding rejected --task ID --reviewer NAME --count N`
- `awl miss add --task ID --fix REF --note TEXT`  (a bug later traced to this task; every reviewer with `review done` for it is charged one miss)
- `awl split`  prints, for the current window: count per lane, which lane the next task must go to (`either` when equal, the smaller lane otherwise), and whether a lane is at the cap.
- `awl report [--since YYYY-MM-DD]`  per reviewer: reviews done, findings adopted, unique (sole reviewer on the finding), shared, rejected, misses; per lane: tasks started, finished, abandoned, forced, done-check pass on the first try (retries == 0 and check == pass) as `passed/finished-with-a-check`, and tasks with check `none` listed separately.
- `awl task list [--open]`

Unknown task ids are refused everywhere. A task may be finished once; `finish` after `abandon` is refused.

## Tests (`tests/test_awl.py`, unittest, run with `python3 -m unittest discover -s tests`)

Each test uses a temp `AWL_LEDGER`. Cover: duplicate id; cap refusal at 12 of 20 and `--force`; `lead` tasks not counted; abandoned tasks leaving the window; window sliding past 20; `split` output for equal, unequal and capped; finding requires `review done`; unique versus shared counts; `miss add` charging only reviewers who reviewed; report first-try rate with `none` kept apart; file mode 600; and a concurrency test that starts 30 `task start` processes for one lane at once from an empty ledger and asserts exactly 12 succeed.

## Done when

`python3 -m unittest discover -s tests` passes and `python3 -m py_compile ledger/awl` passes. Report: files changed, test output, and any rule you found ambiguous and how you resolved it.
