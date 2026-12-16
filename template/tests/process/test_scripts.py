import json
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import final_pr_body
import lock_check
import preflight
import stage_log


def _git(root, *a):
    return subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, text=True).stdout.strip()


def _checkout(tmp_path):
    co = tmp_path / "co"
    co.mkdir()
    _git(co, "init", "-q")
    _git(co, "config", "user.email", "t@example.org")
    _git(co, "config", "user.name", "t")
    (co / "a.txt").write_text("a")
    _git(co, "add", "-A")
    _git(co, "commit", "-qm", "x")
    return co, _git(co, "rev-parse", "HEAD")


def test_lock_check_fails_on_dirty_or_mismatched_checkout(tmp_path):
    co, sha = _checkout(tmp_path)
    assert lock_check.problems(co, sha) == []
    assert lock_check.problems(co, "0" * 40)
    (co / "a.txt").write_text("changed")
    assert lock_check.problems(co, sha)


def test_lock_check_detects_ignored_files(tmp_path):
    co, sha = _checkout(tmp_path)
    (co / ".gitignore").write_text("*.pyc\n")
    _git(co, "add", ".gitignore")
    _git(co, "commit", "-qm", "ignore")
    sha = _git(co, "rev-parse", "HEAD")
    (co / "gate.cpython.pyc").write_text("planted")
    assert lock_check.problems(co, sha)


def test_lock_check_script_outside_checkout():
    assert lock_check.CHECKOUT not in lock_check.Path(lock_check.__file__).resolve().parents


def test_appsec_checkout_at_lock_sha():
    assert lock_check.problems() == []  # the test run's .appsec-baseline/ is at the lock and clean


def test_stage_refuses_while_aws_admin_logged_in():
    ok = lambda *a, **k: SimpleNamespace(returncode=0, stdout="{}", stderr="")  # noqa: E731
    assert any("aws logout" in e for e in preflight.aws_problems(env={}, run=ok))
    gone = lambda *a, **k: SimpleNamespace(returncode=255, stdout="", stderr="Error: Token has expired")  # noqa: E731
    assert preflight.aws_problems(env={}, run=gone) == []
    odd = lambda *a, **k: SimpleNamespace(returncode=255, stdout="", stderr="Could not connect to the endpoint URL")  # noqa: E731
    assert preflight.aws_problems(env={}, run=odd)  # a network error is not proof of logout


def test_stage_preflight_rejects_aws_env_credentials():
    gone = lambda *a, **k: SimpleNamespace(returncode=255, stdout="", stderr="Unable to locate credentials")  # noqa: E731
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        assert preflight.aws_problems(env={k: "x"}, run=gone)


def test_stage_rejects_unsafe_slug():
    assert preflight.slug_ok("local-stage-loop")
    for bad in ("x;curl evil", "Upper", "a--b", "ab", "a-b-c-d-e-f", "-lead", "a" * 41, "$(id)"):
        assert not preflight.slug_ok(bad), bad


def test_stage_log_retention_30_days(tmp_path):
    log = tmp_path / "l.jsonl"
    old = (datetime.now(UTC) - timedelta(days=31)).isoformat().replace("+00:00", "Z")
    log.write_text(json.dumps({"ts": old}) + "\nnot json\n")
    stage_log.write("stage.start", "success", log=log, change="0007")
    assert stage_log.prune(log) == 1  # the old entry; the unparsable line is kept as evidence
    assert len(log.read_text().splitlines()) == 2


def test_log_events_have_required_fields_and_no_secrets(tmp_path):
    rec = stage_log.write("authz.denied", "denied", log=tmp_path / "l.jsonl", detail="a\n::add-mask::x")
    assert all(k in rec for k in stage_log.REQUIRED) and "\n" not in rec["detail"] and not rec["detail"].startswith("::")


def test_final_pr_body_lists_protected_changes(tmp_path):
    rep = tmp_path / "docs/specs/0007-x/reviews"
    rep.mkdir(parents=True)
    (rep / "CODE-0007.security-code-reviewer.json").write_text(
        json.dumps({"reviewer": "security-code-reviewer", "findings": [{"id": "SCR-001", "sr_ref": "SR-004", "exception": "EXC-002"}]})
    )
    paths = [".github/workflows/security.yml", "api/app/main.py", "stages.yml", "docs/specs/0007-x/reviews/CODE-0007.security-code-reviewer.json"]
    body = final_pr_body.body(paths, root=tmp_path, diff_text="uses: x/verify.yml@abc")
    assert "`.github/workflows/security.yml`" in body and "`stages.yml`" in body and "api/app/main.py" not in body
    assert "Exceptions used by reviews: EXC-002" in body and "verifier pin" in body
    assert body.startswith("## ✅ Nothing for you to decide") and "<details><summary>Protected files changed (2)" in body


