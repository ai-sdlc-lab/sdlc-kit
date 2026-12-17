import json

import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import stage_step  # noqa: E402


def f(**over):
    return {"id": "AUD-001", "severity": "medium", "sr_ref": "SR-004", "file": "docs/x.md", "line": 3,
            "evidence": "Headers are missing from the error responses.", "recommendation": "Add them."} | over


def test_report_findings_maps_gate_statuses():
    doc = {"findings": [f(id="A-001", severity="low"), f(id="A-002", severity="high"), f(id="A-003", pre_existing=True),
                        f(id="A-004")]}
    st = {"A-001": {"status": "carried"}, "A-002": {"status": "escalate"}, "A-003": {"status": "deferred"},
          "A-004": {"status": "accepted-risk", "exception": "EXC-002"}}
    keep, unreviewed = stage_step.report_findings(doc, st)
    got = {k["id"]: (k["status"], k.get("exception"), k.get("pre_existing")) for k in keep}
    assert got == {"A-001": ("carried", None, None), "A-002": ("open", None, None), "A-003": ("deferred", None, True),
                   "A-004": ("accepted-risk", "EXC-002", None)}
    assert unreviewed == [] and "recommendation" not in keep[0]


def test_one_review_medium_is_fixed_not_rereviewed():
    """SPEC-A3: a low/medium finding goes to the author once; no second review, no exception, listed in the final PR."""
    keep, unreviewed = stage_step.report_findings({"findings": [f(summary="headers missing")]},
                                                  {"AUD-001": {"status": "escalate"}})
    assert keep == []
    assert unreviewed == [{"id": "AUD-001", "severity": "medium", "sr_ref": "SR-004", "file": "docs/x.md", "line": 3,
                           "summary": "headers missing"}]


def test_one_review_round_rules():
    """SPEC-A3: round 1 for all; round 2 only re-checks a reviewer's high/critical findings; no round 3."""
    state = {"security-architect": {"recheck": ["ARC-001"]}, "spec-completeness": {"recheck": []}}
    assert stage_step.round_errors(1, ["spec-completeness"], {}, 2) == []
    assert stage_step.round_errors(2, ["security-architect"], state, 2) == []
    assert "only for re-checking" in stage_step.round_errors(2, ["spec-completeness"], state, 2)[0]
    assert "only for re-checking" in stage_step.round_errors(2, ["security-code-reviewer"], state, 2)[0]
    assert "at most 2" in stage_step.round_errors(3, ["security-architect"], state, 2)[0]


def test_stage_prs_never_target_main():
    assert stage_step.base_ok("feature/0003-x", "0003")
    for base in ("main", "feature/0004-x", "stage/0003-spec", "feature/0003"):
        assert not stage_step.base_ok(base, "0003"), base


def test_models_come_from_agent_files():
    assert stage_step.model_of("author") == "claude-sonnet-5-5"
    assert stage_step.model_of("security-architect").startswith("claude-")


def test_bad_change_or_slug_rejected(capsys):
    assert stage_step.main(["start", "--change", "12", "--slug", "x-y", "--stage", "intent"]) == 1
    assert stage_step.main(["start", "--change", "0003", "--slug", "Bad;rm", "--stage", "intent"]) == 1


def test_final_accepts_issue_number():
    # parse through main's parser: a non-numeric issue is rejected before anything runs
    try:
        stage_step.main(["final", "--change", "0003", "--title", "x", "--issue", "abc"])
    except SystemExit as e:
        assert e.code == 2
    else:
        raise AssertionError("non-numeric --issue accepted")


def test_ship_uses_only_an_open_pr(monkeypatch):
    import subprocess

    calls = []

    def fake(*args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="[]", stderr="")

    monkeypatch.setattr(stage_step, "run", fake)
    assert stage_step.open_pr("stage/0003-intent") is None  # merged/closed PRs of an earlier attempt don't count
    assert calls[0][:6] == ("gh", "pr", "list", "--head", "stage/0003-intent", "--state") and "open" in calls[0]


def test_old_debt_from_an_earlier_round_is_kept():
    """Change 0003: SR-001 was reported as old debt in round 1, not repeated later, and lost."""
    old = f(id="AUD-001", severity="medium", sr_ref="SR-001", pre_existing=True, summary="invalid input returns 404 not 422")
    ledger = {stage_step.debt_key(old): old}
    later = [f(id="AUD-001", severity="low", sr_ref="NEW", evidence="A different finding that reuses the ID AUD-001.")]
    out = stage_step.with_ledger(later, ledger)
    assert [x["id"] for x in out] == ["AUD-001", "AUD-002"]
    assert out[1] | {} == out[1] and out[1]["status"] == "deferred" and out[1]["pre_existing"] and out[1]["sr_ref"] == "SR-001"
    assert stage_step.with_ledger([old | {"status": "deferred"}], ledger) == [old | {"status": "deferred"}]  # not doubled


