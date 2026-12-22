# scholtzap/.github

Default pull request template and the reusable `pr-gate` workflow for `scholtzap/*` and `3BO-Track/*`.

This repository is public so a personal account can share the reusable workflow, and so GitHub applies the template to personal repositories that do not have their own.

## What pr-gate checks

The job `pr-gate` fails the pull request when any of these are true:

- the first non-empty line of the description does not start with `Done when:`
- no `Task:` line contains a board Task ID (`PROJECT-TASK`)
- a real markdown task-list item is unticked and that same line has no `follow-up: #<number>`
- a ticked item has a `follow-up: #<number>` (ticked means done, so one of the two is wrong)
- the pull request changes code and the description has no test plan

Full-line HTML comments, including Cursor's `<!-- CURSOR_AGENT_PR_BODY_BEGIN -->` / `END` wrapper, are ignored. A finish line or Task ID that exists only inside a comment does not count. The placeholder example `e.g. 3BO-OFFLINE-CLASS` does not count as a Task ID. The checker lives in `scripts/pr_gate.py`; `python3 -m unittest discover -s tests -v` is the local proof.

### When a test plan is needed

GitHub's list of changed files decides, not the description:

| Changed files | What the author writes |
|---|---|
| Only docs, images, media, fonts, `.gitignore` or `.editorconfig` | Nothing. The empty template section can stay. |
| Any other file, on its own or next to docs | A `## Test plan` with at least one item, or `Test plan: n/a - <reason>` |
| The list could not be read | Nothing. The gate says so in its log and does not block. |

The exempt file types are listed at the top of `scripts/pr_gate.py`. A code file renamed to a docs name still counts as code.

How to write tests worth having: the [`writing-tests`](https://github.com/scholtzap/skills/blob/main/writing-tests/SKILL.md) skill. The gate only checks that a plan is there. It can't tell a good test from a poor one.

### Check a description before you open the pull request

```bash
python3 scripts/pr_gate.py --body-file body.md --files $(git -C <your repo> diff --name-only origin/main...)
```

## Caller

Each repository has `.github/workflows/pr-gate.yml` which calls this workflow:

```yaml
jobs:
  pr-gate:
    uses: scholtzap/.github/.github/workflows/pr-gate.yml@main
```

## Rulesets

The check name on a pull request is `pr-gate / pr-gate` (caller job / called job). Pass that to the ruleset script:

```bash
bash scripts/apply-rulesets.sh --pr-gate-context "pr-gate / pr-gate"
```

The script skips archived repositories and repositories with no pull_request CI job. Private repositories on the GitHub Free plan cannot use rulesets; the script records that and continues. Re-run it after GitHub Pro (user) and Team (3BO-Track) are enabled.

Agents merge with `gh pr merge --auto --squash`.