def test_final_pr_body_lists_renamed_protected_files_and_codeowners_paths(tmp_path):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/CODEOWNERS").write_text("/infra/ @o\n/docs/specs/**/THREAT-*.md @o\n")
    paths = ["infra/main.tf", "docs/specs/0007-x/THREAT-0007.md", "api/.semgrepignore", "Makefile", "web/src/a.ts"]
    body = final_pr_body.body(paths, root=tmp_path)
    for p in paths[:4]:
        assert p in body
    assert "web/src/a.ts" not in body
    assert "`a`b`" not in final_pr_body.body(["infra/a`b"], root=tmp_path)


def test_stage_log_rejects_field_overrides(tmp_path):
    import pytest

    for k in ("event", "outcome", "ts", "service", "version", "level"):
        with pytest.raises((ValueError, TypeError)):
            stage_log.write("gate.allow", "success", log=tmp_path / "l.jsonl", **{k: "forged"})


def test_stage_log_prune_keeps_unparsable_lines(tmp_path):
    log = tmp_path / "l.jsonl"
    log.write_bytes(b"garbage\xff\n")
    stage_log.prune(log)
    assert "garbage" in log.read_text(errors="replace")


def test_preflight_hook_self_test_passes():
    assert preflight.hook_self_test() == []
    assert preflight.settings_problems() == []


def test_stage_log_prune_survives_naive_timestamps(tmp_path):
    log = tmp_path / "l.jsonl"
    log.write_text(json.dumps({"ts": "2026-01-01T00:00:00"}) + "\n")
    stage_log.prune(log)
    assert "2026-01-01" in log.read_text()


def test_final_pr_body_lists_code_running_config(tmp_path):
    body = final_pr_body.body([".mcp.json", ".vscode/tasks.json", ".envrc"], root=tmp_path)
    assert ".mcp.json" in body and ".vscode/tasks.json" in body and ".envrc" in body


def test_final_pr_body_starts_with_what_the_owner_decides(tmp_path):
    ch = tmp_path / "docs/specs/0007-x"
    (ch / "reviews").mkdir(parents=True)
    (ch / "reviews/CODE-0007.security-code-reviewer.json").write_text(
        json.dumps({"reviewer": "security-code-reviewer", "findings": [
            {"id": "SCR-002", "severity": "high", "sr_ref": "SR-005", "file": "api/app/main.py", "evidence": "stack trace in 500", "status": "open"},
            {"id": "SCR-003", "severity": "high", "sr_ref": "SR-006", "file": "api/app/s3.py", "evidence": "no timeouts", "status": "deferred",
             "pre_existing": True, "issue": 31}]})
    )
    (ch / "decisions.md").write_text("# Decisions\n- spec: no Cache-Control (not required by SR-004)\n")
    (tmp_path / "security").mkdir()
    (tmp_path / "security/exceptions.yml").write_text(
        "- id: EXC-001\n  sr: [SR-002]\n  approved_by: owner\n- id: EXC-002\n  sr: [SR-004]\n  approved_by: agent\n"
    )
    paths = ["docs/specs/0007-x/reviews/CODE-0007.security-code-reviewer.json", "docs/specs/0007-x/decisions.md", "security/exceptions.yml"]
    body = final_pr_body.body(paths, root=tmp_path, base_exceptions="- id: EXC-001\n")
    top, handled = body.split("### Handled without you")
    assert top.startswith("## ❌ Not ready to merge: 2 decisions for you")
    assert "| 1 | SCR-002 (high, SR-005): stack trace in 500 in `api/app/main.py` |" in top
    assert "Exception EXC-002 added" in top and "EXC-001" not in top
    assert "no Cache-Control" not in body and "1 decision taken by the session" in handled  # counted and linked, not copied
    assert "1 old problem moved to issues: #31" in handled


