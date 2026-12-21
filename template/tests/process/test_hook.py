import json
from pathlib import Path
import subprocess

import pytest
from conftest import hook

AUTHOR = "author"
REVIEWER = "security-architect"


def test_hook_blocks_author_other_stage_artifact_and_reviews(project):
    root = project("stage/0007-spec")
    assert hook(root, path="docs/specs/0007-demo/SPEC-0007.md", agent=AUTHOR) == "allow"
    for p in ("docs/specs/0007-demo/INT-0007.md", "docs/specs/0007-demo/PLAN-0007.md", "docs/specs/0007-demo/reviews/x.json"):
        assert hook(root, path=p, agent=AUTHOR) == "deny", p


def test_hook_blocks_author_code_file_not_in_plan(project):
    root = project("stage/0007-code")
    assert hook(root, path="api/app/main.py", agent=AUTHOR) == "allow"
    assert hook(root, path="api/tests/sub/test_a.py", agent=AUTHOR) == "allow"
    for p in ("Makefile", "infra/main.tf", "web/src/main.ts", "docs/specs/0007-demo/reviews/CODE-0007.x.json"):
        assert hook(root, path=p, agent=AUTHOR) == "deny", p


def test_hook_blocks_subagent_edit_github_and_trace_threat(project):
    root = project("stage/0007-code")
    for p in (".github/workflows/x.yml", ".claude/settings.json", "docs/specs/0007-demo/THREAT-0007.md"):
        assert hook(root, path=p, agent=AUTHOR) == "deny", p
    assert hook(root, path="api/app/main.py", agent=REVIEWER) == "deny"  # reviewers never write


def test_hook_denies_subagent_write_trace_threat(project):
    root = project("stage/0007-spec")
    for p in ("docs/specs/0007-demo/TRACE-0007.md", "docs/specs/0007-demo/THREAT-0007.md"):
        assert hook(root, path=p, agent=AUTHOR) == "deny"
        assert hook(root, path=p, agent=REVIEWER) == "deny"


def test_hook_denies_main_session_direct_trace_threat_write(project):
    root = project("stage/0007-spec")
    assert hook(root, tool="Bash", command="echo x > docs/specs/0007-demo/THREAT-0007.md") == "deny"
    assert hook(root, tool="Bash", command="python3 -I -B .appsec-baseline/stage/write_artifact.py o.json . docs/specs/0007-demo/THREAT-0007.md") != "deny"


def test_hook_denies_main_session_write_trace_threat(project):
    root = project("stage/0007-spec")
    assert hook(root, path="docs/specs/0007-demo/TRACE-0007.md") == "deny"


def test_hook_denies_main_session_github_edit_outside_code_stage(project):
    assert hook(project("stage/0007-spec"), path=".github/workflows/x.yml") == "deny"


def test_hook_allows_main_session_github_edit_on_code_stage(project):
    assert hook(project("stage/0007-code"), path=".github/workflows/x.yml") == "allow"


@pytest.mark.parametrize("p", [".claude/settings.json", "CLAUDE.md", "REVIEW.md", "stages.yml", "appsec-baseline.lock", ".appsec-baseline/x.py"])
def test_hook_asks_for_claude_dir_edit_in_main_session(project, p):
    assert hook(project(), path=p) == "ask"


def test_hook_asks_for_bash_write_to_claude_dir(project):
    root = project()
    for cmd in ("sed -i s/a/b/ .claude/settings.json", "echo {} > .claude/settings.json", "cp x stages.yml"):
        assert hook(root, tool="Bash", command=cmd) == "ask", cmd
    assert hook(root, tool="Bash", command="cat .claude/settings.json") == "allow"


@pytest.mark.parametrize(
    "cmd",
    ["gh pr merge 12 --merge", "gh pr merge --admin 3", "gh api -X PUT repos/o/r/pulls/3/merge", "git push origin HEAD:main", "git push origin main"],
)
def test_hook_asks_before_merge_into_main(project, cmd):
    # no reachable PR here, so the base can't be confirmed as a feature branch: the owner is asked
    assert hook(project(), tool="Bash", command=cmd) == "ask"


@pytest.mark.parametrize(
    "cmd",
    ["make apply", "make -C ../lab-admin apply", "terraform -chdir=infra apply", "cd infra && terraform apply -auto-approve", "make destroy", "make seed"],
)
def test_hook_asks_for_terraform_and_make_apply_variants(project, cmd):
    assert hook(project(), tool="Bash", command=cmd) in ("deny", "ask")


