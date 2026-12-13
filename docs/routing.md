# Agent roles and model routing

The canonical source is the chezmoi-base template `.chezmoitemplates/agent-routing.md`; this copy is its rendered text.

<!-- agent-routing:begin -->
## Roles and model routing

These rules are the same whichever harness is the lead: Claude Code, Codex, or OpenCode. "The lead" is the session the user is talking to. They are frozen until 2027-03-15: change them before then only for a failure recorded in chezmoi-base's `decisions.md`.

### The lead

- The lead talks to the user, does the work, verifies it, edits STATUS.md, and commits. Default lead: Claude Code on Opus 5.5 at high effort. A Codex lead runs GPT-6.3 Astra at high effort. An OpenCode lead runs whichever model it is configured with and follows the same rules.
- The lead builds a change itself when it is one task, and builds every task it does not dispatch, one after another, including its builds and tests. It dispatches implementers, each in its own worktree, when approved work splits into tasks that can run at the same time, when a task needs isolation from the lead's checkout, when the other provider is the better builder as Models describes, or when the user asks for a worker to build it.
- The user asks every lead to dispatch the architect, the reviewers, read-only explorers, and those implementers as these rules require. This is the explicit request a harness needs before it spawns subagents or background workers; do not wait to be asked again. If dispatching is blocked, report the blocker to the user.
- When something external is running (CI, a deploy, a long job, a dispatched worker), start it in the background and use its completion notification; never hold a turn open by polling.
- The lead runs locally in Herdr, one lead pane per project; a Claude Code lead keeps Remote Control on. Only a local lead dispatches workers or commits, because only it can run the other harnesses' CLIs; workers still edit their own worktrees. Cloud threads (Claude Projects threads and claude.ai/code sessions) may research, plan, and review, but never implement or commit.

### Models

A tier is a model at a specific effort. Every dispatch passes the effort explicitly.

- Advanced: Opus 5.5 or GPT-6.3 Astra (`gpt-6.3-astra`) at high.
- Standard: Opus 5.5 or GPT-6.3 Astra at medium.
- Light: Haiku 5.5 or GPT-6 Luna (`gpt-6-luna`).
- No tier: Fable 5.2, which is used only as the Advisor.
- Never: GPT-6.2 Sol, GPT-6.2 Astra, GPT-6.1 Terra at any effort, or Sonnet at max.

Choosing a tier, in this order: Advanced when the task is security-sensitive, open-ended design, depends on subtle invariants, or already failed at Standard. Otherwise Light when the assignment gives the exact changes and the worker makes no decisions: renames, listed replacements, extraction, version bumps. Writing new code, tests, or prose is never Light, however clear the specification. Otherwise Standard.

The lead's own family builds by default, whether the lead builds the task or dispatches it: Opus 5.5 for Advanced and Standard and Haiku 5.5 for Light under a Claude lead; GPT-6.3 Astra for Advanced and Standard and Luna for Light under an OpenAI lead. A lead on any other model builds its own one-task changes, unless that model is Gemini or on the Never list, and dispatches to either provider. The lead may give a task to the other provider when parallelism, independent execution, task suitability, or usage conservation makes that beneficial, and does so when the user asks. There is no lane balancing and no assignment tracking. Gemini takes no implementation. A failed task returns to the lead with its evidence. Report permission, authentication, and tool failures instead of switching models.

### Dispatching

Every assignment starts with the line `Dispatched <role>: task <id> (tier: <tier>, lane: <lane>)` and gives the scope, the files it may touch, the done-check, and the checks to run. Never put credentials in it. A task's id is its ticket id or its branch or worktree name. Each implementer gets its own worktree. Close standard input when nothing is piped to it.

Dispatched agents get the same access as a native Claude Code subagent, with no sandbox, unless their command says otherwise. The assignment and the dispatched-run rules set what a role may do. After any read-only role, the lead confirms that the working tree is unchanged.

