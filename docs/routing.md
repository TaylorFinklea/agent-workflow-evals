# Agreed text: Delegation, Model tiers, Who builds, Review amendments

Status: the owner approved adoption if GPT and Gemini agreed. GPT-6.2 Sol (high) and Gemini 4 Neon both answered AGREE WITH CHANGES on 2026-12-11; their changes are folded in below. Replaces the current "Model routing" section and amends "Independent review". Where the current files say "bead", the tracker rewrite decides the noun; this text says "task". The Codex worker entry-point instructions recognize the dispatch prefix, so update the prefix there in the same change.

## Delegation (standing request)

Taylor asks every lead session to delegate by default. This is the explicit request the harness requires before spawning subagents, background workers, loops, or workflows; do not wait to be asked again. Use the delegation mechanisms the session supports within its current permissions; if delegation is blocked, record the blocker and return it to Taylor.

- The lead plans, splits work into tasks, dispatches, integrates, reviews every final diff, updates STATUS.md, and talks to Taylor.
- A task is one dispatched unit with a scope, the files it may touch, and a done-check (a test, build, lint, validator, or a named manual check). Every implementation task has a done-check and goes to a worker.
- The lead implements only a change of at most 20 added plus deleted lines in one file that is not security-sensitive. Fixes to a worker's diff during integration follow the same limit, counted cumulatively against that diff; a larger fix goes back to a worker.
- Record every implementation task in the ledger before work starts, including the ones the lead does itself.
- Waiting: when something external is running (CI, a deploy, a long job, a dispatched worker), start it as a background task and use its completion notification; never hold a turn open by polling. Stay in the turn only when the requested outcome depends on watching it through.
- Fan-out: run independent tasks in parallel as background workers. Use a workflow script when five or more independent tasks share one shape; this is the standing opt-in for workflows, limited to the tasks named.
- Workers do not delegate further, plan, or expand scope.

## Model tiers

A tier applies to a model at a specific effort setting, not to the bare model. Every dispatch passes the effort explicitly.

- Advanced: hard, open-ended, long-horizon work. OpenAI Sol high or xhigh, Astra; Anthropic Opus medium or higher, Fable; Google Neon medium or higher, Carbon high. Default Sol high; escalate to Astra or Fable.
- Standard: everyday coding, analysis, and writing. OpenAI Sol medium; Anthropic Sonnet high or xhigh; Google Hydrogen high. Default Sol medium.
- Light: well-defined, high-volume work such as extraction, classification, and small edits. OpenAI Luna; Anthropic Haiku, Sonnet medium; Google none. Default Luna.
- Never use Terra at any effort, or Sonnet at max.

Choosing a tier, in this order: Advanced when the task is security-sensitive, open-ended design, depends on subtle invariants, or already failed at Standard. Otherwise Light when the assignment gives the exact changes and the worker makes no decisions: renames, listed replacements, extraction, version bumps. Writing new code, tests, or prose is never Light, however clear the specification. Otherwise Standard.

## Who builds

- Split: half of implementation tasks go to Codex workers and half to Claude workers. Count each task once, by its first assignment, over the last 20 worker-assigned tasks in the ledger.
- Assignment: when both lanes are eligible, the next task goes to the lane with fewer of the last 20. Lane preference only breaks a tie: Codex for logic, tests, refactors, migrations, and mechanical or fan-out work; Claude for interface, design-heavy work, and prose. A lane at 12 or more of the last 20 takes no further task while the other lane is eligible. Context is never a reason to keep a task: put the needed context in the assignment.
- Models by tier. Codex: Advanced Sol high (escalate to Astra), Standard Sol medium, Light Luna. Claude: Advanced Opus medium or higher under a Fable lead, Standard Sonnet high, Light Haiku or Sonnet medium. When the lead is not Fable, the Claude lane has no Advanced model, so Advanced tasks go to Codex. More generally, when the Claude lane has no eligible model for a tier, the task goes to Codex.
- Codex dispatch: one worktree per task, started through the dispatch script, which creates the worktree, runs `codex exec -m <model> -c model_reasoning_effort=<effort> -s workspace-write -C <worktree> "<assignment>"` in the background, and writes the ledger line. The assignment starts `Claude Code dispatch: task <id>` and gives scope, files, done-check, and checks to run. The worker leaves the change uncommitted and reports.
- Ledger line per task: id, tier, lane, model, effort, whether the lane was forced and why, done-check result, retries.
- A failed attempt retries once at the next tier in the same lane, from a clean worktree, when an eligible model exists; otherwise, and after a second failure, the evidence returns to the lead. Permission, authentication, and tool failures are reported, not worked around by switching models.
- Gemini takes no implementation for now.
- Review any window where a lane falls outside 8 to 12 of 20; a lasting imbalance is Taylor's decision.

## Review (amendments)

- Review each material task's final diff before its first commit, including changes the lead made itself. Re-review material changes introduced by repairs or integration before committing.
- Material means the change alters executable behavior, agent instructions, security controls, or data semantics. Not material: documentation, STATUS.md, comments, and formatting. A mechanical migration is non-material only when an automated test suite covering it passes.
- A reviewed plan is required for ambiguous work, security-sensitive changes, changes to persistent data or external systems, or work of more than three tasks. Decide this before splitting work into tasks. Anything else starts without a plan.
- Reviewers are unchanged: GPT-6.2 Astra at high effort and a fresh, read-only Claude review by a Sonnet subagent with no implementation role on every material diff; Gemini Hydrogen when the diff is security-sensitive; Sol at high effort and Neon on plans.
- Each reviewer works alone on the same diff. The lead records each adopted finding in the ledger once, with the reviewer that raised it, every other reviewer that also raised it, and its severity from the fixed rubric, plus a count of rejected findings per reviewer.

## Not adopted, for Taylor to decide

- Neon proposed scaling reviewer model and effort to the task's tier instead of Astra high plus Sonnet on every material diff. Left unchanged until the review eval shows which reviews earn their cost.

## Depends on

- A dispatch script and a ledger file, which the fork session is building in a new evals repo; the text above should name their final paths when it lands.
