"""One call per step of the SDLC workflow, so the session makes few tool calls (2026-11-01).

Each subcommand runs a fixed sequence of the existing scripts and prints one short JSON result. The
session's history is re-read on every tool call, so fewer calls is the main saving. Merges only into
the change's feature branch, never into main.

  start  --change NNNN --slug S --stage STAGE              pre-flight, stage log, branches
  review --change NNNN --stage STAGE --round N R=FILE ...   validate reviewer outputs, gate (state in .stage-tmp/)
  report --change NNNN --stage STAGE                        one report per reviewer (deferred -> GitHub issue)
  ship   --change NNNN --stage STAGE --title T              commit, push, PR into the feature branch, CI, merge
  split  --issue N                                         open the approved part issues (readiness file), close N
  final  --change NNNN --title T [--issue N]                final PR into main (never merged here); closes issue N on merge
  next   --issue N                                         where the change for issue N stands: change, slug, next stage (SPEC-A4)

Run as `.venv/bin/python3 -I -B scripts/stage_step.py ...`.
"""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPSEC = ROOT / ".appsec-baseline"
TMP = ROOT / ".stage-tmp"
sys.path.insert(0, str(APPSEC / "stage"))
from common import PRODUCES, STAGE_PREFIX, artifact_hash, is_doc, load_yaml, sha256_file  # noqa: E402

CHANGE = re.compile(r"^[0-9]{4}$")
SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+){0,4}$")
CI_WAIT = 540  # seconds; under the 10-minute tool limit. "pending" means: run ship again.


def run(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)


def py(script: str, *args: str) -> subprocess.CompletedProcess:
    return run(sys.executable, "-I", "-B", script, *args)


def out(result: dict) -> int:
    print(json.dumps(result, indent=1))
    return 0 if result.get("ok") else 1


def folder(change: str) -> Path:
    hits = sorted((ROOT / "docs" / "specs").glob(f"{change}-*"))
    if not hits:
        raise SystemExit(f"no folder docs/specs/{change}-*")
    return hits[0]


def feature(change: str, slug: str | None = None) -> str:
    return f"feature/{change}-{slug or folder(change).name[5:]}"


def stage_order() -> tuple[str, ...]:
    """The stages in stages.yml, in order: design, code (two-stage process since 2026-12-17)."""
    return tuple(load_yaml(ROOT / "stages.yml")["stages"])


def change_doc(change: str, kinds: tuple[str, ...]) -> Path | None:
    """The first of the change's documents that exists, e.g. DESIGN before INT (changes from before keep theirs)."""
    for k in kinds:
        hits = sorted((ROOT / "docs" / "specs").glob(f"{change}-*/{k}-{change}.md"))
        if hits:
            return hits[0]
    return None


def model_of(reviewer: str) -> str:
    for p in (ROOT / ".claude/agents" / f"{reviewer}.md", APPSEC / "agents" / f"{reviewer}.md"):
        if p.is_file():
            m = re.search(r"^model:\s*(\S+)\s*$", p.read_text(), re.M)
            if m:
                return m.group(1)
    raise SystemExit(f"no agent file with a model for {reviewer}")


def state_path(change: str, stage: str) -> Path:
    return TMP / f"{change}-{stage}-state.json"


def load_state(change: str, stage: str) -> dict:
    p = state_path(change, stage)
    return json.loads(p.read_text()) if p.is_file() else {}


# --- start ---------------------------------------------------------------------------------------


