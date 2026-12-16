"""Body for the final PR (feature branch -> main): what the owner must look at (SPEC-0001 M-19, M-23; lab-admin #51).

Status line first. Then one table of what only the owner decides: open high/critical findings, exceptions the agents
added to security/exceptions.yml, open questions from the documents. Then everything handled without the owner as a
count and a link (fixes, decisions.md, old debt in issues, exceptions used), never copied. Changes to the verifier pin
or the stage-gate job are called out; every changed protected path (CODEOWNERS entries plus Makefile, tests/process/,
scanner configs; renames as delete + add) is listed in a folded block. The owner also checks `git diff --stat` on the same paths, because this
script is introduced by the same PR in change 0001.

Usage: python3 -I -B scripts/final_pr_body.py BASE_REF
"""

import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXTRA = [".claude/*", ".github/*", "CLAUDE.md", "REVIEW.md", "stages.yml", "appsec-baseline.lock", "scripts/*", "Makefile", "tests/process/*", ".mcp.json", ".envrc", ".vscode/*", ".git/*"]  # plus CODEOWNERS
SCANNER_CONFIGS = [".gitleaks.toml", ".gitleaksignore", ".semgrepignore", "osv-scanner.toml", "trivy.yaml", "trivy.yml", ".trivyignore", ".trivyignore.yaml"]
REF = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_UNSAFE = re.compile(r"[`\x00-\x1f\x7f@<>\[\]]")


def inert(s) -> str:
    return _UNSAFE.sub("_", str(s))[:200]


def protected_patterns(root: Path = ROOT) -> list[str]:
    pats = list(EXTRA)
    try:
        for line in (root / ".github" / "CODEOWNERS").read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                p = line.split()[0].lstrip("/")
                pats.append(p + "*" if p.endswith("/") else p)
    except OSError:
        pass
    return pats


