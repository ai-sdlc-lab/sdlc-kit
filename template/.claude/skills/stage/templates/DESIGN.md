# DESIGN-<NNNN>: <title>

<!-- max-words: 1200 -->
<!-- Handover: the code stage needs: what to build and what not, every behaviour with its numbers (limits, timeouts, errors, logs, who may do what), the data, how each applicable security requirement and each THREAT mitigation is met, and per repo the files to change and the named tests that prove it. No background, no alternatives, no code. Nothing else. -->

<!-- One document instead of intent, spec and plan (two-stage process). Written by the main session from the issue,
docs/architecture.md, the code paths it touches and the selected requirements. Behaviour and numbers, not code.
The `## Repo:` sections come last: the review's hash stops at the first one, so the code stage can keep the steps true
to the code without a new review. Every covered SR (TRACE) and every M-xx (THREAT) appears in "Implements" of a step
that names its tests; crosscheck.py fails otherwise. Files are repo-relative paths or globs under a named directory. -->

## Problem
<!-- What is missing, for whom, why now. Link the issue (#<n>); don't restate it. -->

## Out of scope

## Behaviour
<!-- Numbered (1, 2, ...), each testable, with its numbers: limits, timeouts, retries, errors and what the caller sees,
logged events (SR-024 fields, never secrets or personal data), who may do what. Infrastructure and IAM changes too. -->

## Data
<!-- | Data | Source | Storage | Retention | Personal? | -->

## Security
<!-- Trust assumptions in one line each. Then | SR | How met (behaviour item) | Named test | for every applicable SR. -->

## Triggers
<!-- The trigger codes from the requirements' trigger table that are true for this change, comma-separated (e.g. INPUT, ENDPOINT, SECRET). They select the requirements the reviewers and the code stage read. -->

## Repo: <name>
| # | Files | Implements (behaviour / SR / M-xx) | Tests |
|---|---|---|---|