@pytest.mark.parametrize("raw", ["not json", "[]", '{"tool_name": "Write"}', '{"tool_name": "Write", "tool_input": {}}'])
def test_hook_fails_closed_on_malformed_input(project, raw):
    import subprocess
    import sys

    from conftest import HOOK

    root = project()
    r = subprocess.run([sys.executable, "-I", "-B", str(HOOK)], input=raw, text=True, capture_output=True, env={"CLAUDE_PROJECT_DIR": str(root)}, check=False)
    assert r.returncode == 2


def test_hook_agent_id_contract(project):
    """Payload shape per the Claude Code hooks reference: agent_id/agent_type present only inside subagents."""
    root = project("stage/0007-spec")
    main_session = hook(root, path="docs/specs/0007-demo/SPEC-0007.md")
    subagent = hook(root, path="docs/specs/0007-demo/INT-0007.md", agent=AUTHOR)
    assert main_session == "allow" and subagent == "deny"


def test_hook_denies_agent_type_without_agent_id(project):
    root = project("stage/0007-spec")
    assert hook(root, path="docs/specs/0007-demo/SPEC-0007.md", extra={"agent_type": AUTHOR}) == "deny"


def test_hook_denies_subagent_shell(project):
    assert hook(project(), tool="Bash", command="ls", agent=AUTHOR) == "deny"


def test_stage_refuses_unsafe_permission_mode(project):
    assert hook(project(), path="api/app/main.py", extra={"permission_mode": "bypassPermissions"}) == "deny"


def test_hook_logs_authz_events(project):
    root = project("stage/0007-spec")
    hook(root, path="docs/specs/0007-demo/TRACE-0007.md")
    hook(root, path="stages.yml")
    events = [json.loads(x)["event"] for x in (root / ".claude/stage-log.jsonl").read_text().splitlines()]
    assert events == ["authz.denied", "authz.ask"]


@pytest.mark.parametrize(
    "p", [".Claude/settings.json", "claude.md", "Stages.yml", ".GITHUB/workflows/x.yml", "docs/specs/0007-demo/trace-0007.md"]
)
def test_hook_case_variants_are_protected(project, p):
    assert hook(project("stage/0007-spec"), path=p) in ("ask", "deny")


@pytest.mark.parametrize("p", [".git/hooks/pre-commit", ".mcp.json", ".envrc", ".vscode/settings.json"])
def test_hook_asks_for_code_running_config(project, p):
    assert hook(project(), path=p) == "ask"


def test_hook_denies_ask_class_outside_default_mode(project):
    root = project()
    for mode in ("auto", "acceptEdits", "dontAsk"):
        assert hook(root, path="stages.yml", extra={"permission_mode": mode}) == "deny", mode
        assert hook(root, tool="Bash", command="gh pr merge 3", extra={"permission_mode": mode}) == "deny", mode


def test_hook_author_scope_ignores_uncommitted_step_edits(project):
    root = project("stage/0007-code")
    plan = root / "docs/specs/0007-demo/PLAN-0007.md"
    plan.write_text(plan.read_text() + "| D-02 | `Makefile` | SR-002 | `test_y` |\n")  # edited in the working tree only
    assert hook(root, path="Makefile", agent=AUTHOR) == "deny"


def test_hook_author_scope_takes_committed_step_updates(project):
    """techmerio #116: a `## Repo:` row the main session committed on the stage branch counts (no new design review)."""
    root = project("stage/0007-code")
    plan = root / "docs/specs/0007-demo/PLAN-0007.md"
    plan.write_text(plan.read_text() + "| D-02 | `Makefile` | SR-002 | `test_y` |\n")
    subprocess.run(["git", "-C", str(root), "commit", "-qam", "steps", "--no-verify"], check=True, capture_output=True)
    assert hook(root, path="Makefile", agent=AUTHOR) == "allow"


