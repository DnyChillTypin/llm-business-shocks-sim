# Report 3: Code, Protocol, Analysis, and Evidence (`report3-v1`)

This release contains the simulation code, frozen protocol, prompts, offline analysis pipeline, rule-variant baselines, verification tests, and bibliography for:

> **Evaluating the Economic Value and Operational Reliability of LLM-Assisted Retail Decisions Under Demand and Supply Shocks**

The manuscript source (`main.tex`) and compiled PDF are withheld from the public repository during peer review.

## Evidence Archive

The sanitized per-branch action, daily accounting, observation, request-provenance, restart, and analysis logs (1,296 LLM trajectories and 576 rule-based trajectories) are attached to the **`report3-v1`** GitHub Release as `report3-v1-evidence-archive.zip`. Consistent with Section 4 of the paper, raw model response texts are not redistributed.

## Reproducing Offline Checks and Analysis

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-research.txt
.\.venv\Scripts\python.exe scripts\setup_project.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\prepare_report2.py --check
.\.venv\Scripts\python.exe scripts\check_report2_runner.py --check
```

After extracting `report3-v1-evidence-archive.zip` into the repository root (`results/`), all Stage 5 summary tables (`results/report2/analysis/tables/*.csv`), figures (`results/report2/analysis/figures/`), claim map (`results/report2/analysis/claim_map.csv`), and deterministic post hoc rule-variant replays (`scripts/run_report2_rule_variants.py`) can be inspected and re-run without making any model calls.