def start(a) -> int:
    feat, stage_branch = feature(a.change, a.slug), f"stage/{a.change}-{a.stage}"
    run("git", "fetch", "--quiet", "origin")
    exists = any(run("git", "rev-parse", "--verify", "--quiet", ref).returncode == 0 for ref in (feat, f"origin/{feat}"))
    if a.stage in ("design", "intent") and not exists:  # a branch only on GitHub (another clone) is checked out below
        steps = [("git", "checkout", "main"), ("git", "pull", "--ff-only", "origin", "main"), ("git", "checkout", "-b", feat)]
    else:
        # Every stage runs on the current main's process (skill, hook, scripts, baseline lock), the same version as
        # the lab-wide runner: the feature branch takes main in at each stage start (SPEC-A6 4.5).
        steps = [("git", "checkout", feat), ("git", "pull", "--ff-only", "origin", feat),
                 ("git", "fetch", "--quiet", "origin", "main"), ("git", "merge", "--no-edit", "origin/main")]
    steps.append(("git", "push", "origin", feat))  # the stage PR needs it on GitHub; no -u: the sandbox blocks .git/config, so pulls name the branch
    # A stage begun earlier (a fresh session after a usage pause, SPEC-A6 4.4) keeps its branch and commits and takes
    # the feature branch in; only a new stage branches off the feature branch.
    if run("git", "rev-parse", "--verify", "--quiet", stage_branch).returncode:
        steps.append(("git", "checkout", "-b", stage_branch))
    else:
        steps += [("git", "checkout", stage_branch), ("git", "merge", "--no-edit", feat)]
    for s in steps:
        r = run(*s)
        if r.returncode:
            if s[1] == "merge":
                run("git", "merge", "--abort")
            return out({"ok": False, "errors": [f"{' '.join(s)}: {(r.stderr or r.stdout).strip()[-300:]}"]})
    errs = []  # after the merge, so the checkout follows the lock this stage runs on
    for script, args in (("scripts/appsec_checkout.py", ()), ("scripts/preflight.py", ("--slug", a.slug, "--change", a.change))):
        r = py(script, *args)
        if r.returncode:
            errs.append(f"{script}: {(r.stderr or r.stdout).strip()[-600:]}")
    if errs:
        return out({"ok": False, "errors": errs})
    py("scripts/stage_log.py", "stage.start", "success", f"change={a.change}", f"stage={a.stage}")
    return out({"ok": True, "feature": feat, "branch": stage_branch, "requirements": requirements(a.change).relative_to(ROOT).as_posix()})


def requirements(change: str) -> Path:
    """SPEC-A4: only the requirements whose triggers the design (or intent) names (all of them before it has any)."""
    TMP.mkdir(exist_ok=True)
    dest, reqs = TMP / f"{change}-requirements.md", APPSEC / "requirements" / "security-requirements.md"
    doc = change_doc(change, ("DESIGN", "INT"))
    if doc:
        py(str(APPSEC / "stage" / "select_reqs.py"), str(reqs), str(doc), str(dest))
    else:
        dest.write_text(reqs.read_text())
    return dest


# --- step (SPEC-A6) ------------------------------------------------------------------------------

USES = re.compile(r"^\|\s*#\s*\|\s*Files\s*\|.*\bUses\b", re.MULTILINE)


def plan_text(change: str) -> str:
    """The reviewed steps (DESIGN, or PLAN before) on the feature branch (the hook reads the same), never the working
    tree."""
    for kind in ("DESIGN", "PLAN"):
        r = run("git", "show", f"{feature(change)}:docs/specs/{folder(change).name}/{kind}-{change}.md")
        if r.returncode == 0:
            return r.stdout
    return ""


def step(a) -> int:
    """No --n: the plan's steps and whether it is written for one author per step (a Uses column).
    --n <ID>: write .stage-tmp/<NNNN>-step.json (the hook limits the author to that step's files) and print it.
    --clear: remove it (the review's fix author gets the whole plan's files again)."""
    dest = TMP / f"{a.change}-step.json"
    if a.clear:
        dest.unlink(missing_ok=True)
        return out({"ok": True})
    from plan import steps  # noqa: PLC0415

    text = plan_text(a.change)
    m = re.search(r"^repo:\s*([A-Za-z0-9._-]+)", (ROOT / "stages.yml").read_text(), re.MULTILINE)
    rows = steps(text, m.group(1)) if m else []
    if not a.n:
        return out({"ok": bool(rows), "per_step": bool(USES.search(text)), "steps": [r["id"] for r in rows]})
    row = next((r for r in rows if r["id"] == a.n), None)
    if not row:
        return out({"ok": False, "errors": [f"no step {a.n} in the steps of change {a.change}"]})
    line = next(ln for ln in text.splitlines() if re.match(rf"^\|\s*{re.escape(a.n)}\s*\|", ln))
    ids = sorted(row["implements"])
    notes = [
        ln.strip()
        for kind in ("TRACE", "THREAT")
        for f in folder(a.change).glob(f"{kind}-{a.change}.md")
        for ln in f.read_text().splitlines()
        if ids and any(re.search(rf"\b{i}\b", ln) for i in ids)
    ]
    TMP.mkdir(exist_ok=True)
    result = {"ok": True, "id": a.n, "row": line, "files": row["files"], "tests": sorted(row["tests"]), "trace_threat": notes}
    dest.write_text(json.dumps(result, indent=1))
    return out(result | {"step_file": dest.relative_to(ROOT).as_posix()})