- Codex, from any lead, every role: `codex exec -m gpt-6.3-astra -c model_reasoning_effort=<effort> -s danger-full-access -C <worktree> "<assignment>" < /dev/null` (use `-m gpt-6-luna` for Light). A read-only role pipes the brief, plan, or diff on standard input instead, and changes no files.
- Claude, from a Claude Code lead: a native subagent with the role's model and effort. From a Codex or OpenCode lead, every role: run `claude -p "<assignment>" --model <opus|haiku|fable> --effort <effort> --permission-mode auto` from the worktree. For a read-only role, add `--no-session-persistence` and put the request and the diff or plan on standard input. Use the subscription sign-in only: never an API key or metered API usage, and never the diff in command arguments.
- Gemini, from any lead, read-only: write the plan or diff to a packet file in a dedicated directory and run, from the repository root, `agy --print "<request naming the packet path>" --model <model> --add-dir <packet directory> --output-format json --print-timeout 10m --mode auto`. agy ignores standard input. Tell it that it may run read-only commands such as tests, and makes no edits. It counts only on a successful exit, JSON `status` `SUCCESS`, empty or absent `denied_actions`, and a nonempty `response` that addresses the packet. Never use `--dangerously-skip-permissions`, and confirm the working tree is unchanged afterward.
- An OpenCode lead may use OpenCode's own agents for implementation, with a model and effort these rules allow and the same assignment line; under an OpenCode lead, the architect, the plan reviews, the diff reviews, and the Advisor always use the commands above, so their safeguards and acceptance checks apply.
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

A plan is required for security-sensitive changes, for changes to persistent data or external systems, and when the user asks for a plan or for staged work. Everything else starts without one; the lead still asks before any decision that would materially affect behavior, scope, security, data, or external state. The architect writes it in a fresh subagent at xhigh, from the lead's own family: Opus 5.5 under a Claude lead (Claude Code, or OpenCode on a Claude model), GPT-6.3 Astra under an OpenAI lead (Codex, or OpenCode on an OpenAI model), GPT-6.3 Astra under any other lead. One fresh read-only session from the other family reviews it: GPT-6.3 Astra at high for an Opus plan, Opus 5.5 at high for an Astra plan. The lead checks each finding against source, adopts it or rejects it with a one-line reason, revises the plan, and asks the user to approve it. If the required plan review cannot be filled, implementation does not start and the lead reports it as blocked.

### Diff review

- A material change alters executable behavior, agent instructions, security controls, or data semantics. Documentation, STATUS.md, comments, and formatting are not material; a mechanical migration is not material when an automated test suite covering it passes.
- Each material change's final diff gets one review before its first commit, in a fresh read-only session with no implementation role, from the family that did not build it: GPT-6.3 Astra at high for Claude-built work, Opus 5.5 at medium for Codex-built work. A security-sensitive change gets both, and so does a change both families built or one built by any other model. Independence means a fresh session, so the model that implemented may review in a new one. Re-review material changes introduced by repairs or integration before committing.
- If the reviewing provider is out of quota, Gemini 4 Neon (`gemini-4-neon-high`) fills that one slot; a change that needs both reviews while both providers are out of quota is blocked. For work-task content, Providers decides instead: a provider the user has not approved for that task never reviews it, Neon included. Where the reviewing provider is not approved, the lead's own provider fills that review in its own fresh read-only session, Opus 5.5 at medium or GPT-6.3 Astra at high, and the lead tells the user whenever a change was committed without a cross-family review. The same fallbacks apply to the plan reviewer, at high. If a required review cannot be filled, the change stays uncommitted and is reported as blocked.
- Ask reviewers for findings only. The lead verifies each finding against source and adopts it or rejects it with a one-line reason, and reports both to the user. Run one round; re-review only after material fixes.

### Advisor

Fable 5.2 is never a default. The lead may propose it for the hardest architecture problems (Fable at medium) or to escalate a risky diff review (Fable at high), and uses it only after the user approves that use. Fable draws on the same subscription limit as every other Claude model.

### Providers

- These provider rules override every default and fallback above, including the lead's choice of the other provider as implementer and Gemini as the fallback reviewer.
- OpenCode review agents may add read-only reviews beyond the required ones. They have standing authorization for read-only review across all repositories, with the same repository context as the lead and no per-review or per-repository permission or packet scrubbing.
- On personal tasks, the lead may send personal-task plans, diffs, and tasks to Claude Code, Codex, and Antigravity, as these rules route them, with the same repository context and no packet scrubbing. This does not expand scope or authorize any other external action.
- Apart from those OpenCode review agents, work-task content goes to a provider other than the lead's own only with the user's explicit approval for that task, on any machine. Without it, the lead's own provider fills every role it can, including implementation, the plan review, and every diff review (for example Astra in fresh sessions under a Codex lead), and a required role it cannot fill is reported as blocked.
- Any other provider needs the user's explicit approval.
<!-- agent-routing:end -->