def test_hook_author_scope_uses_repo_name_from_stages_yml(project):
    """Kit extraction: the PLAN section is the one named by `repo:` in stages.yml on the feature branch."""
    root = project("stage/0007-code")
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)  # noqa: E731
    git("checkout", "-q", "feature/0007-demo")
    (root / "stages.yml").write_text("repo: other-app\n")
    git("commit", "-qam", "rename")
    git("checkout", "-q", "stage/0007-code")
    assert hook(root, path="api/app/main.py", agent=AUTHOR) == "deny"  # no "## Repo: other-app" section
    git("checkout", "-q", "feature/0007-demo")
    (root / "stages.yml").write_text("version: 1\n")
    git("commit", "-qam", "no repo")
    git("checkout", "-q", "stage/0007-code")
    assert hook(root, path="api/app/main.py", agent=AUTHOR) == "deny"  # missing name: fail-closed


def test_hook_redacts_secrets_in_prompts(project):
    import json

    root = project()
    hook(root, tool="Bash", command="GH_TOKEN=ghp_secretvalue gh pr merge 5")
    detail = json.loads((root / ".claude/stage-log.jsonl").read_text().splitlines()[-1])["detail"]
    assert "ghp_secretvalue" not in detail


def test_hook_main_session_writes_scratch_in_repo(project):
    """The skill keeps reviewer output in .stage-tmp/ (git-ignored), never outside the repo."""
    root = project()
    for mode in ("default", "acceptEdits"):
        assert hook(root, path=".stage-tmp/spec-security-requirements-auditor.json", extra={"permission_mode": mode}) == "allow"


PY = ".venv/bin/python3 -I -B"
SKILL_COMMANDS = [  # every command the stage skill runs, one per Bash call (keep in sync with SKILL.md)
    f"{PY} scripts/appsec_checkout.py",
    f"{PY} scripts/stage_step.py start --change 0007 --slug demo --stage spec",
    f"{PY} scripts/stage_step.py review --change 0007 --stage spec --round 1 security-architect=.stage-tmp/spec-security-architect.json"
    " spec-completeness=.stage-tmp/spec-spec-completeness.json",
    f"{PY} scripts/stage_step.py report --change 0007 --stage spec",
    f"{PY} scripts/stage_step.py ship --change 0007 --stage spec --title 'SPEC-0007: spec stage'",
    f"{PY} scripts/stage_step.py final --change 0007 --title '0007: demo'",
    f"{PY} scripts/stage_step.py final --change 0007 --title '0007: demo' --issue 31",
    "gh issue view 31 --json title,body",
    f"{PY} scripts/preflight.py --slug demo --change 0007",
    f"{PY} scripts/stage_log.py stage.start success change=0007 stage=spec",
    "git checkout -b feature/0007-demo main",
    "git checkout -b stage/0007-spec",
    "git diff --name-only feature/0007-demo...HEAD",
    "git diff feature/0007-demo...HEAD -- api/app/main.py",
    f"{PY} .appsec-baseline/stage/structure.py .claude/skills/stage/templates/SPEC.md docs/specs/0007-demo/SPEC-0007.md",
    f"{PY} .appsec-baseline/stage/validate.py output .stage-tmp/spec-security-architect.json",
    f"{PY} .appsec-baseline/gate/security_gate.py --repo dogs-app --exceptions security/exceptions.yml"
    " --reviewer security-architect=.stage-tmp/spec-security-architect.json",
    f"{PY} .appsec-baseline/stage/write_artifact.py .stage-tmp/spec-security-architect.json . docs/specs/0007-demo/THREAT-0007.md",
    f"{PY} .appsec-baseline/stage/hash.py docs/specs/0007-demo/SPEC-0007.md",
    f"{PY} .appsec-baseline/stage/crosscheck.py docs/specs/0007-demo/TRACE-0007.md docs/specs/0007-demo/THREAT-0007.md"
    " docs/specs/0007-demo/PLAN-0007.md",
    f"{PY} .appsec-baseline/stage/validate.py report docs/specs/0007-demo/reviews/SPEC-0007.security-architect.json",
    "make fmt",
    "make test",
    "git add -A",
    "git commit -m 'SPEC-0007: spec stage'",
    "git push -u origin stage/0007-spec",
    "git merge main",
    "gh pr create --base feature/0007-demo --title 'SPEC-0007' --body 'spec stage'",
    "gh pr checks --watch",
    "gh run view 123 --log-failed",
    'gh issue list --state open --search "security-finding: SR-005 in:title"',
    'gh issue create --title "security-finding: SR-005 error body format" --body-file .stage-tmp/issue-AUD-002.md',
    f"{PY} scripts/final_pr_body.py main > .stage-tmp/body.md",
    "gh pr create --base main --head feature/0007-demo --body-file .stage-tmp/body.md",
]
SESSION_WRITES = [
    ".stage-tmp/spec-security-architect.json",
    ".stage-tmp/issue-AUD-002.md",
    "security/exceptions.yml",
    "docs/specs/0007-demo/decisions.md",
    "docs/specs/0007-demo/reviews/SPEC-0007.security-architect.json",
]


