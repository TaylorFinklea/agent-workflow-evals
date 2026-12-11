# Review eval, round 2, 11 December 2026

Same 11 fixtures as [round 1](2026-12-11-review.md): 8 commits that introduced a known bug (11 defects, 4 security-sensitive) and 3 with no known later fix. Eleven reviewer configurations, all graded together in one blind pass: four graders, each scoring every reviewer on its fixtures, with reviewer names replaced by shuffled labels. Per-row scores are in [2026-12-11-review-round2-scores.json](2026-12-11-review-round2-scores.json).

The decision rule was set before grading: a Claude reviewer candidate replaces Sonnet if it catches at least as many of the defects Astra 6.3 high missed, with no more findings on clean fixtures; Astra 6.3 medium replaces Sol medium if it catches at least as many known defects; a tie keeps the cheaper option.

## Results

| Reviewer | Defects caught, of 11 | Security, of 4 | Caught that Astra 6.3 high missed | Findings on buggy commits | Findings on clean commits | Median seconds |
| --- | --- | --- | --- | --- | --- | --- |
| Opus high | 10 | 4 | 3 | 78 | 17 | 70 |
| Opus medium | 10 | 4 | 3 | 79 | 19 | 43 |
| Sonnet high | 10 | 4 | 3 | 76 | 17 | 40 |
| Astra 6.2 high | 9 | 3 | 1 | 62 | 9 | 33 |
| Astra 6.2 xhigh | 9 | 3 | 1 | 64 | 12 | 70 |
| Astra 6.3 high | 8 | 3 | 0 | 51 | 7 | 19 |
| Astra 6.3 medium | 7 | 3 | 0 | 45 | 8 | 13 |
| Sol medium | 7 | 3 | 0 | 45 | 7 | 22 |
| Sol low | 7 | 3 | 0 | 40 | 7 | 13 |
| Neon high | 7 | 3 | 1 | 77 | 16 | 202 |
| Hydrogen high | 6 | 2 | 0 | 58 | 14 | 92 |

Astra 6.3 high paired with any of the three Claude reviewers caught all 11 defects. Paired with any other reviewer it caught 8 or 9.

## Applying the rule

- Claude reviewer: Opus medium and Opus high each caught the same 3 defects Astra 6.3 high missed as Sonnet high did, and made as many or more findings on clean commits. The rule keeps Sonnet high. The three are indistinguishable on this sample.
- Sol: Astra 6.3 medium and Sol medium each caught 7. A tie, so the cheaper option stays; which one is cheaper on the subscription is not measured here. This eval measures review, not implementation.

## What stands out

- The Claude models and the OpenAI models missed different defects. Every OpenAI configuration missed the command-line flag injection and the JSON-RPC version fault; most Claude configurations missed the URL cut off at a closing parenthesis.
- More effort did not help: Opus high matched Opus medium, Astra 6.2 xhigh matched Astra 6.2 high, and both took about twice as long.
- Astra 6.3 high caught one fewer than Astra 6.2 high, made fewer findings, and was faster. On 11 defects one catch is within run-to-run variation.
- Neon and Hydrogen added nothing once Astra and a Claude reviewer had run, and Neon took the longest of any reviewer.

## Limits

As in round 1: one run per configuration, 11 defects from one public repository, Claude graders, and findings beyond the known defects not verified. Round 1's grader scored one hd-001 finding style as a miss that round 2's grader scored as a catch, so round 1 and round 2 counts are not directly comparable; compare within this table only. Opus xhigh (3 of 11 completed before a usage limit) and Fable (now an Advisor, not a reviewer) are not graded.
