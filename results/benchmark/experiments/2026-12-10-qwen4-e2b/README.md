# Qwen4-35B-A3B with code execution in an E2B sandbox (2026-12-10)

Data for a later visualisation of the experiment in
`results/benchmark/recommendations/20261210T132054Z_local.md`.

**These runs are not ledger entries.** They are local, so they are not
canonical. `tools/build_run_index.py` reads only `results/*/runs/` and
`results/benchmark/pages/`, so this folder is not in `results/index.json`,
the trends or any diff. Do not move these files into `runs/` or `pages/`.

| File | What it is |
|---|---|
| `20261210T132054Z_local.json` | Run record: BENCHMARK `2026`, 3 trials, default profile. Qwen4 for the chat, the subagents and the code writing. E2B runs the code. project-zeno `eval/openrouter-model-sweep` at `bfe3ff5a`. |
| `20261210T132054Z_local.page.json` | Page data for that run, from `tools/benchmark_page.py`, in the format of the accuracy-benchmarks page. |
| `20261210T115344Z_local_concise.json` | Baseline run record: the same Qwen4 stack with Gemini 3 Flash for the code (project-zeno `0daac603`), BENCHMARK `2026-draft-5`, `ff=concise` (not read by the agent). No page data: `benchmark_page.py` refuses a run whose manifest changed. Score it on `2026` with `tools/challenge_rollup.py --benchmark benchmarks/2026.json`. |

The two run records are written by the harness and are not edited.