@pytest.mark.parametrize("cmd", SKILL_COMMANDS)
def test_hook_allows_every_skill_command_in_accept_edits(project, cmd):
    """Dry run of the stage skill (2026-10-30): no command it uses may be blocked after the intent stage."""
    assert hook(project("stage/0007-spec"), tool="Bash", command=cmd, extra={"permission_mode": "acceptEdits"}) == "allow"


@pytest.mark.parametrize("path", SESSION_WRITES)
def test_hook_allows_every_session_write_in_accept_edits(project, path):
    assert hook(project("stage/0007-spec"), path=path, extra={"permission_mode": "acceptEdits"}) == "allow"


def test_hook_allows_author_stage_file_in_accept_edits(project):
    root = project("stage/0007-spec")
    assert hook(root, path="docs/specs/0007-demo/SPEC-0007.md", agent=AUTHOR, extra={"permission_mode": "acceptEdits"}) == "allow"


def test_hook_refuses_reads_outside_the_repo(project):
    """Change 0003: the author read .../sdlc-lab/.appsec-baseline/... (dogs-app/ dropped) and the owner got a prompt."""
    root = project("stage/0007-spec")
    outside = str(root.parent.parent / ".appsec-baseline/requirements/security-requirements.md")
    for tool in ("Read", "Grep", "Glob"):
        assert hook(root, tool=tool, path=outside, agent=AUTHOR) == "deny", tool
        assert hook(root, tool=tool, path=outside) == "deny", tool
        assert hook(root, tool=tool, path=str(root / "docs/specs/0007-demo/PLAN-0007.md"), agent=AUTHOR) == "allow", tool
    assert hook(root, tool="Read", path="docs/specs/0007-demo/PLAN-0007.md", agent="security-architect") == "allow"
    import os
    import re

    own = os.path.join(os.path.realpath("/tmp"), f"claude-{os.getuid()}", re.sub(r"[^A-Za-z0-9-]", "-", str(root.resolve())))
    tmp = own + "/s1/tasks/b1.output"  # where Claude Code writes this repo's background command output
    assert hook(root, tool="Read", path=tmp) == "allow"  # the session reads it
    assert hook(root, tool="Read", path=tmp, agent=AUTHOR) == "deny"
    for other in ("/tmp/other-app/secret.txt", f"/tmp/claude-{os.getuid()}/-Users-someone-else/s/tasks/x.output"):
        assert hook(root, tool="Read", path=other) == "deny", other  # the rest of /tmp stays closed


def test_hook_refuses_absolute_glob_outside_the_repo(project):
    import json
    import subprocess
    import sys

    from conftest import HOOK

    root = project()
    for pattern, want in ((f"{root.parent.parent}/**/*.md", 2), (f"{root}/docs/**/*.md", 0), ("**/*.md", 0)):
        event = {"tool_name": "Glob", "tool_input": {"pattern": pattern}, "cwd": str(root), "permission_mode": "acceptEdits",
                 "agent_id": "a1", "agent_type": AUTHOR}
        r = subprocess.run([sys.executable, "-I", "-B", str(HOOK)], input=json.dumps(event), text=True, capture_output=True,
                           env={"CLAUDE_PROJECT_DIR": str(root), "PATH": "/usr/bin:/bin"}, check=False)
        assert r.returncode == want, pattern


def test_hook_usage_pause_stops_runner_sessions_only(project, tmp_path):
    """SPEC-A2: while the runner's pause flag exists, its sessions (and their subagents) get every tool call refused."""
    root, flag = project("stage/0007-spec"), tmp_path / "pause"
    env = {"SDLC_RUNNER_PAUSE": str(flag)}
    assert hook(root, path="docs/specs/0007-demo/decisions.md", env=env) == "allow"
    flag.write_text("{}")
    assert hook(root, path="docs/specs/0007-demo/decisions.md", env=env) == "deny"
    assert hook(root, tool="Bash", command="git status", agent=AUTHOR, env=env) == "deny"
    assert hook(root, path="docs/specs/0007-demo/SPEC-0007.md") == "allow"  # the owner's own sessions keep working


