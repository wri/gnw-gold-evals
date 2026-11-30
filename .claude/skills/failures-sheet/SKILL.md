---
name: failures-sheet
description: Use when AJ wants a spreadsheet of the questions a BENCHMARK run did not get right every time ("failures sheet", "make the failures sheet for the latest run", "a sheet like the draft-5 one", "put the failing questions in a Sheet"). Builds the workbook with tools/failures_sheet.py and imports it into a new claude.ai Sheet.
---

# failures-sheet: a BENCHMARK run's failures as a Sheet

One run, one workbook, one new claude.ai Sheet. The Sheet holds every question
the run did not get right on every attempt, with each attempt's full reply,
so people can read, filter and comment on the failures without the repo. It
changes nothing in the repo: no run, page, case or manifest is written, and
the workbook stays outside the repo. The tool is `tools/failures_sheet.py`
(its docstring has every flag).

Four sheets: **Read me** (the run, the headline, how a question is scored,
what to know), **Questions** (one row per question), **Attempts** (one row
per attempt, with every check's result on the right) and **Checks** (what
each check tests and how often it failed in the sheet).

## 1. Agree the inputs

Ask only what the request leaves open:

- **Which run.** "The latest" is the newest full BENCHMARK run in
  `results/benchmark/runs/` that has a page in `results/benchmark/pages/`.
  A run not yet committed sits in its results worktree; pass that path.
- **The comparison.** By default the newest canonical run of the same version
  in `results/index.json` that started before it (`--vs` overrides,
  `--vs none` leaves it out). Both runs need the same environment, ff and
  trial count.
- **Notes.** If AJ has reviewed the run (tickets, errata, decisions), offer a
  notes column. Write the notes file from what AJ decided, never from a guess,
  and keep it beside the workbook, outside the repo:
  ```yaml
  title: Review (27 Nov)
  about: AJ read the failing questions and filed tickets under PZB-1586.
  questions:
    ch-aoi-026: "PZB-1767: the case accepted one of two right records"
    ch-causal-026:
      - "PZB-1768: erratum"
      - "PZB-1770: chart_integrity fails attempt 1"
  ```

## 2. Build the workbook

Run it from an up-to-date checkout of `main`: the tool reads the manifest's
errata, the run index and the dataset names from its own checkout, and the
run, page and agent states from beside the run file.

```bash
uv run python tools/failures_sheet.py <path>/results/benchmark/runs/<run_id>.json \
    --out <scratchpad>/<run_id>-failures.xlsx [--notes <notes>.yaml] [--vs <run_id>|none] \
    [--artifacts <dir>]
```

The saved agent states (`results/benchmark/artifacts/<run_id>/`) are
gitignored, so this works only on the machine that ran the run, or with
`--artifacts` pointing at a copy (the folder that holds `<run_id>/`). A
missing state for an attempt that got a reply stops the tool; do not work
round it. The tool prints a JSON summary: keep it for step 4.

## 3. Make the Sheet

1. Load the Claude Docs connector's `guide` with `topic.sheets`,
   `topic.sheets-import` and `topic.sheets-whole-sheets` before the first call.
2. Find the Sheets type with the Artifact tool (`action: "quickstart"`,
   `intent: "other"`, or a `scope: "types"` listing). Type links are per
   account, so none is written here.
3. Create the Sheet: publish with that `type_url` and a title such as
   `BENCHMARK 26 Nov failures`. Always a new Sheet: never overwrite the Sheet
   of an earlier run.
4. Upload the workbook as an asset of the new Sheet, then `importFile` it
   with an `opId` of your own. Each of the four sheets comes in as a sheet.
5. `readSheets`: if a blank `Sheet1` (no `filledRange`) is still there,
   `deleteSheet` it.
6. List the Sheet's assets. If the upload is still there, delete it: anyone
   who can open the Sheet can fetch it.

## 4. Check and report

- Read `Read me` A1:A12 and check the headline (right on most, right every
  time, right at least once) and the question counts against the tool's
  summary. A difference means the wrong run or page: stop and say so.
- Tell AJ: the link; the run and the comparison run; how many questions are in
  the sheet and how many are wrong on most attempts; any attempts with no
  reply text; and what the import left out (`notBroughtIn`: the column
  filters do not come in; the page gives each table its own filter button).
- The new Sheet is private. Say so, and that it can be shared from the
  Share menu.
- This repo is public: never commit the workbook, the notes file or a Sheet
  link. Record the link where the team tracks work.
