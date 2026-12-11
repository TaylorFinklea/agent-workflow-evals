# Review fixtures

Give each fixture its own directory named for its `id`. Save the introducing
commit's review diff as `diff.patch`. Each reviewer gets a fresh detached,
shallow worktree at `introducing_commit` and an individual copy of the diff.
Keep the answer key in `meta.json` alongside the original patch. The runner
checks the diff for defect statements, the selection rationale, and the fixing
commit hash or its 12-character prefix before starting reviewers.

```json
{
  "id": "example-001",
  "repo_url": "https://github.com/example/project",
  "repo_name": "project",
  "introducing_commit": "1111111111111111111111111111111111111111",
  "fixing_commit": "2222222222222222222222222222222222222222",
  "clean": false,
  "security_sensitive": false,
  "defects": ["One sentence describing the known defect."],
  "chosen_because": "One sentence explaining why this case belongs in the eval."
}
```

`clean` and `security_sensitive` are booleans. Give a buggy fixture at least
one defect statement and the full hash of the fixing commit. For a clean fixture,
use `"clean": true`, `"defects": []` and `"fixing_commit": null`. Use a public
source repository for actual evals. The synthetic examples in `../examples/`
use placeholder source paths and hashes that the tests replace with local Git
repositories.

Fill in `caught` with the number of fixture defects the review identified,
`false_claims` with the number of claims that are wrong or identify no actual
problem, and `total_claims` with the number of findings asserted. `notes` is
optional. Leave all three counts blank for an unscored row. The scorer uses
successful runs for timing and scored successful runs for claim and defect
counts. A buggy fixture is listed as missed once it has at least one successful
review, every successful review is scored, and none caught a defect.