def test_hook_reviewer_writes_only_its_result_file(project):
    """SPEC-A4: reviewers write their own result file; nothing else."""
    root = project("stage/0007-spec")
    assert hook(root, path=".stage-tmp/spec-security-architect.json", agent="appsec-review:security-architect") == "allow"
    assert hook(root, path=".stage-tmp/spec-spec-completeness.json", agent="spec-completeness") == "allow"
    for p in (".stage-tmp/spec-author.json", ".stage-tmp/plan-security-architect.json", "docs/specs/0007-demo/SPEC-0007.md"):
        assert hook(root, path=p, agent="appsec-review:security-architect") == "deny", p


def test_hook_read_scope_per_stage(project):
    """SPEC-A4 4.3: no code at intent/spec; selected requirements after intent; no other change's documents."""
    spec = project("stage/0007-spec")
    assert hook(spec, tool="Read", path="api/app/main.py", agent=AUTHOR) == "deny"
    assert hook(spec, tool="Glob", path=None, agent=AUTHOR, extra={"tool_input": {"pattern": "{api,web}/**/*.py"}}) == "deny"
    assert hook(spec, tool="Read", path="docs/architecture.md", agent=AUTHOR) == "allow"
    assert hook(spec, tool="Read", path=".appsec-baseline/requirements/security-requirements.md", agent=REVIEWER) == "deny"
    assert hook(spec, tool="Read", path="docs/specs/0003-old/SPEC-0003.md", agent=REVIEWER) == "deny"
    assert hook(spec, tool="Read", path="api/app/main.py") == "allow"  # the owner's own session is not limited


def test_hook_read_scope_plan_stage_reads_code(project):
    assert hook(project("stage/0007-plan"), tool="Read", path="api/app/main.py", agent=AUTHOR) == "allow"


def test_hook_runner_sessions_dont_explore(project, tmp_path):
    root, env = project("stage/0007-spec"), {"SDLC_RUNNER_PAUSE": str(tmp_path / "no-flag")}
    for c in ("find . -name x", "ls docs", "cat stages.yml", "sleep 1"):
        assert hook(root, tool="Bash", command=c, env=env) == "deny", c
    assert hook(root, tool="Bash", command="git status --short", env=env) == "allow"
    assert hook(root, tool="Bash", command="ls docs") == "allow"  # interactive sessions keep their allow list


def test_hook_runner_main_session_doesnt_edit(project, tmp_path):
    """lab-admin #47: #59's main sessions edited the spec (36 times), the plan and tests themselves; authors do that."""
    env = {"SDLC_RUNNER_PAUSE": str(tmp_path / "no-flag")}
    root = project("stage/0007-code")
    for p in ("docs/specs/0007-x/SPEC-0007.md", "docs/specs/0007-x/PLAN-0007.md", "api/tests/test_a.py", "api/app/a.py"):
        assert hook(root, path=p, env=env) == "deny", p
        assert hook(root, path=p) == "allow", p  # interactive sessions unchanged
    for p in ("docs/specs/0007-x/decisions.md", ".stage-tmp/questions.md", ".github/workflows/ci.yml"):
        assert hook(root, path=p, env=env) == "allow", p


def test_hook_runner_sessions_never_poll(project, tmp_path):
    """Waiting is one blocking call: no Monitor, no background shell in runner sessions; settings give Bash 10 minutes."""
    root, env = project("stage/0007-code"), {"SDLC_RUNNER_PAUSE": str(tmp_path / "no-flag")}
    bg = {"tool_input": {"command": "make test", "run_in_background": True}}
    assert hook(root, tool="Monitor", env=env) == "deny"
    assert hook(root, tool="Bash", extra=bg, env=env) == "deny"
    assert hook(root, tool="Bash", command="make test", env=env) == "allow"
    s = json.loads((Path(__file__).parents[2] / ".claude/settings.json").read_text())
    assert s["env"]["BASH_DEFAULT_TIMEOUT_MS"] == "600000" and "Monitor" in s["hooks"]["PreToolUse"][0]["matcher"]