# --- next ----------------------------------------------------------------------------------------

LEGACY_ORDER = ("intent", "spec", "plan", "code")


def next_stage(a) -> int:
    """From GitHub's branches: the change whose design (or intent) names issue #N, and the first stage without merged
    reports."""
    run("git", "fetch", "--quiet", "origin")
    heads = run("git", "branch", "-r", "--list", "origin/feature/[0-9][0-9][0-9][0-9]-*").stdout.split()
    for ref in sorted(heads):
        m = re.match(r"origin/feature/([0-9]{4})-([a-z0-9-]+)$", ref)
        if not m:
            continue
        change, slug = m.groups()
        design = run("git", "show", f"{ref}:docs/specs/{change}-{slug}/DESIGN-{change}.md")
        legacy = run("git", "show", f"{ref}:docs/specs/{change}-{slug}/INT-{change}.md")
        if not re.search(rf"#{a.issue}\b", design.stdout + legacy.stdout):
            continue
        files = run("git", "ls-tree", "-r", "--name-only", ref, f"docs/specs/{change}-{slug}/reviews/").stdout
        # a change begun before the two-stage process (it has an intent) keeps its four stages
        order = LEGACY_ORDER if legacy.returncode == 0 else stage_order()
        done = [s for s in order if re.search(rf"/{STAGE_PREFIX[s]}-{change}\.[a-z-]+\.json$", files, re.M)]
        nxt = next((s for s in order if s not in done), None)
        if nxt is None:
            pr = run("gh", "pr", "list", "--base", "main", "--head", f"feature/{change}-{slug}", "--json", "number", "-q", ".[0].number")
            nxt = "done" if pr.stdout.strip() else "final"
        return out({"ok": True, "change": change, "slug": slug, "next": nxt})
    return out({"ok": True, "change": None, "slug": None, "next": stage_order()[0]})


# --- review --------------------------------------------------------------------------------------


TO_FIX = ("escalate", "block", "questions")


def round_errors(rnd: int, names: list[str], state: dict, max_rounds: int) -> list[str]:
    """SPEC-A3: one review per stage. Round 2 is only the re-check of a reviewer's high/critical findings."""
    if rnd > max_rounds:
        return [f"round {rnd}: at most {max_rounds} (one review, then one re-check of high/critical fixes)"]
    if rnd == 1:
        return []
    return [f"{n}: round {rnd} is only for re-checking high/critical findings, and it had none"
            for n in names if not state.get(n, {}).get("recheck")]


