# How the pipeline works

A plain-language guide to the automation around @@NAME@@: what runs, when, with which credentials, and why it is built this way.

## The SDLC workflow (sdlc-kit @@KIT@@)

How every change is built. Start a session in this repo with `claude --plugin-dir .appsec-baseline --permission-mode acceptEdits --settings .claude/sandbox-network.json` and say `/stage #<issue>` (one stage per session; or label the issue `ready` for the runner). Without `--settings` the sandbox blocks GitHub, PyPI and npm (see "Sandbox" in `CLAUDE.md`). Models: the session and the author on Sonnet, reviewers on Sonnet or Haiku. Permissions: `git`, `gh`, `python3` and `make` are allowed; `gh api`, `gh repo delete|edit`, `gh secret`, `gh variable`, `gh auth`, `gh workflow`, apply/destroy and `aws` are denied; the hook denies merges and pushes into `main` and protected-file edits; the steps are in `.claude/skills/stage/SKILL.md`.

- One feature branch per change (`feature/<NNNN>-<slug>`). Agents work there autonomously: each stage (one md file, or the code) is a PR from `stage/<NNNN>-<stage>` into the feature branch, merged by the session once the stage's checks pass. The owner is asked only for product facts the agents can't know and for decisions on security-requirement findings.
- **The only human gate is the merge to `main`**: one PR from the feature branch to `main` after implementation and validation, with required checks and the owner's approval. Agents never merge into `main`.
- All LLM work (authoring and reviews) runs as subagents in the owner's local Claude Code session. **CI makes no LLM calls**: it runs scripts and scanners only.
- One review per stage (SPEC-A3): every reviewer that applies runs once. The author fixes every finding; low and medium fixes are not re-reviewed (the final PR lists them as "fixed, not re-reviewed"); high and critical fixes get one re-check by the same reviewer, and one still open blocks only the merge to `main`. Exceptions in `security/exceptions.yml` (`approved_by: agent`) are no longer added by this path. The final PR lists open findings, new exceptions and the session's decisions (`decisions.md`) first: the owner decides at that merge. After the intent stage the session never asks the owner anything. Exceptions are per repository; appsec-baseline holds only the requirements and the exception format.
- Lean runs (SPEC-A4, lab-admin `docs/autonomy/`): one session per stage (`stage_step.py next --issue N` finds the stage from GitHub); runner sessions load only the repo (no personal plugins, hooks or connectors); each template has a word limit and a Handover line; agents read only what their stage needs and only the requirements the intent's `## Triggers` select (`.stage-tmp/<NNNN>-requirements.md`); reviewer findings must name a requirement or template section, at most 10, short fields, and reviewers write their own result files; unattended intents start with an `intent-readiness` check that asks the owner before any writing.
- Code stage per plan step (SPEC-A6): a fresh author per step of the plan's table, in order, with only its row (`.stage-tmp/<NNNN>-step.json`: files, Uses, tests, TRACE/THREAT lines), the files it names and the selected requirements; the hook limits its writes to its row's files; the whole suite must be green before the next step. Plans state per step what they call from earlier steps (**Uses**) and list at most 6 files. Plans from before A6 run with one author. After a usage pause the runner starts a fresh session for the same stage (never `--resume`); `start` keeps the begun stage branch and the session continues from the work on disk. Every stage start merges the current `main` into the feature branch, so a change always runs on the current process (skill, hook, scripts, baseline lock), the same version as the runner.
- Unattended runs (SPEC-A2): `/stage #<n> (unattended)` posts intent questions as an issue comment (`needs-answer`) instead of asking, and the hook refuses every tool call of a runner session while its usage-pause flag exists (`SDLC_RUNNER_PAUSE`). The runner lives in lab-admin `runner/` and is **off for this repo** until the owner runs `make runner-add REPO=ai-sdlc-lab/@@NAME@@ DIR=<local clone>` there (`runner-remove` turns it off). How to write issues: `docs/issues.md`.
- PR comments only for findings that need the owner; passing results stay in logs and `reviews/`. No comment = nothing to report. Findings on `main`: one GitHub issue per finding (label `security-finding`).
- Old code is not assessed up front: stage 4 reviews the changed lines against all applicable SRs. A gap a reviewer finds in existing code the change doesn't alter is old debt: it goes to a GitHub issue (`security-finding: <SR> …`) and never blocks the change; the final PR lists it.

