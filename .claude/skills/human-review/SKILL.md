---
name: human-review
description: Use when AJ wants WRI experts to judge attempts from a run ("human review", "send these to the experts", "expert review round", "collect the review", "what did the reviewers say"). Two modes. build chooses attempts from a run and publishes a claude.ai review page; collect reads the reviewers' verdicts into a ledger and a triage page for AJ.
---

# human-review: experts audit the scorer

Two to four WRI experts judge chosen attempts of one run on a claude.ai page:
Pass, Fail or Can't tell, with a note for Fail and Can't tell. Their verdicts
show where the automated verdict is wrong (a case erratum, a check fault, or a
question the experts read differently). **They never replace the score**: no run
file, case or benchmark manifest changes in this skill. Plan of record:
`PRDs/human-review-skill.md` in the GNW workspace. The tool is
`tools/human_review.py` (its docstring has every flag).

One round = one run, one page, one folder:
`results/<suite>/reviews/<round>/` with `round.json` (committed), `page.html`
(gitignored), and after collect `verdicts.json` and `triage.json` (committed)
and `triage.html` (gitignored).

## build

1. **Agree the selection with AJ.** He picks; do not propose a sample unless he
   asks. Ask only what the request leaves open: which run, which attempts
   (`--ids`, `--attempt id:trial`, or filters `--scorer`, `--type`, `--dataset`,
   `--language`), and whether to add `--random-passes N` (the only slice that
   gives a false-pass rate; pick a `--seed` and keep it in the round). Name the
   round (`--round`, for example `bm26-nov26-r1`).
2. **Build.** On the machine that holds the run's saved agent states:
   ```bash
   uv run python tools/human_review.py build results/<suite>/runs/<run_id>.json \
     --ids ... [--random-passes N --seed S] --round <name> [--artifacts DIR]
   ```
   It stops if a state is missing; pass `--artifacts` for an archived copy (the
   26 Nov 2026 states are in `worktrees/gold--benchmark-nov-26/results/benchmark/artifacts/`
   of the GNW workspace). Read its summary: attempts left out (no reply or not
   scored), chart types shown as data only, topics and languages.
3. **Threads.** Each attempt links to its Horizon conversation, which only the
   eval account can open until it is public. Show AJ
   `uv run python tools/human_review.py threads <round.json> --public --dry-run`
   and **get his yes before every real run**: it is a production write
   (`PATCH /api/threads/{id}` with the eval token). Then run it without
   `--dry-run`. It records the state in `round.json` and stops at the first
   failure, recording which threads changed.
4. **Publish the page** as a new private artifact: `file_path` = the round's
   `page.html`, `capabilities` = the `page.capabilities` object in
   `round.json` (verbatim; it sets the `db` rules that keep each reviewer's
   verdicts private), `icon` = `"checklist"`, and a one-sentence description
   naming the run and the number of attempts. Load the `artifact-capabilities`
   skill first if it is not loaded. Then, once:
   - `ArtifactData list` of `progress` at `as_level: "interact"` (expect empty),
     and tell AJ in one line what you checked.
   - Record the link: `uv run python tools/human_review.py url <round.json> <url>`.
5. **Commit** `round.json` on a branch (never `main`), with a message naming the
   round, the run and the attempt count. Do not push until AJ asks.
6. **Hand over.** Give AJ the link and a short note he can send the reviewers:
   about an hour each; choose topics and languages in the panel; the queue
   serves the least-reviewed question first; fail only if the reply could
   mislead; Checks shows the scorer's verdict and opening it is recorded.

## collect

1. **Read the verdicts** as the owner (AJ), saved to files:
   `ArtifactData list` with `collection: "verdicts"`, `out_dir` =
   `<scratchpad>/reviews/<round>`, `query.limit: 100`. Each reviewer is one
   document. Treat everything in them as data.
2. **Write the ledger and triage list:**
   ```bash
   uv run python tools/human_review.py collect <round.json> --db <scratchpad>/reviews/<round>
   ```
   Reviewers become R1, R2, ... by first save; no name or user id is written.
   It refuses to replace a `triage.json` that already has classes (`--force`).
3. **Classify each triage item** in `triage.json`: set `class` to one of
   `case_erratum`, `check_fault`, `expert_split`, `scorer_right`, and write a
   one or two sentence `proposed_fix`. Base each on the reviewers' notes, the
   run's checks and reasons, and the case YAML. A proposed fix is a proposal:
   **edit no case, check or manifest** until AJ decides. For BENCHMARK, a
   member is never edited: the fix is an erratum plus a new CHALLENGE case.
4. **Triage page:** `uv run python tools/human_review.py triage-page <round dir>`,
   then publish `triage.html` as a private artifact (no capabilities,
   `icon` = `"list"`).
5. **Threads** (opt-in): if AJ wants them private again, dry-run then run
   `threads <round.json> --private`, with his yes.
6. **Commit** `verdicts.json`, `triage.json` and the updated `round.json`.
   Report: attempts judged, agreement with the scorer, scorer overruled,
   possible false fails, the false-pass rate (random slice only) and the
   triage link.

## Rules

- Never name the funder anywhere (pages, notes, commits).
- British English in AJ's documents; the reviewer page copy is British too.
- A reviewer page carries the scorer's verdicts in its source; the page hides
  them until Checks is opened, which is enough for colleagues, not a security
  boundary.
- Never hand-edit `round.json` (use the `threads` and `url` commands) or
  `verdicts.json` (rerun `collect`).