def test_hook_step_scope_narrows_author_writes(project):
    """SPEC-A6 4.2: with a step file, the author writes only that step's files; it never widens the plan."""
    root = project("stage/0007-code")
    (root / ".stage-tmp").mkdir()
    (root / ".stage-tmp/0007-step.json").write_text(json.dumps({"id": "D-01", "files": ["api/app/a.py", "Makefile"]}))
    assert hook(root, path="api/app/a.py", agent=AUTHOR) == "allow"
    assert hook(root, path="api/app/b.py", agent=AUTHOR) == "deny"  # in the plan, not in this step
    assert hook(root, path="api/tests/test_a.py", agent=AUTHOR) == "deny"  # another step's tests
    assert hook(root, path="Makefile", agent=AUTHOR) == "deny"  # in the step file, not in the reviewed plan
    (root / ".stage-tmp/0007-step.json").write_text("not json")
    assert hook(root, path="api/app/a.py", agent=AUTHOR) == "deny"  # unreadable: fail closed


def test_hook_step_author_reads_its_step_not_the_documents(project):
    root = project("stage/0007-code")
    assert hook(root, tool="Read", path="docs/specs/0007-demo/SPEC-0007.md", agent=AUTHOR) == "allow"  # no step: as before
    (root / ".stage-tmp").mkdir()
    (root / ".stage-tmp/0007-step.json").write_text(json.dumps({"id": "D-01", "files": ["api/app/a.py"]}))
    for p in ("SPEC-0007.md", "PLAN-0007.md", "TRACE-0007.md"):
        assert hook(root, tool="Read", path=f"docs/specs/0007-demo/{p}", agent=AUTHOR) == "deny", p
    assert hook(root, tool="Read", path=".stage-tmp/0007-step.json", agent=AUTHOR) == "allow"
    assert hook(root, tool="Read", path="docs/specs/0007-demo/SPEC-0007.md") == "allow"  # main session unchanged


# --- two-stage process (owner decision 2026-12-17) ---------------------------------------------------------------------

RUNNER = {"SDLC_RUNNER_PAUSE": "/nonexistent/pause"}


def test_hook_author_runs_only_fmt_and_its_own_tests(project):
    root = project("stage/0007-code")
    for cmd in ("make fmt", 'make test-files FILES="api/tests/test_a.py api/tests/test_b.py"', "make test-files FILES=api/tests/test_a.py"):
        assert hook(root, tool="Bash", command=cmd, agent=AUTHOR) == "allow", cmd
    for cmd in ("make test", "git push origin x", 'make test-files FILES="a.py"; rm -rf x', "make fmt && curl x",
                'make test-files FILES="$(cat ~/.ssh/id_rsa)"', "ls api", 'make test-files FILES="-p evil api/tests/x.py"',
                "make test-files FILES=--basetemp=api", 'make test-files FILES="api/../x.py"', "make test-files FILES=api/tests/x.txt"):
        assert hook(root, tool="Bash", command=cmd, agent=AUTHOR) == "deny", cmd
    assert hook(root, tool="Bash", command="make fmt", agent=REVIEWER) == "deny"  # reviewers run nothing


def test_hook_main_session_writes_its_design_in_runner_sessions(project):
    root = project("stage/0007-design")
    assert hook(root, path="docs/specs/0007-demo/DESIGN-0007.md", env=RUNNER) == "allow"
    assert hook(root, path="docs/specs/0007-demo/DESIGN-0008.md", env=RUNNER) == "deny"  # another change's number
    assert hook(root, path="docs/specs/0007-demo/TRACE-0007.md", env=RUNNER) == "deny"  # only write_artifact.py
    assert hook(root, path="api/app/main.py", env=RUNNER) == "deny"  # code is the author's
    assert hook(root, path="docs/specs/0007-demo/DESIGN-0007.md", agent=AUTHOR) == "allow"  # stage file, if ever used


def test_hook_code_scope_comes_from_the_design_steps(project):
    root = project("stage/0007-code")
    ch = root / "docs/specs/0007-demo"
    (ch / "PLAN-0007.md").unlink()
    (ch / "DESIGN-0007.md").write_text(
        "# DESIGN-0007\n## Behaviour\n1. x\n## Repo: dogs-app\n| # | Files | Implements | Tests |\n|---|---|---|---|\n"
        "| D-01 | `api/app/store.py` | SR-001 | `test_x` |\n"
    )
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "design", "--no-verify"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "branch", "-f", "feature/0007-demo"], check=True, capture_output=True)
    assert hook(root, path="api/app/store.py", agent=AUTHOR) == "allow"
    assert hook(root, path="api/app/other.py", agent=AUTHOR) == "deny"