def review(a) -> int:
    pairs = [x.partition("=")[::2] for x in a.outputs]
    state = load_state(a.change, a.stage)
    bad = round_errors(a.round, [n for n, _ in pairs], state, int(load_yaml(ROOT / "stages.yml").get("max_rounds", 2)))
    if bad:
        return out({"ok": False, "errors": bad})
    errs, redactions = [], 0
    for name, path in pairs:
        r = py(".appsec-baseline/stage/validate.py", "output", path)
        last = (r.stdout.strip().splitlines() or ["0"])[-1]
        redactions += int(last) if last.isdigit() else 0
        if r.returncode:
            errs.append(f"{name}: {r.stderr.strip()[-400:]}")
    gate_args = ["--repo", load_yaml(ROOT / "stages.yml")["repo"], "--exceptions", "security/exceptions.yml", "--redactions", str(redactions)]
    for name, path in pairs:
        gate_args += ["--reviewer", f"{name}={path}"]
    r = py(".appsec-baseline/gate/security_gate.py", *gate_args)
    try:
        g = json.loads(r.stdout)
    except ValueError:
        return out({"ok": False, "errors": errs + [f"gate output unreadable: {r.stderr.strip()[-300:]}"]})
    for name, path in pairs:
        statuses = {k.split("/", 1)[1]: v for k, v in g["statuses"].items() if k.startswith(name + "/")}
        ledger, recheck = state.get(name, {}).get("deferred", {}), []
        try:
            for f in json.loads(Path(path).read_text()).get("findings", []):
                st = statuses.get(f["id"], {}).get("status")
                if st == "deferred":
                    ledger[debt_key(f)] = f
                elif st in TO_FIX and f["severity"] in ("high", "critical"):
                    recheck.append(f["id"])
        except (OSError, ValueError, KeyError):
            pass
        state[name] = {"round": a.round, "output": path, "statuses": statuses, "deferred": ledger, "recheck": recheck}
    TMP.mkdir(exist_ok=True)
    state_path(a.change, a.stage).write_text(json.dumps(state, indent=1))
    to_fix, deferred = [], []
    for name, path in pairs:
        try:
            doc = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            continue
        for f in doc.get("findings", []):
            st = state[name]["statuses"].get(f["id"], {}).get("status")
            item = {"reviewer": name, "id": f["id"], "severity": f["severity"], "sr": f["sr_ref"], "file": f["file"],
                    "line": f["line"], "status": st, "recommendation": str(f.get("recommendation", ""))[:300]}
            (deferred if st == "deferred" else to_fix if st in TO_FIX else []).append(item)
    return out({"ok": g["decision"] == "allow" and not errs, "decision": g["decision"], "errors": errs,
                "to_fix": to_fix, "deferred": deferred,
                "other": [x for x in g["escalate"] if not any(x.startswith(n + " ") for n, _ in pairs)][:10]})


# --- report --------------------------------------------------------------------------------------


def debt_key(f: dict) -> str:
    """Identity of an old-debt finding across rounds (IDs are reused for other findings in later rounds)."""
    return f"{f.get('sr_ref')}|{f.get('file')}|{re.sub(r'[^a-z0-9]', '', str(f.get('evidence', '')).lower())[:60]}"


def with_ledger(findings: list[dict], ledger: dict) -> list[dict]:
    """Old debt a reviewer reported in an earlier round stays in the report, even if a later round no longer
    mentions it (change 0003: SR-001 was lost that way). Carried-over findings get a fresh ID if theirs is taken."""
    keys = {debt_key(f) for f in findings}
    used = {f["id"] for f in findings}
    out = list(findings)
    for k, f in ledger.items():
        if k in keys:
            continue
        r = {x: f[x] for x in ("id", "severity", "sr_ref", "file", "line", "evidence") if x in f}
        r |= {"status": "deferred", "pre_existing": True} | ({"summary": f["summary"]} if f.get("summary") else {})
        if r["id"] in used:
            prefix = r["id"].split("-")[0]
            n = max([int(i.split("-")[1]) for i in used if i.startswith(prefix + "-")] + [0]) + 1
            r["id"] = f"{prefix}-{n:03d}"
        used.add(r["id"])
        out.append(r)
    return out


def issue_title(f: dict) -> str:
    text = f.get("summary") or re.sub(r"\s+", " ", str(f.get("evidence", ""))).strip(" \"'`")
    if len(text) > 80:
        text = text[:80].rsplit(" ", 1)[0] + " …"
    return f"security-finding: {f['sr_ref']} {text}"