def test_final_pr_body_lists_untracked_debt_and_open_questions(tmp_path):
    ch = tmp_path / "docs/specs/0007-x"
    (ch / "reviews").mkdir(parents=True)
    (ch / "reviews/SPEC-0007.security-requirements-auditor.json").write_text(json.dumps({"reviewer": "security-requirements-auditor", "findings": [
        {"id": "AUD-001", "severity": "medium", "sr_ref": "SR-001", "file": "x", "evidence": "e", "status": "deferred", "pre_existing": True, "issue": 65, "summary": "404 not 422"},
        {"id": "AUD-002", "severity": "info", "sr_ref": "SR-007", "file": "x", "evidence": "e", "status": "deferred", "pre_existing": True, "summary": "shared concurrency"}]}))
    (ch / "SPEC-0007.md").write_text("# SPEC-0007\n\n## Open questions for the owner\n\n- Is failure logging wanted?\n- None that block this change.\n\n## Other\n\n- not a question\n")
    paths = ["docs/specs/0007-x/reviews/SPEC-0007.security-requirements-auditor.json", "docs/specs/0007-x/SPEC-0007.md"]
    top, handled = final_pr_body.body(paths, root=tmp_path).split("### Handled without you")
    assert "1 old problem moved to issues: #65" in handled and "1 old low/info problem, no issue" in handled
    assert "| 1 | Is failure logging wanted? (SPEC-0007.md) |" in top and "not a question" not in top and "None that block" not in top


def test_final_pr_body_lists_fixed_not_rereviewed(tmp_path):
    """SPEC-A3: low/medium fixes without a second review are listed for the owner."""
    ch = tmp_path / "docs/specs/0007-x/reviews"
    ch.mkdir(parents=True)
    (ch / "SPEC-0007.unreviewed.json").write_text(json.dumps({"stage": "spec", "change": "0007", "fixed_not_rereviewed": [
        {"reviewer": "security-architect", "id": "ARC-004", "severity": "medium", "sr_ref": "SR-004", "file": "x",
         "line": 3, "summary": "headers missing"}]}))
    body = final_pr_body.body(["docs/specs/0007-x/reviews/SPEC-0007.unreviewed.json"], root=tmp_path)
    assert "1 finding fixed by the authors (low/medium, not re-reviewed): `reviews/`" in body
    assert "headers missing" not in body


def test_final_pr_body_table_cells_stay_in_their_row(tmp_path):
    """lab-admin #51: a question with '|' or backticks can't break the decisions table or turn into italics."""
    ch = tmp_path / "docs/specs/0007-x"
    ch.mkdir(parents=True)
    (ch / "SPEC-0007.md").write_text("# SPEC-0007\n\n## Open questions for the owner\n\n- Use `a` | `b`?\n")
    top = final_pr_body.body(["docs/specs/0007-x/SPEC-0007.md"], root=tmp_path).split("### Handled")[0]
    row = next(ln for ln in top.splitlines() if ln.startswith("| 1 |"))
    assert row.count("|") == 7 and "Use 'a' / 'b'?" in row


def test_junit_merge_refuses_entities_and_merges_suites(tmp_path):
    """Kit extraction: PR-controlled JUnit files are merged without DOCTYPE/entity parsing (Semgrep alert #12)."""
    import subprocess
    import sys

    from conftest import ROOT

    ok = tmp_path / "a.xml"
    ok.write_text('<testsuites><testsuite name="a"><testcase name="test_a"/></testsuite></testsuites>')
    bomb = tmp_path / "b.xml"
    bomb.write_text('<!DOCTYPE x [<!ENTITY e "e">]><testsuite name="b"><testcase name="&e;"/></testsuite>')
    out = tmp_path / "junit.xml"
    run = lambda *f: subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/junit_merge.py"), str(out), *map(str, f)])  # noqa: E731
    assert run(ok, bomb).returncode != 0
    assert run(ok).returncode == 0 and 'name="test_a"' in out.read_text()


def test_preflight_requires_the_sandbox(tmp_path):
    s = json.loads((preflight.ROOT / ".claude/settings.json").read_text())
    assert preflight.settings_problems() == []
    s["sandbox"]["allowUnsandboxedCommands"] = True
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text(json.dumps(s))
    assert any("sandbox must be enabled" in e for e in preflight.settings_problems(tmp_path))
    del s["sandbox"]
    (tmp_path / ".claude/settings.json").write_text(json.dumps(s))
    assert any("sandbox" in e for e in preflight.settings_problems(tmp_path))


def test_ci_errors_turns_test_failures_into_annotations():
    # ship reads these from GitHub's API; without them a failing test came back with no reason (rehearsal 12-16)
    from conftest import ROOT

    sh = ROOT / "scripts/ci_errors.sh"
    run = lambda c: subprocess.run(["bash", str(sh), "sh", "-c", c], capture_output=True, text=True)  # noqa: E731
    r = run('echo ok; echo "FAILED api/tests/t.py::test_x - assert 100% == 2"; exit 1')
    assert r.returncode == 1 and "::error::FAILED api/tests/t.py::test_x - assert 100%25 == 2" in r.stdout
    r = run("echo boom; exit 3")
    assert r.returncode == 3 and "::error::boom" in r.stdout
    r = run("echo fine")
    assert r.returncode == 0 and "::error::" not in r.stdout
