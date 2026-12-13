# agent-workflow-evals

Small, cheap checks that an AI coding workflow behaves the way its instructions say it does, and a ledger that records who built what and which reviewer caught which defect.

Status: being set up. Nothing here is published.

## What it measures

- **Routing**: given a described job, which tier, lane and model the lead says it would dispatch to, compared with the expected answer. No job is executed.
- **Review**: each reviewer model reads the same diff with a known defect; the score is defects caught, false alarms, cost and time.
- **[Plan review](evals/plan_review/README.md)** compares reviewers on six seeded plan flaws and two clean controls.
- **Ledger**: one line per dispatched task and per adopted review finding, so the builder split and reviewer attribution come from records instead of memory.

The routing rules under test are in [docs/routing.md](docs/routing.md).

## Data

Fixtures use public repositories or self-contained synthetic examples. The ledger's data file lives outside this repository, under `~/.local/state/agent-ledger/`, because it names private work.