def report_findings(doc: dict, statuses: dict) -> tuple[list[dict], list[dict]]:
    """Report findings from a reviewer's last output and the gate's statuses. Pure; issues added later.
    SPEC-A3: a high/critical finding still to fix stays open; a lower one went to the author once and is listed
    as fixed, not re-reviewed (second list), never re-reviewed and never an exception."""
    keep, unreviewed = [], []
    for f in doc.get("findings", []):
        st = statuses.get(f["id"], {})
        status = st.get("status")
        if status in TO_FIX:
            if f["severity"] in ("high", "critical"):
                status = "open"
            else:
                unreviewed.append({k: f[k] for k in ("id", "severity", "sr_ref", "file", "line")}
                                  | {"summary": str(f.get("summary") or f.get("evidence", ""))[:200]})
                continue
        r = {k: f[k] for k in ("id", "severity", "sr_ref", "file", "line", "evidence")} | {"status": status}
        for k in ("blocking", "needs_human", "pre_existing", "summary"):
            if k in f:
                r[k] = f[k]
        if st.get("exception"):
            r["exception"] = st["exception"]
        keep.append(r)
    return keep, unreviewed


def code_scope(change: str, regex: str) -> list[str]:
    # The whole change (vs main), not just this stage PR: a later code-stage PR replaces the report, and the
    # final PR's verify needs it to cover every changed file. Same result as vs the feature branch on a first run.
    run("git", "fetch", "-q", "origin", "main")
    paths = run("git", "diff", "--name-only", "origin/main...HEAD").stdout.split()
    paths += run("git", "diff", "--name-only", "HEAD").stdout.split() + run("git", "ls-files", "--others", "--exclude-standard").stdout.split()
    return sorted({p for p in paths if not is_doc(p) and re.match(regex, p) and (ROOT / p).is_file()})


def issue_for(f: dict, change: str, reviewer: str) -> int | None:
    title = f"security-finding: {f['sr_ref']} "
    r = run("gh", "issue", "list", "--state", "open", "--search", f"{title.strip()} in:title", "--json", "number,title")
    for i in json.loads(r.stdout or "[]"):
        if i["title"].startswith(title):
            return i["number"]
    TMP.mkdir(exist_ok=True)
    body = TMP / f"issue-{f['id']}.md"
    body.write_text(
        f"Old debt found by `{reviewer}` in change {change} (finding {f['id']}, severity **{f['severity']}**), in existing "
        f"code the change didn't alter, so it was deferred instead of blocking.\n\n- **Requirement:** {f['sr_ref']}\n"
        f"- **Evidence:** {f['evidence']}\n- **Where recorded:** `{f['file']}` line {f['line']}\n"
    )
    r = run("gh", "issue", "create", "--title", issue_title(f), "--body-file", str(body))
    m = re.search(r"/issues/([0-9]+)", r.stdout)
    return int(m.group(1)) if m else None