def test_issue_title_uses_summary_or_a_clean_cut():
    assert stage_step.issue_title(f(sr_ref="SR-001", summary="invalid input returns 404 not 422")) == "security-finding: SR-001 invalid input returns 404 not 422"
    t = stage_step.issue_title(f(sr_ref="SR-024", evidence="word " * 40))
    assert len(t) <= 110 and t.endswith(" …") and "wor …" not in t


PLAN6 = ("## Repo: techmerio\n| # | Files | Implements | Uses | Tests |\n|---|---|---|---|---|\n"
         "| P-01 | `api/app/a.py`, `api/tests/test_a.py` | SR-004 | none | `test_a` |\n"
         "| P-02 | `api/app/b.py` | M-02 | `a.load(x) -> dict` (P-01) | `test_b` |\n")


@pytest.fixture
def plan6(tmp_path, monkeypatch):
    ch = tmp_path / "docs/specs/0009-x"
    ch.mkdir(parents=True)
    (ch / "THREAT-0009.md").write_text("| T-01 | M-02 | spoofed webhook | test_b |\n| T-02 | M-03 | other |\n")
    (tmp_path / "stages.yml").write_text("repo: techmerio\n")
    monkeypatch.setattr(stage_step, "ROOT", tmp_path)
    monkeypatch.setattr(stage_step, "TMP", tmp_path / ".stage-tmp")
    monkeypatch.setattr(stage_step, "plan_text", lambda c: PLAN6)
    return tmp_path


def test_step_lists_steps_and_per_step(plan6, capsys):
    stage_step.main(["step", "--change", "0009"])
    r = json.loads(capsys.readouterr().out)
    assert r["steps"] == ["P-01", "P-02"] and r["per_step"] is True


def test_step_writes_one_row_with_its_threat_lines(plan6, capsys):
    stage_step.main(["step", "--change", "0009", "--n", "P-02"])
    r = json.loads((plan6 / ".stage-tmp/0009-step.json").read_text())
    assert r["files"] == ["api/app/b.py"] and r["tests"] == ["test_b"]
    assert r["trace_threat"] == ["| T-01 | M-02 | spoofed webhook | test_b |"]
    assert "a.load(x) -> dict" in r["row"]
    stage_step.main(["step", "--change", "0009", "--clear"])
    assert not (plan6 / ".stage-tmp/0009-step.json").exists()


def test_step_old_plan_is_not_per_step(plan6, monkeypatch, capsys):
    monkeypatch.setattr(stage_step, "plan_text", lambda c: PLAN6.replace(" Uses |", "").replace("---|", "", 1))
    stage_step.main(["step", "--change", "0009"])
    assert json.loads(capsys.readouterr().out)["per_step"] is False