def is_protected(path: str, pats: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    if name in SCANNER_CONFIGS:
        return True
    return any(fnmatch.fnmatch(path, p.replace("**/", "*")) for p in pats)


def changed(base: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--name-only", "--no-renames", "-z", "--end-of-options", f"{base}...HEAD"],
        capture_output=True,
        check=True,
    ).stdout
    return [p.decode("utf-8", "replace") for p in out.split(b"\0") if p]


EXCEPTIONS = "security/exceptions.yml"


def exception_ids(text: str) -> set[str]:
    return set(re.findall(r"^- id: (EXC-[0-9]{3})\s*$", text, re.M))


def reports(paths: list[str], root: Path) -> list[tuple[str, dict]]:
    """(path, parsed report) for every review JSON in the change; a malformed one comes back as {"malformed": True}."""
    out = []
    for p in paths:
        if "/reviews/" in p and p.endswith(".json") and (root / p).is_file():
            try:
                doc = json.loads((root / p).read_text())
                out.append((p, doc if isinstance(doc, dict) else {"malformed": True}))
            except ValueError:
                out.append((p, {"malformed": True}))
    return out


def open_questions(paths: list[str], root: Path) -> list[tuple[str, str]]:
    found = []
    for p in paths:
        if re.fullmatch(r"docs/specs/[0-9]{4}-[a-z0-9-]+/(INT|SPEC|PLAN)-[0-9]{4}\.md", p) and (root / p).is_file():
            inside = False
            for line in (root / p).read_text().splitlines():
                if line.startswith("#"):
                    inside = "open question" in line.lower()
                elif inside and line.strip() and not line.strip().removeprefix("- ").lower().startswith("none"):
                    found.append((p, line.strip().removeprefix("- ")))
    return found[:30]


def cell(s) -> str:
    """Table-cell text: inert, but a backtick becomes a quote (not "_", which renders as italics) and "|" can't split the row."""
    return inert(str(s).replace("`", "'")).replace("|", "/")


def body(paths: list[str], root: Path = ROOT, diff_text: str = "", base_exceptions: str = "", url: str = "") -> str:
    """Status first, then one table of what only the owner decides, then a count and a link for everything handled
    without the owner (lab-admin #51). `url`: the head branch's blob URL, so file links work in the PR."""
    link = lambda p, label=None: f"[{inert(label or p)}]({url}/{inert(p)})" if url else f"`{inert(label or p)}`"  # noqa: E731
    docs = reports(paths, root)
    rows = []  # what, why it needs the owner, if merged, if not merged, recommended
    for p, doc in docs:
        if doc.get("malformed"):
            rows.append((f"Unreadable review report {inert(p)}", "a review result can't be checked", "merge without it",
                         "an author re-runs that review", "Don't merge"))
            continue
        for f in doc.get("findings", []):
            if isinstance(f, dict) and f.get("status") == "open":
                rows.append((f"{cell(f.get('id'))} ({cell(f.get('severity'))}, {cell(f.get('sr_ref'))}): "
                             f"{cell(f.get('summary') or f.get('evidence', ''))[:120]} in `{cell(f.get('file'))}`",
                             "high/critical finding still open after the re-check; only you can accept it",
                             "it ships unfixed; add an exception", "the fix goes back to an author", "Don't merge"))
    ex = root / EXCEPTIONS
    for i in sorted(exception_ids(ex.read_text()) - exception_ids(base_exceptions)) if ex.is_file() else []:
        rows.append((f"Exception {i} added in `{EXCEPTIONS}`", "an accepted risk needs your approval",
                     "the risk is accepted", "remove it; the finding must be fixed", "Read it first"))
    for p, q in open_questions(paths, root):
        rows.append((f"{cell(q)} ({inert(p.rsplit('/', 1)[-1])})", "the documents left it to you",
                     "the session's assumption stands (decisions.md)", "answer in a comment; it gets changed before merge", "-"))
    n = len(rows)
    lines = [f"## ❌ Not ready to merge: {n} decision{'s' if n != 1 else ''} for you" if n else "## ✅ Nothing for you to decide: check the protected files, then merge", ""]
    if rows:
        lines += ["### Your decisions", "", "| # | What | Why it needs you | If you merge | If you don't | Recommended |", "|---|---|---|---|---|---|"]
        lines += [f"| {k} | " + " | ".join(r) + " |" for k, r in enumerate(rows, 1)]
        lines += [""]
    if "verify.yml@" in diff_text:
        lines += ["**A verifier pin (`verify.yml@<sha>`) changes in this PR.**", ""]
    if "stage-gate" in diff_text:
        lines += ["**The `stage-gate` job changes in this PR.**", ""]
    folder = next((p.split("/reviews/")[0] for p, _ in docs), "")
    fixed = deferred = untracked = 0
    issues, used = [], set()
    for p, doc in docs:
        if p.endswith(".unreviewed.json"):
            fixed += len(doc.get("fixed_not_rereviewed") or [])
        for f in doc.get("findings", []) if not doc.get("malformed") else []:
            if not isinstance(f, dict):
                continue
            if f.get("status") == "deferred":
                if f.get("issue"):
                    deferred += 1
                    issues.append(f"#{inert(f['issue'])}")
                else:
                    untracked += 1
            if f.get("exception"):
                used.add(inert(f["exception"]))
    dec = [p for p in paths if re.fullmatch(r"docs/specs/[0-9]{4}-[a-z0-9-]+/decisions\.md", p) and (root / p).is_file()]
    n_dec = sum(1 for p in dec for x in (root / p).read_text().splitlines() if x.strip().startswith("- "))
    reviews = link(folder + "/reviews", "reviews/") if folder else "`reviews/`"
    lines += ["### Handled without you (nothing to read)", ""]
    lines += [f"- ✅ {fixed} finding{'s' if fixed != 1 else ''} fixed by the authors (low/medium, not re-reviewed): {reviews}"]
    lines += [f"- ✅ {n_dec} decision{'s' if n_dec != 1 else ''} taken by the session: " + (", ".join(link(p, "decisions.md") for p in dec) or "none recorded")]
    lines += [f"- ✅ {deferred} old problem{'s' if deferred != 1 else ''} moved to issues: {', '.join(sorted(set(issues)))}" if deferred else "- ✅ 0 old problems moved to issues"]
    if untracked:
        lines += [f"- ✅ {untracked} old low/info problem{'s' if untracked != 1 else ''}, no issue: {reviews}"]
    if used:
        lines += [f"- ✅ Exceptions used by reviews: {', '.join(sorted(used))} ({link(EXCEPTIONS)})"]
    pats = protected_patterns(root)
    prot = [p for p in paths if is_protected(p, pats)]
    lines += ["", f"<details><summary>Protected files changed ({len(prot)}): check before merging</summary>", ""]
    lines += [f"- {link(p)}" for p in prot] or ["- none"]
    lines += ["", "</details>"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2 or not REF.match(sys.argv[1]) or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    base = sys.argv[1]
    diff = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--end-of-options", f"{base}...HEAD", "--", ".github/"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    old = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{base}:{EXCEPTIONS}"], capture_output=True, text=True, check=False
    ).stdout
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
    origin = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"], capture_output=True, text=True).stdout.strip()
    m = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([A-Za-z0-9._-]+/[A-Za-z0-9._-]+?)(?:\.git)?", origin)
    url = f"https://github.com/{m.group(1)}/blob/{head}" if m and REF.match(head) else ""
    print(body(changed(base), diff_text=diff, base_exceptions=old, url=url))
