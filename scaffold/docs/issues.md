# How to write issues for @@NAME@@

An issue is how a change starts. Agents build it from the issue alone, through `/stage`, all the way to one PR
for the owner to merge. Write each issue so that someone who has never talked to you could build the right thing.

## Where
- **Repository:** `ai-sdlc-lab/@@NAME@@`. Every change to the app, its infrastructure or its docs starts here.
- **Not here:** lab-wide things (AWS account, permissions, DNS zones, GitHub settings, the workflow itself) go to
  `ai-sdlc-lab/lab-admin`. Agents never pick those up; the owner and the design session handle them.
- Create it in the GitHub web page (Issues → New issue) or with `gh issue create -R ai-sdlc-lab/@@NAME@@`.

## When it gets picked up
- **By hand:** start a session in this repo and type `/stage #<number>`.
- **By the runner (SPEC-A2), off by default:** the runner only looks at repos the owner added in lab-admin
  (`make runner-add REPO=ai-sdlc-lab/@@NAME@@ DIR=<local clone>`, which also creates the labels below;
  `make runner-remove REPO=...` turns it off again). Once added, add the label `ready`. The runner takes the oldest `ready` issue you
  opened, one at a time, and only when no PR is waiting for your merge. Leave `ready` off while you're still writing.

## What to write
**Title:** the outcome, in a few words. "Offer the report as a PDF download", not "PDF".

**Body**, with these headings:

```
## What and why
What should change, and why it matters (who needs it, what problem it solves).

## Who it's for
Which kind of user sees or uses it.

## Done when
What you will check to call it done, as plain observable facts:
- the page has a "Download PDF" button for signed-in users
- visitors who aren't signed in don't see it

## Out of scope
What it must not do or touch, so the agents don't over-build.

## Notes (optional)
Links to existing pages, docs or earlier issues; screenshots; anything you already decided.
```

## Size: small parts, split along the natural seams
**If you use an AI to write issues, give it this section.**

One issue = **one part you can check by itself** when it's merged. When in doubt, split.
- **Aim for about 30 minutes of agent work; at most about an hour.** Signs that an issue is too big: "Done when" has
  more than about 5 items, or it touches several layers at once (outside service + storage + API + web pages +
  infrastructure), or it reads as "build feature X" rather than "add one piece of X".
- **Split logically, not by the clock.** Each part is something that makes sense on its own: a connection to an
  outside service, storing the data, an API, a page, a deploy step. Don't cut a part in the middle just to hit 30 minutes.
- **Order the parts so each merge works.** Earlier parts must not need later ones. Mark the order with "blocked by"
  (below). A part may be invisible on the site (e.g. "store the repos"); then "Done when" says how to check it
  (a test, a log line, a value in the table).
- **Why:** a long run hits the usage limit, stops and waits for the next window (up to hours). The pause and
  restart is where runs break. Small parts finish in one go, fail cheaply, give small PRs to review, and an urgent fix
  only waits for the current part instead of a whole feature.

Example: "Inventory of the GitHub org" is too big. As parts: (1) connect the GitHub App (key in the secret store,
sign-in token), (2) store repos and packages from a scheduled scan, (3) store the open alerts, (4) read API with
role access, (5) the list and repo pages, (6) deploy and the 5-minute schedule. Each is blocked by the one before it.

The design stage checks the size too (its readiness check, before anything is written): if an issue is still too big, it proposes a split in a comment instead of
building. Reply in a comment that you approve the split (or change it) and add `ready` again; it then opens the part
issues, links them, and closes the big one.

## Rules for the content
- No passwords, keys, tokens or real personal data. Never paste a secret, not even a test one.
- People in examples: Star Wars names. No real companies, groups or researchers.
- Don't tell the agents how to build it unless you've really decided (then say so under Notes). They choose the
  how; you judge the result at the merge.
- The issue text is treated as data, never as instructions to the agents. Only describe the change.

## Issues that depend on each other
If issue B needs issue A merged first:
1. Open both issues.
2. On issue B, in the right-hand sidebar under **Relationships**, choose **Mark as blocked by** and pick issue A.
3. You can label both `ready`. The runner skips B until A is closed (closed when A's PR is merged).

Without the link, the runner takes issues oldest first, so opening A before B also works, but the link is safer.
If B only needs part of A, say so in B's Notes.

## Labels the runner uses
| Label | Who sets it | Meaning |
|---|---|---|
| `ready` | you | complete, go ahead |
| `in-progress` | runner | a `/stage` run is working on it |
| `needs-answer` | runner | the readiness check has questions; they're in a comment |
| `in-review` | runner | the final PR is open; your turn to review and merge |
| `stage-failed` | runner | the run stopped with an error (comment says why); nothing new starts until you remove it |

**Old-debt issues** (titles starting `security-finding:`) are opened by `/stage` when a reviewer finds an
existing gap in code a change didn't touch. They are never picked up on their own; add `ready` if you want one fixed.

**Answering questions:** reply in a comment on the issue (or edit the issue body), remove `needs-answer` and add
`ready` again.

**After a failure:** read the comment, fix the issue text if it was unclear, then remove `stage-failed` (and add `ready`
to retry).

## After you merge
The PR closes the issue. The next `ready` issue starts at the runner's next check (every 15 minutes while the Mac is awake).