def report(a) -> int:
    state = load_state(a.change, a.stage)
    if not state:
        return out({"ok": False, "errors": ["no review state: run review first"]})
    ch, lock = folder(a.change), (ROOT / "appsec-baseline.lock").read_text().strip()
    rel = ch.relative_to(ROOT).as_posix()
    conditional = load_yaml(ROOT / "stages.yml")["stages"]["code"].get("conditional", {})
    written, errs, unreviewed = [], [], []
    for rev, s in state.items():
        doc = json.loads(Path(s["output"]).read_text())
        findings, u = report_findings(doc, s["statuses"])
        findings = with_ledger(findings, s.get("deferred", {}))
        unreviewed += [{"reviewer": rev} | x for x in u]
        for f in findings:
            if f["status"] == "deferred" and f["severity"] not in ("low", "info"):  # low/info: final PR only
                f["issue"] = issue_for(f, a.change, rev)
                if not f["issue"]:
                    errs.append(f"{rev} {f['id']}: could not find or open its GitHub issue")
        if a.stage == "code":
            scope = code_scope(a.change, conditional.get(rev, r"^"))
        else:
            scope = [f"{rel}/{STAGE_PREFIX[a.stage]}-{a.change}.md"]  # a DESIGN's hash stops at its steps
        produced = {}
        if (a.stage, rev) in PRODUCES:
            p = f"{rel}/{PRODUCES[(a.stage, rev)]}-{a.change}.md"
            produced[p] = sha256_file(ROOT / p)
        doc = {"reviewer": rev, "stage": a.stage, "change": a.change, "model": model_of(rev), "round": s["round"],
               "appsec_sha": lock, "files": {p: artifact_hash(ROOT / p) for p in scope}, "produced": produced,
               "verdict": "open" if any(f["status"] == "open" for f in findings) else "allow", "findings": findings}
        path = ch / "reviews" / f"{STAGE_PREFIX[a.stage]}-{a.change}.{rev}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(doc, indent=1) + "\n")
        r = py(".appsec-baseline/stage/validate.py", "report", str(path))
        if r.returncode:
            errs.append(f"{path.name}: {r.stderr.strip()[-300:]}")
        written.append(path.relative_to(ROOT).as_posix())
    up = ch / "reviews" / f"{STAGE_PREFIX[a.stage]}-{a.change}.unreviewed.json"
    if unreviewed:  # final_pr_body lists these under "fixed, not re-reviewed"
        up.parent.mkdir(exist_ok=True)
        up.write_text(json.dumps({"stage": a.stage, "change": a.change, "fixed_not_rereviewed": unreviewed}, indent=1) + "\n")
        written.append(up.relative_to(ROOT).as_posix())
    elif up.exists():
        up.unlink()
    return out({"ok": not errs, "written": written, "errors": errs,
                "open": [p for p in written if json.loads((ROOT / p).read_text()).get("verdict") == "open"]})


# --- ship / final --------------------------------------------------------------------------------


def base_ok(base: str, change: str) -> bool:
    """Stage PRs go only into the change's feature branch; never main."""
    return base.startswith(f"feature/{change}-") and base != "main"


def checks(pr: str) -> list[dict]:
    r = run("gh", "pr", "checks", pr, "--json", "name,bucket,link")
    return json.loads(r.stdout or "[]")


def why_failed(pr: str, failed: list[dict]) -> dict:
    """Why CI is red, from api.github.com only: job logs download from a storage host the sandbox blocks
    (#59 got empty logs and asked the owner). Check-run annotations (CI prints failures as ::error) and the
    verifier's PR comment."""
    why = {}
    for c in failed:
        m = re.search(r"/job/([0-9]+)", c.get("link", ""))
        r = run("gh", "api", f"repos/{{owner}}/{{repo}}/check-runs/{m.group(1)}/annotations", "--jq",
                '.[] | "\\(.path):\\(.start_line) \\(.message)"') if m else None
        lines = [x for x in (r.stdout.splitlines() if r and r.returncode == 0 else []) if "exit code" not in x]
        if r and r.returncode:
            lines = [f"annotations unreadable: {r.stderr.strip()[-200:]}"]
        why[c["name"]] = [x[-300:] for x in lines][:20]
    r = run("gh", "api", f"repos/{{owner}}/{{repo}}/issues/{pr}/comments", "--jq",
            '.[] | select(.body | startswith("<!-- appsec-verify -->")) | .body')
    if r.returncode == 0 and r.stdout.strip():
        why["verify comment"] = [x[2:][-300:] for x in r.stdout.splitlines() if x.startswith("- ")][:20]
    return why


def open_pr(branch: str) -> dict | None:
    """The open PR of this branch. A merged or closed PR with the same branch name (an earlier attempt of the
    same change) never counts: found by the rehearsal, ship 'merged' an old, already merged PR."""
    r = run("gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number,baseRefName")
    prs = json.loads(r.stdout or "[]") if r.returncode == 0 else []
    return prs[0] if prs else None


