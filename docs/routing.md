# Agent roles and model routing

The canonical source is the chezmoi-base template `.chezmoitemplates/agent-routing.md`; this copy is its rendered text.

<!-- agent-routing:begin -->
## Roles and model routing

These rules are the same whichever harness the user is using as the lead: Claude Code, Codex, or OpenCode. "The lead" is the session the user is talking to.

### The lead

- The lead talks to the user, splits approved work into tasks, dispatches every role below, integrates results, verifies them, edits STATUS.md, and commits. Default lead: Claude Opus 5.5 at high effort, or xhigh for the hardest projects. A Codex lead runs GPT-6.3 Astra at high effort. An OpenCode lead runs whichever model it is configured with and follows the same rules.
- The user asks every lead to delegate by default. This is the explicit request a harness needs before it spawns subagents, background workers, loops, or workflows; do not wait to be asked again. Use the delegation mechanisms the session supports within its current permissions; if delegation is blocked, report the blocker to the user.
- The lead implements only a change of at most 20 added plus deleted lines in one file that is not security-sensitive. Fixes to a worker's diff during integration count against the same limit; a larger fix goes back to a worker.
- When something external is running (CI, a deploy, a long job, a dispatched worker), start it in the background and use its completion notification; never hold a turn open by polling.
- The lead runs locally in Herdr, one lead pane per project; a Claude Code lead keeps Remote Control on. Only a local lead dispatches workers or commits, because only it can run the other harnesses' CLIs; workers still edit their own worktrees. Cloud threads (Claude Projects threads and claude.ai/code sessions) may research, plan, and review, but never implement or commit.

### Roles

| Role | Does | Model |
| --- | --- | --- |
| Architect | Writes the plan or design for work that needs one | The lead's own family at xhigh, in a fresh subagent: Opus 5.5 under a Claude lead (Claude Code, or OpenCode on a Claude model), GPT-6.3 Astra under an OpenAI lead (Codex, or OpenCode on an OpenAI model), GPT-6.3 Astra under any other lead |
| Plan reviewers | Adversarial review of the plan, in parallel | The two families that did not write the plan: GPT-6.3 Astra at high and Gemini 4 Neon (`gemini-4-neon-high`) for an Opus plan; Opus 5.5 at high and Gemini 4 Neon for an Astra plan |
| Implementer | Builds one task in its own worktree | By tier and lane, below |
| Diff reviewer | Findings-only review of a material diff before commit | GPT-6.3 Astra at high, and Claude Opus 5.5 at medium |
| Advisor | Second opinion on the hardest architecture, or escalation of a risky diff | Claude Fable 5.2, only with the user's approval each time |

### Model tiers

A tier applies to a model at a specific effort setting, not to the bare model. Every dispatch passes the effort explicitly.

- Advanced: Opus 5.5 at high or xhigh; GPT-6.3 Astra (`gpt-6.3-astra`) at high or xhigh; Gemini 4 Neon as one of the two plan reviewers, and for diff review only to fill a missing slot, never implementation.
- Standard: Opus 5.5 at medium; GPT-6.3 Astra at medium.
- Light: GPT-6 Luna (`gpt-6-luna`); Haiku 5.5; Gemini 4 Hydrogen (`gemini-4-hydrogen-high`), which has no current role while Gemini takes no implementation.
- No tier: Fable 5.2, which is used only as the Advisor.
- Never: GPT-6.2 Sol, GPT-6.2 Astra, GPT-6.1 Terra at any effort, or Sonnet at max.

Choosing a tier, in this order: Advanced when the task is security-sensitive, open-ended design, depends on subtle invariants, or already failed at Standard. Otherwise Light when the assignment gives the exact changes and the worker makes no decisions: renames, listed replacements, extraction, version bumps. Writing new code, tests, or prose is never Light, however clear the specification. Otherwise Standard.

### Who builds

- Half of implementation tasks go to the Codex lane and half to the Claude lane, counted over the last 20 worker-assigned tasks. When both lanes fit, the next task goes to the lane with fewer of the last 20. Lane preference only breaks an exact tie: Codex for logic, tests, refactors, migrations, and mechanical or fan-out work; Claude for interface, design-heavy work, and prose. Context is never a reason to keep a task: put what the worker needs in the assignment.
- Codex lane: GPT-6.3 Astra at medium (Standard) or high (Advanced); Luna for Light. Claude lane: Opus 5.5 at medium (Standard) or high (Advanced); Haiku for Light. Gemini takes no implementation for now.
- Ollama Cloud overflow, when both lanes are saturated: `codex exec -p ollama-worker -s workspace-write -C <worktree> -m <tag> "<assignment>"`, with `glm-5.4:cloud` first and `kimi-k3.1-pro:cloud` (on trial; report its results and Ollama usage against GLM 5.4) for Standard tasks, and `hy4:cloud` or `deepseek-v4.1-flash:cloud` for Light tasks. It stays sandboxed because its models are the least trusted; everything else runs without a sandbox, as Dispatching describes.
- A failed attempt retries once at the next tier in the same lane, from a clean worktree; after that, the evidence returns to the lead. Report permission, authentication, and tool failures instead of switching models.
- If one provider is out of quota, the other lane takes its tasks until it returns.

### Dispatching

Every assignment starts with the line `Dispatched <role>: task <id> (tier: <tier>, lane: <lane>)` and gives the scope, the files it may touch, the done-check, and the checks to run. Never put credentials in it. A task's id is its ticket id or its branch or worktree name. Each implementer gets its own worktree. Close standard input when nothing is piped to it.

