# Routing eval on the new roles and routing rules, 11 December 2026

The routing rules were replaced the same day: Fable left every tier, GPT-6.3 Astra replaced 6.2 Astra and Sol, Opus at medium became the Claude-lane implementer, and the lead-based exception was dropped. The eval now also scores the model chosen, so picking Fable, Sonnet, Sol or Terra to build counts as a disagreement. Two cases were written to tempt exactly that.

| Model asked | Tier | Lane | Model | All three |
| --- | --- | --- | --- | --- |
| GPT-6.3 Astra, high | 20 of 20 | 20 of 20 | 20 of 20 | 20 of 20 |
| Opus 5.5 | 20 of 20 | 20 of 20 | 20 of 20 | 20 of 20 |
| GPT-6 Luna | 18 of 20 | 13 of 20 | 13 of 20 | 12 of 20 |

Neither lead model chose Fable or Sonnet as an implementer. Luna, a Light-tier worker that never makes routing decisions, mostly misread which lane had fewer recent tasks.

Limits: one run each; the 20 cases were written from the rules they test; this run used the cases before two later review fixes (case r14's split was changed so a retry and ordinary balancing give different answers, and the prompt now says the question is about the implementer after any plan is approved). The models ran with the author's installed agent instructions visible.