def secrets_scan(base: str) -> list[str]:
    """CI's secrets scan (gitleaks, security/gitleaks.toml) on this stage's commits, before the push: in #115 a fake
    token in a test failed CI twice (13 minutes). Findings as `path:line rule`; nothing found: []."""
    report = TMP / "gitleaks.json"
    TMP.mkdir(exist_ok=True)
    try:
        r = run("gitleaks", "git", "--no-banner", "--redact", "--config", "security/gitleaks.toml",
                f"--log-opts={base}..HEAD", "--report-format", "json", "--report-path", str(report))
    except FileNotFoundError:
        return ["gitleaks is not installed on this Mac (brew install gitleaks): the owner installs it"]
    if r.returncode == 0:
        return []
    try:
        hits = json.loads(report.read_text() or "[]")
    except (OSError, ValueError):
        return [f"gitleaks failed: {(r.stderr or r.stdout).strip()[-300:]}"]
    return [f"{h.get('File')}:{h.get('StartLine')} {h.get('RuleID')} (a test value that looks like a secret: build it "
            "at run time or use an obviously fake one)" for h in hits][:20] or [f"gitleaks exit {r.returncode}"]


def ship(a) -> int:
    feat, branch = feature(a.change), f"stage/{a.change}-{a.stage}"
    if run("git", "branch", "--show-current").stdout.strip() != branch:
        return out({"ok": False, "errors": [f"not on {branch}"]})
    run("git", "add", "-A")
    if run("git", "diff", "--cached", "--quiet").returncode:
        r = run("git", "commit", "-m", a.title)
        if r.returncode:
            return out({"ok": False, "errors": [r.stderr.strip()[-300:]]})
    leaks = secrets_scan(feat)
    if leaks:  # same answer shape as a red CI check: the author fixes it, nothing was pushed
        return out({"ok": False, "failed": ["secrets scan (local)"], "why": {"secrets scan (local)": leaks}})
    r = run("git", "push", "origin", branch)
    if r.returncode:
        return out({"ok": False, "errors": [r.stderr.strip()[-300:]]})
    info = open_pr(branch)
    if not info:
        r = run("gh", "pr", "create", "--base", feat, "--head", branch, "--title", a.title,
                "--body", f"Stage {a.stage} of change {a.change}.")
        if r.returncode:
            return out({"ok": False, "errors": [r.stderr.strip()[-300:]]})
        info = open_pr(branch)
        if not info:
            return out({"ok": False, "errors": [f"no open PR for {branch} after creating it"]})
    if not base_ok(info["baseRefName"], a.change):
        return out({"ok": False, "errors": [f"PR base is {info['baseRefName']}: stage PRs go only into {feat}"]})
    num, deadline = str(info["number"]), time.time() + CI_WAIT
    time.sleep(20)  # let the checks register
    while True:
        cs = checks(num)
        if cs and not any(c["bucket"] == "pending" for c in cs):
            break
        if time.time() > deadline:
            return out({"ok": False, "pr": num, "pending": True, "errors": ["CI still running: run ship again"]})
        time.sleep(20)
    failed = [c for c in cs if c["bucket"] == "fail"]
    if failed:
        return out({"ok": False, "pr": num, "failed": [c["name"] for c in failed], "why": why_failed(num, failed)})
    r = run("gh", "pr", "merge", num, "--merge", "--delete-branch")
    state = run("gh", "pr", "view", num, "--json", "state", "-q", ".state").stdout.strip()
    if state != "MERGED":
        return out({"ok": False, "pr": num, "errors": [f"merge failed (state {state}): {r.stderr.strip()[-300:]}"]})
    # The PR state decides: gh exits non-zero when only the branch delete fails (e.g. GitHub 503).
    for _ in range(3):
        if run("git", "ls-remote", "--exit-code", "--heads", "origin", branch).returncode != 0:
            break
        run("git", "push", "origin", "--delete", branch)
        time.sleep(5)
    run("git", "checkout", feat)
    run("git", "pull", "--ff-only", "origin", feat)
    run("git", "branch", "-D", branch)  # gh skips this too when its remote delete fails
    py("scripts/stage_log.py", "pr.merged", "success", f"change={a.change}", f"stage={a.stage}")
    return out({"ok": True, "pr": num, "merged_into": feat, "merged_red": [c["name"] for c in failed]})