| Stage | Produces | Evaluated | How |
|---|---|---|---|
| 1 intent | `intent.md` | template structure | script |
| | | completeness: who is affected, functional and visual change, data, success criteria, out of scope | LLM: intent-completeness |
| | | which SRs apply | LLM: requirements auditor |
| | | no secrets | gitleaks |
| 2 spec | `spec.md` | template structure; complete and testable, no open questions | script; LLM: spec-completeness |
| | `TRACE-<NNNN>.md` | each applicable SR → how it is met → test | LLM: requirements auditor |
| | `THREAT-<NNNN>.md` | each threat → mitigation → test | LLM: security architect |
| 3 plan | `plan.md` (files, order, tasks, named tests) | template structure | script |
| | | fits `architecture.md` + ADRs | LLM: architecture-conformance |
| | | every SR and mitigation has a task and a named test | script (ID cross-check) + LLM: security architect |
| 4 code | code + tests (`plan.md` updated if the work departs from it) | lint, tests, build, kind deploy | CI `build-and-test` |
| | | named tests exist and pass; changed files are in the plan | scripts |
| | | mitigations and SRs implemented; changed lines vs all applicable SRs (when a path outside `docs/`, `.github/`, `infra/` changed) | LLM: security code reviewer |
| | | workflows / IaC (when changed) | LLM: workflow/IaC reviewer + zizmor, actionlint, Trivy |
| | | code and dependencies | Semgrep, OSV-Scanner, gitleaks |
| | | a report per required reviewer, matching the files (hash) | script (CI verifier) |
<!-- @@IF:deploy@@ -->
| 5 release | deployed build | running app | ZAP baseline in kind on `/` and `/api/health` (the container serves the Lambda zip's web build) |
| | | any alert from the SR-004 header rules (10019, 10020, 10021, 10035, 10038, 10055) stops the deploy; other alerts stay in the `zap-report` artifact | script |
| | | smoke test: app, health and exact SR-004 headers | script |
<!-- @@END:deploy@@ -->
<!-- @@IF:nodeploy@@ -->
| 5 release | none: not deployed (`project.yml`), so no ZAP scan and no smoke test | | |
<!-- @@END:nodeploy@@ -->
| 6 finding | GitHub issue → new `intent.md` | back to stage 1 | |

Docs-only PRs run gitleaks + the verifier only. Implementation starts only when every plan review passes.

### Which reviewer runs when

| Stage | Reviewers | Runs | Gets |
|---|---|---|---|
| intent | intent-completeness (Haiku), requirements auditor (Sonnet) | always | the whole artifact |
| spec | spec-completeness (Haiku), requirements auditor, security architect (Sonnet) | always | the whole artifact + INT |
| plan | architecture-conformance, security architect (Sonnet) | always | the whole artifact + earlier artifacts |
| code | security code reviewer (Sonnet) | a changed path outside `docs/`, `.github/`, `infra/` | the diff of those paths + PLAN, TRACE, THREAT |
| code | workflow/IaC reviewer (Sonnet) | a changed path under `.github/` or `infra/` | the diff of those paths |

Rounds (SPEC-A3, owner 2026-12-11): round 1 runs every reviewer that applies. Round 2 is only the re-check of high and critical findings: the same reviewer, given only those finding IDs and the lines changed since its review; `stage_step.py review` refuses any other round 2 and any round 3. Low and medium findings are fixed by the author without a second review and listed in the final PR. Trade-off: a fix is not re-checked by the other reviewers, and low/medium fixes rely on the deterministic checks (tests, lint, scanners, gate). The rules live in `stages.yml` (`conditional`: reviewer → path regex) and the CI verifier enforces them.

## CI (no AI)

| Workflow | Starts when | Jobs |
|---|---|---|
<!-- @@IF:deploy@@ -->
| `ci.yml` | every PR | api (ruff, pytest), web (build), infra (fmt, validate, tflint), kind deploy + health |
<!-- @@END:deploy@@ -->
<!-- @@IF:nodeploy@@ -->
| `ci.yml` | every PR | api (ruff, pytest), web (build), kind deploy + health |
<!-- @@END:nodeploy@@ -->
| `security.yml` | every PR | `tests (workflow + app)` (SDLC workflow and app tests, one JUnit file), `stage reviews / verify` (appsec-baseline `verify.yml` at the lock SHA: reports, hashes, statuses, exceptions, structure, cross-check, plan drift, named tests), `security scanners` (docs-only diff: gitleaks; code diff: Semgrep incl. SR-022 rules, OSV-Scanner, gitleaks, Trivy, zizmor, actionlint), `stage gate` (tests + verify) |
<!-- @@IF:deploy@@ -->
<!-- @@IF:on_merge@@ -->
| `deploy.yml` | merge to `main` | build → ZAP baseline in kind on `/` and `/api/health` (any alert from the SR-004 header rules stops the deploy) → deploy to AWS (OIDC, role `sdlc-lab-gh-@@NAME@@-dev`, environment `dev`) → smoke test of the app and its SR-004 headers. No LLM security tester in deploy (CI calls no AI) |
<!-- @@END:on_merge@@ -->
<!-- @@IF:manual@@ -->
| `deploy.yml` | started by hand (Actions → deploy → Run, on `main`) | build → ZAP baseline in kind on `/` and `/api/health` (any alert from the SR-004 header rules stops the deploy) → deploy to AWS (OIDC, role `sdlc-lab-gh-@@NAME@@-dev`, environment `dev`) → smoke test of the app and its SR-004 headers. No LLM security tester in deploy (CI calls no AI) |
<!-- @@END:manual@@ -->
<!-- @@END:deploy@@ -->

Required on `main`, one check per purpose: `build-and-test` (quality), `stage gate` (the change went through the SDLC workflow), `security scanners` (security).
