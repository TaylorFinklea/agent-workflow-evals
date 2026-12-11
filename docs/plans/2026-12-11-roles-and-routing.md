# Plan: roles, model routing and harness-neutral orchestration

## Owner decisions (settled; do not relitigate)

1. Fable 5.2 is in no tier. It is used only as an Advisor on the hardest architecture problems and for escalating risky diff reviews (at high effort). It is never a default; the lead may propose it, and Taylor approves each use. Fable shares the same subscription cap as everything else.
2. Opus 5.5 at high effort is the default lead (orchestrator); xhigh for the hardest projects. Opus at medium effort is the default when Opus implements.
3. GPT-6.3 Astra replaces GPT-6.2 Astra everywhere, now. (On ChatGPT subscriptions it gets 3x the usage of 6.2 Astra at no extra cost, and it is reported to match Fable's intelligence.) Taylor wants Astra used more for architecture and design, alongside Opus and Neon.
4. Sonnet reviews stay until our own research shows they can go. Artificial Analysis (artificialanalysis.ai) is one source among several for cost versus intelligence; our review eval is another.
5. The instruction files must work the same whether the lead is Claude Code, Codex, or OpenCode. No Claude lock-in.
6. Planning and architecture are dispatched to a dedicated role, like implementation; the main thread orchestrates.
7. Earlier today: Hydrogen is Light only; Neon covers Standard and Advanced review work. Terra is never used; Sonnet max is never used.

## Context

Shared agent instructions live in three files that must say the same thing: `~/AGENTS.md` (read by Claude Code; owned by the private personal overlay), `~/.codex/AGENTS.md` and `~/.config/opencode/AGENTS.md` (both owned by the public base repo). Base also owns Codex native agent definitions (`~/.codex/agents/*.toml`: explorer, planner, reviewer, worker, worker_hard, worker_light, worker_sol). A separate session is mid-way through landing a STATUS.md/tk rewrite in the same files and is waiting for routing text from this one. An earlier draft of routing text (tiers Advanced/Standard/Light, 50/50 Codex/Claude builders, delegation by default) was reviewed and agreed but has not landed; it lives at ~/git/agent-workflow-evals/docs/routing.md and is tested by a 20-case routing eval in that repo. A review eval in that repo has graded Astra 6.2 high, Sonnet high and Hydrogen high on 11 known defects (Sonnet 10, Astra 9, Hydrogen 5) and has ungraded runs for Sol low, Sol medium, Astra 6.2 xhigh and Neon; the Opus xhigh and Fable runs were cut short by the Claude usage limit.

## Taylor's answers (11 Dec)

- Sol: decide after the review eval. Until then Sol medium stays a Standard implementer option in the Codex lane.
- Implementer split: keep 50/50.
- Eval: grade the finished runs, add Astra 6.3 and Opus medium and high.

## Proposed design (revised after Astra 6.3 and Neon plan review)

1. One canonical routing section, public-safe, owned by the base repo and rendered into all three instruction files from a single source, with a parity test that fails if any copy differs or names a retired model (Astra 6.2, Terra, Fable in a tier, Hydrogen above Light).
2. Dispatched-worker contract for every harness: an assignment that starts "Dispatched <role>: task <id>" is done in that role only. No further dispatch, plans, tickets, STATUS.md edits, goals or commits; report and stop. This replaces the current Claude-to-Codex-only exception and stops a Codex or OpenCode lead's workers from orchestrating.
3. Roles: Lead (Opus high; xhigh for the hardest projects; Astra 6.3 high when Codex leads; OpenCode as configured), orchestration only plus edits of at most 20 lines in one non-security file. Architect: the family other than the lead's, at xhigh (Opus or Astra 6.3). Implementer: tiers below, 50/50 lanes. Diff reviewers: see 5. Advisor: Fable, Taylor approves each use (medium for architecture, high for risky diffs).
4. Plans: required for ambiguous work, security-sensitive changes, persistent data or external systems, or more than three tasks. The architect writes it; Neon high reviews it; the lead decides. One plan reviewer instead of two.
5. Diff review, independence by fresh session, not by model: every material task gets one OpenAI reviewer (Astra 6.3 high) and one Claude reviewer (Sonnet high until the eval decides), each in a fresh read-only session, whoever implemented. Security-sensitive diffs add Neon high (replacing Hydrogen). Light tasks get one reviewer, from the family that did not implement.
6. Tiers: Advanced = Opus high or xhigh, Astra 6.3 high or xhigh, Neon medium or higher (review and plan review only). Standard = Opus medium, Astra 6.3 medium, Sol medium (until the eval decides), Neon high for security review, Sonnet high (review only). Light = Luna, Haiku, Hydrogen high. No tier = Fable. Never = Terra, Sonnet max, Astra 6.2.
7. Dispatch routes, each with an exact command that passes model, effort, a read-only or workspace-write mode, the worktree, and its input transport; each route exercised once by a real smoke dispatch before rollout: Claude Code lead to Claude (native subagent), Codex (codex exec), Gemini (agy). Codex lead to Codex (native agents), Claude (claude -p in the worktree, permission mode set), Gemini (agy). OpenCode lead to its own multi-provider agents. Codex as lead needs its current full-access sandbox to start other CLIs; recorded as a requirement.
8. Native agent definitions only for same-family roles: Claude Code implementer and reviewer agents; the existing Codex agents retargeted (worker to Astra 6.3 medium and Sol medium, worker_hard to Astra 6.3 high, reviewer to Astra 6.3 high, worker_sol kept until the eval decides). Cross-family roles always go through the CLI.
9. Provider failure: if the Claude lane is out of quota, Codex takes its implementation tasks and Neon high fills the Claude review slot; if Codex is out, Opus takes its tasks and Neon high fills the OpenAI slot. A required review no model can fill blocks the commit. Work-content authorization is unchanged in every harness.
10. Eval decision rule, set before grading: a Claude reviewer candidate replaces Sonnet if it catches at least as many known defects that Astra 6.3 high missed, with no more findings on clean fixtures; Astra 6.3 medium replaces Sol medium if it catches at least as many known defects. Small sample; a tie keeps the cheaper option.

## Delivery

1. Grade the review eval round 2 and apply the decision rule.
2. Write the canonical routing section and the routing eval cases (Fable never chosen without approval; architect dispatch; Codex and OpenCode leads); run them on Luna, Opus and Astra 6.3.
3. Land it across the three instruction files, the Codex agent definitions, new Claude agent definitions, and the policy tests, in one reviewed change set coordinated with the STATUS.md/tk rewrite; run the smoke dispatches.
4. Record the decisions and evidence in decisions.md.