def final(a) -> int:
    feat = feature(a.change)
    for s in (("git", "checkout", feat), ("git", "pull", "--ff-only", "origin", feat)):
        r = run(*s)
        if r.returncode:
            return out({"ok": False, "errors": [r.stderr.strip()[-300:]]})
    body = py("scripts/final_pr_body.py", "main")
    if body.returncode:
        return out({"ok": False, "errors": [body.stderr.strip()[-300:]]})
    TMP.mkdir(exist_ok=True)
    (TMP / "body.md").write_text(body.stdout + (f"\nCloses #{a.issue}\n" if a.issue else ""))
    r = run("gh", "pr", "create", "--base", "main", "--head", feat, "--title", a.title, "--body-file", str(TMP / "body.md"))
    return out({"ok": r.returncode == 0, "pr": r.stdout.strip(), "errors": [r.stderr.strip()[-300:]] if r.returncode else []})


def split(a) -> int:
    """docs/issues.md "Size": open the owner-approved parts in build order (ready, each blocked by the one before),
    label the big issue `split` and close it. Parts come from the readiness file, never from the session's own text."""
    plan = json.loads((TMP / "design-intent-readiness.json").read_text()).get("split") or {}
    parts = plan.get("parts") or []
    if not plan.get("approved") or not 2 <= len(parts) <= 8:
        return out({"ok": False, "errors": ["no approved split of 2-8 parts in .stage-tmp/design-intent-readiness.json"]})
    made, prev = [], None
    for i, part in enumerate(parts, 1):
        body = f"{part['body']}\n\n---\nPart {i} of {len(parts)}, split from #{a.issue}."
        r = run("gh", "issue", "create", "--title", part["title"], "--body", body, "--label", "ready")
        if r.returncode:
            return out({"ok": False, "created": made, "errors": [r.stderr.strip()[-300:]]})
        n = int(r.stdout.strip().rsplit("/", 1)[-1])
        if prev:
            pid = run("gh", "api", f"repos/{{owner}}/{{repo}}/issues/{prev}", "--jq", ".id").stdout.strip()
            r = run("gh", "api", "-X", "POST", f"repos/{{owner}}/{{repo}}/issues/{n}/dependencies/blocked_by", "-F", f"issue_id={pid}")
            if r.returncode:
                return out({"ok": False, "created": made + [n], "errors": [f"blocked-by #{n}: {r.stderr.strip()[-300:]}"]})
        made.append(n)
        prev = n
    listing = "\n".join(f"{i}. #{n}" for i, n in enumerate(made, 1))
    run("gh", "issue", "edit", str(a.issue), "--add-label", "split", "--remove-label", "in-progress")
    run("gh", "issue", "close", str(a.issue), "--reason", "not planned", "--comment", f"Split into parts, built in this order:\n{listing}")
    return out({"ok": True, "parts": made})


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("next").add_argument("--issue", type=int, required=True)
    sub.add_parser("split").add_argument("--issue", type=int, required=True)
    for name in ("start", "review", "report", "ship", "final"):
        s = sub.add_parser(name)
        s.add_argument("--change", required=True)
        if name != "final":
            s.add_argument("--stage", required=True, choices=list(STAGE_PREFIX))
    sub.choices["start"].add_argument("--slug", required=True)
    sub.choices["review"].add_argument("--round", type=int, required=True, choices=[1, 2, 3])
    sub.choices["review"].add_argument("outputs", nargs="+", metavar="REVIEWER=FILE")
    for name in ("ship", "final"):
        sub.choices[name].add_argument("--title", required=True)
    sub.choices["final"].add_argument("--issue", type=int, help="GitHub issue the change was started from")
    st = sub.add_parser("step")
    st.add_argument("--change", required=True)
    st.add_argument("--n", help="step ID from the plan's table, e.g. P-03")
    st.add_argument("--clear", action="store_true")
    a = p.parse_args(argv)
    if a.cmd in ("next", "split"):
        return {"next": next_stage, "split": split}[a.cmd](a)
    if not CHANGE.match(a.change) or (getattr(a, "slug", None) and not SLUG.match(a.slug)):
        return out({"ok": False, "errors": ["bad change number or slug"]})
    return {"start": start, "review": review, "report": report, "ship": ship, "final": final, "step": step}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
