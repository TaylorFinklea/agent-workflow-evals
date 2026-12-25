# agent-workflow-evals

I use several AI coding agents, with written rules for who builds and who reviews. This repository is where I check whether those rules work. It holds small evals, their results and a tool for recording who built what and which reviewer caught each defect.

## What the review evals found

On 11 December 2026 I ran two rounds of code review on the same 11 commits from Harness Deck, a public repository. Eight commits introduced bugs that were later fixed, with 11 known defects between them. The other three had no known later fix.

| | Reviewer configurations | Best single reviewer | Pairs that cover all 11 defects |
| --- | --- | --- | --- |
| Round 1 | 3 | 10 of 11 | 1 of 3 |
| Round 2 | 11 | 10 of 11 | 12 of 55 |

No single configuration caught all 11 known defects in either round.

Every review was done independently. I calculated pair coverage afterward by combining the known defects caught in two separate reports from the same round. No pair worked together.

For example, in round 1 Sonnet high caught 10 defects and missed a URL cut off at its first closing parenthesis. GPT-6.2 Astra high caught 9, including that one. Its two misses, a command-line flag injection and a JSON-RPC protocol fault, were both in Sonnet's report. Together the two reports cover all 11.

### How I choose a second reviewer

When I choose a second reviewer, I look for one that catches what the first tends to miss, then weigh that against the extra findings someone has to check. In round 1, those two reviewers made 166 findings across the 11 commits, and every review of a commit with no known bug still returned findings. Most pairs in both rounds left at least one known defect uncovered, so adding a reviewer does not guarantee full coverage.

### Reports and scores

- [Round 1 report](results/2026-12-11-review.md) and [round 1 scores](results/2026-12-11-review-scores.json)
- [Round 2 report](results/2026-12-11-review-round2.md) and [round 2 scores](results/2026-12-11-review-round2-scores.json)

### How reviews are graded

Each reviewer gets the same prompt, the diff and a checkout with no later history. Before grading, reviewer names are replaced with shuffled labels. A catch counts only when a finding points at the same code and describes the same failure as the known defect. The score files record the matching finding, a short note explaining the decision and whether it was a close call.

### Limits

- The sample is 11 defects from one repository, with one run per configuration. A rerun could change the counts.
- Findings beyond the known defects were not verified. Some may be real bugs, so these results do not give a false alarm rate.
- The repository and its fixes are public, so a model may have seen them in training.
- One Claude grader scored round 1. In round 2, four Claude graders split the fixtures, and the same grader scored every reviewer on a given fixture. Some reviewers were from that same model family.
- The two rounds graded one type of finding differently, so compare reviewers only within a round.

These results are too narrow to rank models in general or to show that every change needs two reviewers.

## What else is here

- **Routing** asks a model which tier, lane and model it would use for a described job, then compares the answer with the [routing rules](docs/routing.md). No job is executed. See the [first](results/2026-12-11-routing.md) and [second](results/2026-12-11-routing-round2.md) round results.
- **[Plan review](evals/plan_review/README.md)** compares reviewers on six seeded plan flaws and two clean controls.
- **Ledger** records one line per dispatched task and per adopted review finding, so I can check the builder split and reviewer credit from records.

## Data

Fixtures use public repositories or self-contained synthetic examples. The ledger's data file lives outside this repository, under `~/.local/state/agent-ledger/`, because it names private work.

## Conductor

This compares simulated Conductor decisions under full instructions and under
just the Conductor section and skill. The script only writes prompts and grades
saved answers. It never starts a model, uses the network, or looks for
instructions or sign-in files itself.

1. Export the prompts from three files you choose. The global rules need exactly
   one `## Conductor` section, which ends at the next line starting with `# ` or
   `## `, even inside a code block. Both commands reject a symlink anywhere in an
   input path, so on macOS use `/private/tmp` instead of `/tmp`.

   ```sh
   python3 evals/conductor/run.py export \
     --global-rules GLOBAL.md --home-rules HOME.md --skill SKILL.md
   ```

   This prints a new owner-only directory outside the repository containing
   `full.txt` and `focused.txt`. Both have the same guide and 13 synthetic cases,
   without the answer key. Export refuses a temporary directory that another user
   could replace.
2. Inspect both prompts before sharing them. They contain your instruction files
   word for word, and `full.txt` contains all three.
3. Give each prompt to its own fresh session that you trust, with the same model
   and effort. Turn off tools, memory and automatically loaded instructions.
   Otherwise the comparison means little.
4. Save each raw reply, such as `{"ambient": "read", "ordinary": "lead", ...}`
   with all 13 cases, to its own file outside the repository. Then grade them:

   ```sh
   python3 evals/conductor/run.py grade --full full.json --focused focused.json
   ```

5. Delete the exported directory and saved replies.

Grading exits with 0 if every answer matches, 1 for a wrong, missing or unknown
answer, and 2 for invalid input. Duplicate keys, non-string values, code fences
and any text around the JSON are invalid. The script cannot tell whether a
session was isolated, whether it used tools, or whether a reply came from the
prompt you name.

These are simulated decisions with supplied instructions. They do not test
automatic skill discovery, shell quoting, real message delivery or voice.
Run the offline checks with
`python3 -m unittest discover -s tests -p 'test_conductor_eval.py'`.