def test_start_keeps_a_begun_stage_branch(tmp_path, monkeypatch, capsys):
    """SPEC-A6 4.4: a fresh session after a pause runs start again; the stage branch and its commits stay."""
    import subprocess

    remote, root = tmp_path / "remote.git", tmp_path / "repo"
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, text=True).stdout  # noqa: E731
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git("config", "user.email", "t@example.org")
    git("config", "user.name", "t")
    (root / "docs/specs/0009-x").mkdir(parents=True)
    (root / "docs/specs/0009-x/INT-0009.md").write_text("x\n")
    git("add", "-A")
    git("commit", "-qm", "init")
    git("remote", "add", "origin", str(remote))
    git("checkout", "-q", "-b", "feature/0009-x")
    git("push", "-q", "origin", "main", "feature/0009-x")
    git("checkout", "-q", "-b", "stage/0009-code")
    (root / "a.py").write_text("done = 1\n")
    git("add", "a.py")
    git("commit", "-qm", "work before the pause")
    (root / "b.py").write_text("partial = 1\n")  # uncommitted, too
    git("checkout", "-q", "main")
    (root / "process.md").write_text("new process\n")  # main moved on (a process change) after the stage began
    git("add", "process.md")
    git("commit", "-qm", "process change on main")
    git("push", "-q", "origin", "main")
    monkeypatch.setattr(stage_step, "ROOT", root)
    monkeypatch.setattr(stage_step, "TMP", root / ".stage-tmp")
    monkeypatch.setattr(stage_step, "py", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(stage_step, "requirements", lambda c: root / ".stage-tmp/r.md")
    assert stage_step.main(["start", "--change", "0009", "--slug", "x", "--stage", "code"]) == 0
    assert git("rev-parse", "--abbrev-ref", "HEAD").strip() == "stage/0009-code"
    assert (root / "a.py").exists() and (root / "b.py").exists()
    assert "work before the pause" in git("log", "--oneline")
    assert (root / "process.md").exists()  # the stage runs on the current main's process (SPEC-A6 4.5)
    assert "process change on main" in git("log", "--oneline", "origin/feature/0009-x")


def test_start_stops_on_a_merge_conflict(tmp_path, monkeypatch, capsys):
    import subprocess

    remote, root = tmp_path / "remote.git", tmp_path / "repo"
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, text=True).stdout  # noqa: E731
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git("config", "user.email", "t@example.org")
    git("config", "user.name", "t")
    (root / "docs/specs/0009-x").mkdir(parents=True)
    (root / "f.txt").write_text("base\n")
    git("add", "-A")
    git("commit", "-qm", "init")
    git("remote", "add", "origin", str(remote))
    git("checkout", "-q", "-b", "feature/0009-x")
    (root / "f.txt").write_text("feature\n")
    git("commit", "-qam", "feature edit")
    git("checkout", "-q", "main")
    (root / "f.txt").write_text("main\n")
    git("commit", "-qam", "main edit")
    git("push", "-q", "origin", "main", "feature/0009-x")
    monkeypatch.setattr(stage_step, "ROOT", root)
    monkeypatch.setattr(stage_step, "py", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    assert stage_step.main(["start", "--change", "0009", "--slug", "x", "--stage", "plan"]) == 1
    assert "merge" in json.loads(capsys.readouterr().out)["errors"][0]
    assert git("status", "--porcelain") == ""  # merge aborted, nothing half-merged


def test_split_opens_parts_in_order_blocked_and_closes_the_issue(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(stage_step, "TMP", tmp_path)
    parts = [{"title": f"part {i}", "body": "## What and why\nx"} for i in (1, 2, 3)]
    (tmp_path / "design-intent-readiness.json").write_text(json.dumps({"ready": False, "split": {"approved": False, "parts": parts}}))
    assert stage_step.main(["split", "--issue", "9"]) == 1  # not approved by the owner: nothing opened
    (tmp_path / "design-intent-readiness.json").write_text(json.dumps({"ready": False, "split": {"approved": True, "parts": parts}}))
    calls, num = [], iter(range(20, 30))

    def fake(*args, **kw):
        calls.append(args)
        stdout = f"https://github.com/o/r/issues/{next(num)}" if args[:3] == ("gh", "issue", "create") else "555"
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(stage_step, "run", fake)
    assert stage_step.main(["split", "--issue", "9"]) == 0
    blocked = [c[4] for c in calls if "-X" in c]
    assert blocked == ["repos/{owner}/{repo}/issues/21/dependencies/blocked_by", "repos/{owner}/{repo}/issues/22/dependencies/blocked_by"]
    assert any(c[:4] == ("gh", "issue", "close", "9") for c in calls)
    assert any(c[:4] == ("gh", "issue", "edit", "9") and "split" in c for c in calls)


def test_ship_says_why_ci_is_red_without_job_logs(monkeypatch):
    """#59: job logs were unreadable in the sandbox and ship returned nothing; reasons come from the API."""
    import subprocess

    def fake(*args, **kw):
        out = ""
        if "check-runs/153/annotations" in " ".join(args):
            out = "api/app/x.py:2 E501 Line too long (111 > 110)\n.github:1 Process completed with exit code 1.\n"
        elif "issues/81/comments" in " ".join(args):
            out = "<!-- appsec-verify -->\n### verify: failed\n- named tests: test_x: not found\n"
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(stage_step, "run", fake)
    why = stage_step.why_failed("81", [{"name": "api: lint", "link": "https://github.com/o/r/actions/runs/9/job/153"}])
    assert why == {"api: lint": ["api/app/x.py:2 E501 Line too long (111 > 110)"],
                   "verify comment": ["named tests: test_x: not found"]}


def test_start_design_uses_a_feature_branch_that_exists_only_on_github(tmp_path, monkeypatch, capsys):
    """Rehearsal 2026-12-17: a clone without the local branch created it again from main and the push was refused."""
    import subprocess

    remote, root = tmp_path / "remote.git", tmp_path / "repo"
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, text=True).stdout  # noqa: E731
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git("config", "user.email", "t@example.org")
    git("config", "user.name", "t")
    (root / "docs/specs/0009-x").mkdir(parents=True)
    (root / "docs/specs/0009-x/DESIGN-0009.md").write_text("x\n")
    git("add", "-A")
    git("commit", "-qm", "init")
    git("remote", "add", "origin", str(remote))
    git("push", "-q", "origin", "main")
    git("checkout", "-q", "-b", "feature/0009-x")
    (root / "on-feature.md").write_text("only on the feature branch\n")
    git("add", "-A")
    git("commit", "-qm", "feature work")
    git("push", "-q", "origin", "feature/0009-x")
    git("checkout", "-q", "main")
    git("branch", "-D", "feature/0009-x")  # gone locally, still on GitHub
    monkeypatch.setattr(stage_step, "ROOT", root)
    monkeypatch.setattr(stage_step, "TMP", root / ".stage-tmp")
    monkeypatch.setattr(stage_step, "py", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(stage_step, "requirements", lambda c: root / ".stage-tmp/r.md")
    assert stage_step.main(["start", "--change", "0009", "--slug", "x", "--stage", "design"]) == 0
    assert git("rev-parse", "--abbrev-ref", "HEAD").strip() == "stage/0009-design"
    assert (root / "on-feature.md").exists()  # built on GitHub's feature branch, not a new one from main
