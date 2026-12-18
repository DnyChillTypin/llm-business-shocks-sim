"""Run the post hoc rule baselines of the Report 2 revision offline (no model calls).

Declared in configs/report2/revision_analyses.json ("rule_variants"):
1. Development selection: every grid point on the two frozen development cases x 4 conditions (elasticity 1.5).
2. Evaluation: every grid point, plus the frozen adaptive rule as a replay check, from the saved matched
   prefixes of all 72 block-elasticity groups x 4 conditions.

Writes results/report2/analysis/rule_variants/{development,evaluation}.csv and a manifest. Reads only the
saved prefixes and the validated baseline branches, so it runs before scripts/run_report2_stage5.py, which
requires its output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agents import rule_variants  # noqa: E402
from src.analysis.report2_revision import RULE_VARIANT_RESULTS  # noqa: E402
from src.analysis.report2_stage5 import BASELINE_DIR, CONDITIONS, load_branch  # noqa: E402
from src.analysis.revision_declaration import DECLARATION_FILE  # noqa: E402
from src.research.report2 import read_json  # noqa: E402
from src.research.report2_production import baseline_plan, episode_identity  # noqa: E402

OUT = ROOT / RULE_VARIANT_RESULTS


def run_one(job: dict) -> dict:
    """Restore the saved prefix, run one rule for days 8-21, and return its response-period outcomes."""
    from src.analysis.report2_stage5 import branch_outcomes
    from src.experiments.report2 import advance, assets, restore_prefix

    prepared, prefix = Path(job["prepared"]), read_json(Path(job["prefix"]))
    with tempfile.TemporaryDirectory() as tmp:
        env = restore_prefix(prepared, prefix, Path(tmp) / "run", job["scenario"])
        initial = assets(env)
        actions = []
        while not env.done:
            observation = env.observe()
            chosen = rule_variants.choose(observation, job["policy"])
            advance(env, observation, chosen)
            actions.append({"actions": chosen})
        daily = pd.DataFrame(env.ledger[7:])
        final_funds, terminal = float(env.funds), assets(env)
    outcome = branch_outcomes(daily, actions)
    if abs((terminal - initial) - outcome["contribution"]) > 1e-6:
        raise ValueError(f"Accounting does not reconcile for {job}")
    return {**{k: v for k, v in job.items() if k not in ("prepared", "prefix")}, **outcome,
            "final_funds": final_funds, "terminal_assets": terminal, "initial_assets": initial,
            "prefix_sha256": prefix["prefix_sha256"]}


def development_jobs() -> list[dict]:
    protocol = read_json(ROOT / "configs/report2/protocol.json")
    jobs = []
    for case in protocol["sampling"]["development_cases"]:
        base = ROOT / "results/report2/manual_development/cases" / case["id"]
        settings = read_json(base / "prepared/settings.json")
        if settings["elasticity"] != 1.5:
            raise ValueError("Development selection uses the reference elasticity only.")
        for scenario in CONDITIONS:
            for policy in rule_variants.POLICIES:
                jobs.append({"case_id": case["id"], "elasticity": 1.5, "scenario": scenario, "policy": policy,
                             "prepared": str(base / "prepared/inputs"), "prefix": str(base / "warmup/prefix.json")})
    return jobs


def evaluation_jobs() -> list[dict]:
    sampling = read_json(ROOT / "configs/report2/sampling_manifest.json")
    jobs = []
    for block in sampling["evaluation_blocks"]:
        elasticities = [1.5] + ([0.75, 2.25] if block["diagnostic_subset"] else [])
        for e in elasticities:
            case = ROOT / "results/report2/production/cases" / block["block_id"] / f"elasticity_{e}"
            for scenario in CONDITIONS:
                for policy in rule_variants.POLICIES:
                    jobs.append({"block_id": block["block_id"], "elasticity": e, "scenario": scenario,
                                 "policy": policy, "diagnostic": bool(block["diagnostic_subset"]),
                                 "prepared": str(case / "inputs"), "prefix": str(case / "warmup/prefix.json")})
    return jobs


def run(jobs: list[dict], workers: int) -> pd.DataFrame:
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return pd.DataFrame(list(pool.map(run_one, jobs, chunksize=8)))


def stored_adaptive_branches() -> pd.DataFrame:
    """Response-period contribution of every planned adaptive baseline branch, read from its validated evidence."""
    plan = baseline_plan("all", ROOT)
    rows = []
    for episode in plan["episodes"]:
        if episode["policy"] != "adaptive":
            continue
        record, *_ = load_branch(ROOT / "results/report2" / BASELINE_DIR / "branches" / episode_identity(plan, episode),
                                None)
        rows.append({**{k: episode[k] for k in ("block_id", "elasticity", "scenario")},
                     "contribution": record["contribution"]})
    return pd.DataFrame(rows)


def check_adaptive_replay(evaluation: pd.DataFrame) -> int:
    """The replayed adaptive rule must reproduce every stored adaptive baseline branch."""
    stored = stored_adaptive_branches()
    replay = evaluation[evaluation["policy"] == "adaptive"]
    merged = replay.merge(stored, on=["block_id", "elasticity", "scenario"], suffixes=("", "_stored"),
                          validate="one_to_one")
    if len(merged) != len(stored) or (merged["contribution"] - merged["contribution_stored"]).abs().max() > 1e-6:
        raise ValueError("Replayed adaptive rule differs from the stored baseline evidence.")
    return len(merged)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)

    development = run(development_jobs(), args.workers)
    ranking = (development[development["policy"].isin(rule_variants.GRID)].groupby("policy")["contribution"].mean()
               .sort_values(ascending=False))
    selected = ranking.index[0]
    development.to_csv(OUT / "development.csv", index=False)

    evaluation = run(evaluation_jobs(), args.workers)
    checked = check_adaptive_replay(evaluation)
    evaluation.to_csv(OUT / "evaluation.csv", index=False)

    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "model_calls_made": 0,
        "declaration": f"{DECLARATION_FILE}#analyses.rule_variants",
        "declaration_sha256": hashlib.sha256((ROOT / DECLARATION_FILE).read_bytes()
                                             .replace(b"\r\n", b"\n")).hexdigest(),
        "selected_on_development": selected,
        "development_mean_contribution": ranking.round(3).to_dict(),
        "premium_only": rule_variants.PREMIUM_ONLY,
        "evaluation_runs": len(evaluation), "adaptive_replay_branches_matched": checked,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
