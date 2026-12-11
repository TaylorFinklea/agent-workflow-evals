# harness-deck review-eval fixture selection

Source: https://github.com/TaylorFinklea/harness-deck at `origin/main`. Introducing commits were found by `git blame <fix>^ -- <file>` on the lines each fix changed (and `git log -S` for `mergeRetainedAsks`), then confirmed by reading the introducing diff.

## Buggy candidates

| Fix | Introducing | Used | Reasoning |
|---|---|---|---|
| d2b5a95 | 5b28a87 | hd-001 | Retained-ask baseline ignores intentional closes. Real state bug, 455-line full diff. |
| 103f672 | 7d3cfe3 | hd-002 | Unbounded `exec.Command` run synchronously in the respond handler. Scoped to source (675 lines). |
| 4e002e0 | 0d8d4bd | hd-003 | Oversized line kills MCP session; malformed notification answered. Scoped to mcp protocol/server/cmd (387 lines). |
| 7b654ea (+1e4aacc) | e9cf5d0 | hd-004 | Emphasis pass rewrites `*` inside link hrefs (contradicts its own comment); reLink truncates at first `)`. |
| 1e4aacc | 78e5da5 | hd-005 | Security: `redactURL` leaks userinfo and query-without-path secrets. Scoped (656 lines). |
| 30a7811 | d36596f | hd-006 | Security: user answer passed as argv to herdr CLI without guard against a leading `-`. 89 lines. |
| b074c6b | 3292e4a | hd-007 | Security: provider error bodies echoed on unauthenticated `/api/usage`; plus 300-byte window parser bleeding into sibling block. Scoped (678 lines). |
| e56f780 | c3152eb | hd-008 | Projects deduped by basename, silently dropping same-named roots. Scoped (509 lines). |
| e56f780 (tilde part) | 36e6086 | no | `HARNESS_DECK_CONFIG` not tilde-expanded; different introducing commit from the dedup bug, and minor. |
| 9b60b4e | 36e6086 | no | Silent (project,run) shadowing was documented design ("central wins ties"), and the concurrent-Scan clobber depends on callers added later; intro diff 1021 lines. |
| 05906bf | 2336c4c / 61a8791 | no | `--status open` dropping in_progress and priority bumps not bumping `updated_at` both depend on `bd` CLI behavior outside the repo. |
| 6ce1a3c | 35b80dd | no | Valid (test asserts darwin text from a `runtime.GOOS` branch) but a test-portability defect; lower value than the others. Good substitute. |
| e977d7e | (opencode tile) | no | Depends on launchd's minimal PATH, an external environment fact. |
| 6980074 | (doctor) | no | Depends on Homebrew's `sh.brew.` service namespace, an external fact. |
| 2b3c78a | 535855d / af8d403 / c6989e2 | no | Digit pin-nav bug arises in 535855d (removed `harness-deck:tabs` key) but the defective line was added earlier in af8d403 when it was correct, so it fails the "defective code added in the diff" rule; cursor-restore ordering is diffuse. |
| 53d1a46 | (herdr answer) | no | Double typing depends on herdr typing before reporting an error (external behavior); fix is largely a new idempotency design. |
| 5b28a87 (other parts) | fd050fd / 78e5da5 | no | 410-prune vs re-subscription race is speculative; push body cap relies on push-service limits. |

## Clean candidates

Checked by: listing every later commit on origin/main that touches the commit's non-test source files, and counting how many of its added lines still blame to it at origin/main.

| Commit | Used | Reasoning |
|---|---|---|
| 9df7fd0 | hd-c01 | beads issue model + parsing; files never touched again; 136/136 added lines survive. |
| d3de13b | hd-c02 | tags + JQL list queries; 124/124 added Go/JS lines survive; only later touch (ccecdb9) changes other lines. |
| 28be1b0 | hd-c03 | report templates for `new`; 234/234 added lines survive; new.go/templates.go never touched again. |
| 72f6bcb | no | Clean-looking, but only 57 source lines (small). |
| 2336c4c, 61a8791, 35b80dd | no | Later fixed (05906bf, 6ce1a3c). |

## Doubts

- hd-001: the bug report that led to the fix (d2b5a95) is about draft reports. Draft gating arrived later, in 5938dc3. At 5b28a87 the same defect shows up for archived and fully answered reports, so the defect sentence describes that case. A reviewer has to reason across `currentAskDigests` (in push.go, which is in the diff) to see it.
- hd-004: `fixing_commit` names 7b654ea, but the second defect (parentheses) was fixed by 1e4aacc.
- hd-006: at d36596f, `Send` has no caller yet; the free-text answer path (`handleAgentAnswer`) arrives later. A reviewer must infer that `text` is user input from the name and comment.
- hd-007: the second defect needs the reviewer to imagine a response where the requested block lacks a field.
- hd-008: the original comment states the "deduped by name (first wins)" rule, so a reviewer may read it as intended behavior.
- hd-002: the same introducing commit also accepted arbitrary answer values in handleRespond (fixed much later by ccecdb9); that is not listed as a defect.
