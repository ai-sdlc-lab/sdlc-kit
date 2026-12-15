# PLAN-<NNNN>: <title>

<!-- max-words: 1500 -->
<!-- Handover: the code stage needs: the order of work, per repo the files to change and the tests to write, infrastructure and IAM changes, rollout and rollback. Every requirement and mitigation maps to a step and a test. No code. Nothing else (SPEC-A4). -->

<!-- Stage 3, derived from SPEC-, TRACE- and THREAT-<NNNN>.md. One "## Repo:" section per repo, one code PR per section.
Files are repo-relative paths or globs under a named directory (no top-level wildcards). Every covered SR and every M-xx
appears in "Implements" of a step that names its tests; crosscheck.py fails otherwise.
SPEC-A6: each step is done by its own author, who sees only its row. At most 6 files per step (its tests included).
"Uses": every function, class or route from an earlier step this step calls, with its file, name and signature
(e.g. `api/app/store.py: load(repo: str) -> dict` (P-02)); "none" if it calls nothing new. -->

## Order of work

## Repo: <name>
| # | Files | Implements (spec § / SR / M-xx) | Uses | Tests |
|---|---|---|---|---|

## Test plan

## Infrastructure and IAM changes

## Rollout and rollback