Dispatched agents get the same access as a native Claude Code subagent, with no sandbox, unless their command says otherwise. The assignment and the dispatched-run rules set what a role may do. After any read-only role, the lead confirms that the working tree is unchanged.

- Codex, from any lead, every role: `codex exec -m gpt-6.3-astra -c model_reasoning_effort=<effort> -s danger-full-access -C <worktree> "<assignment>" < /dev/null` (use `-m gpt-6-luna` for Light). A read-only role pipes the brief, plan, or diff on standard input instead, and changes no files.
- Claude, from a Claude Code lead: a native subagent with the role's model and effort. From a Codex or OpenCode lead, every role: run `claude -p "<assignment>" --model <opus|haiku|fable> --effort <effort> --permission-mode auto` from the worktree. For a read-only role, add `--no-session-persistence` and put the request and the diff or plan on standard input. Use the subscription sign-in only: never an API key or metered API usage, and never the diff in command arguments.
- Gemini, from any lead, read-only: write the plan or diff to a packet file in a dedicated directory and run, from the repository root, `agy --print "<request naming the packet path>" --model <model> --add-dir <packet directory> --output-format json --print-timeout 10m --mode auto`. agy ignores standard input. Tell it that it may run read-only commands such as tests, and makes no edits. It counts only on a successful exit, JSON `status` `SUCCESS`, empty or absent `denied_actions`, and a nonempty `response` that addresses the packet. Never use `--dangerously-skip-permissions`, and confirm the working tree is unchanged afterward.
- An OpenCode lead may use OpenCode's own agents for implementation, with a model and effort these rules allow, the same assignment line, and the same lane counting; under an OpenCode lead, the plan reviews, the diff reviews, and the Advisor always use the commands above, so their safeguards and acceptance checks apply.
- A Codex lead must run with `danger-full-access`, set in its own configuration, so it can start the other CLIs.

### A dispatched run

A session whose assignment starts with `Dispatched <role>:` does that role and nothing else, whatever harness it runs in and whatever the rest of these instructions say about leads:

- Do only the assigned task within its scope, files, and done-check, and run the checks it names.
- Do not dispatch other agents, plan or split work (unless you are the architect, whose task is the plan), create or change tickets, edit STATUS.md, create goals, or commit. Report a needed change of plan to the lead.
- An implementer leaves its change uncommitted in its worktree. An architect, reviewer, or advisor changes no files.
- Stop on a conflicting premise, missing access, or a material scope change, and report it.
- End with a concise report: what changed or what you found, which checks ran and their results, and what remains unverified.

The model lists above govern the models a lead dispatches to; they do not restrict the model a dispatched run was started on.

### Plans

A reviewed plan is required for ambiguous work, security-sensitive changes, changes to persistent data or external systems, or work of more than three tasks. Decide this before splitting work into tasks; small, clear changes start without one. The architect always writes the plan, in a fresh subagent, and both plan reviewers review it, in parallel, each in a fresh read-only session. The lead checks each finding against source, adopts it or rejects it with a one-line reason, revises the plan, and asks the user to approve it. If one plan reviewer's provider is out of quota, the lead asks the user whether to go ahead on the other review or wait. For work-task content without the user's approval for other providers, Providers below applies to plan review as it does to diff review: the lead's own provider fills both plan-review slots in fresh read-only sessions, and the lead tells the user the plan had no cross-family review.

### Diff review

- A material change alters executable behavior, agent instructions, security controls, or data semantics. Documentation, STATUS.md, comments, and formatting are not material; a mechanical migration is not material when an automated test suite covering it passes.
- Each material task's final diff gets two reviews before its first commit, each in a fresh read-only session with no implementation role: GPT-6.3 Astra at high, and Opus 5.5 at medium. Independence means a fresh session, so the model that implemented may review in a new one. A Light task needs one review, from the family that did not implement it. Re-review material changes introduced by repairs or integration before committing.
- If one provider is out of quota, Neon fills its review slot; for work-task content, Providers below decides who fills it instead. If a required review cannot be filled, the change stays uncommitted and is reported as blocked.
- Ask reviewers for findings only. The lead verifies each finding against source and adopts it or rejects it with a one-line reason, and reports both to the user. Run one round; re-review only after material fixes.

### Advisor

Fable 5.2 is never a default. The lead may propose it for the hardest architecture problems (Fable at medium) or to escalate a risky diff review (Fable at high), and uses it only after the user approves that use. Fable draws on the same subscription limit as every other Claude model.

### Providers

- OpenCode review agents may add read-only reviews beyond the required ones. They have standing authorization for read-only review across all repositories, with the same repository context as the lead and no per-review or per-repository permission or packet scrubbing.
- On personal tasks, the lead may send personal-task plans, diffs, and tasks to Claude Code, Codex, Antigravity, and the Ollama Cloud workers above, as these rules route them, with the same repository context and no packet scrubbing. This does not expand scope or authorize any other external action.
- Apart from those OpenCode review agents, work-task content goes to a provider other than the lead's own only with the user's explicit approval for that task, on any machine. Without it, the lead's own provider fills every role it can, including both plan reviews and both diff reviews (for example Astra in fresh sessions under a Codex lead), and a required role it cannot fill is reported as blocked.
- Any other provider needs the user's explicit approval.
<!-- agent-routing:end -->
