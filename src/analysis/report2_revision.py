"""Post hoc, exploratory analyses for the Report 2 revision (no model calls).

Declared in configs/report2/revision_analyses.json before they were computed. None replaces a frozen
estimand: every table here is labelled post hoc in the manuscript. Inputs are the validated evidence already
loaded once by `report2_stage5.load_evidence`; nothing here reads the branch folders again.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

from src.analysis.report2_stage5 import CONDITIONS, Evidence, paired_trajectories, recovery_delay, setting_of
from src.analysis.revision_declaration import HOLDING_MULTIPLIERS, RECOVERY_TOLERANCES, SALVAGE_FRACTIONS
from src.research.report2 import read_json
from src.research.report2_production import production_plan

ROOT = Path(__file__).resolve().parents[2]
# Written by scripts/run_report2_rule_variants.py, which must run before the Stage 5 analysis.
RULE_VARIANT_RESULTS = "results/report2/analysis/rule_variants"


def main_cohort(episodes: pd.DataFrame) -> pd.DataFrame:
    """Main-cohort trajectories (full history, elasticity 1.5): LLM branches and their matched baselines."""
    return episodes[(episodes["elasticity"] == 1.5) & (episodes["history"] == "full")
                    & episodes["source"].isin(["main", "baseline"])]


# ---------------------------------------------------------------- terminal value and holding cost (P1.2)

def valuation_sensitivity(episodes: pd.DataFrame, main_blocks: pd.DataFrame) -> pd.DataFrame:
    """Main cohort: LLM (runs averaged per block) minus adaptive, re-scored under each valuation scenario."""
    main = main_cohort(episodes)
    scenarios = [("holding", a, 1.0) for a in HOLDING_MULTIPLIERS] + [("salvage", 1.0, s) for s in SALVAGE_FRACTIONS[1:]]
    rows = []
    for kind, a, s in scenarios:
        scored = main.assign(score=main["gross_margin"] - a * main["holding_cost"]
                             - (1 - s) * main["terminal_stock_value"])
        llm = scored[scored["policy"] == "llm_with_fallback"].groupby(["block_id", "scenario"])["score"].mean()
        for comparator in ("adaptive", "fixed"):
            base = scored[scored["policy"] == comparator].set_index(["block_id", "scenario"])["score"]
            diff = (llm - base).dropna()
            if len(diff) != len(main_blocks):
                raise ValueError("Valuation sensitivity lost a block-condition pair")
            for scenario in CONDITIONS:
                d = diff.xs(scenario, level="scenario")
                rows.append({"kind": kind, "holding_multiplier": a, "salvage_fraction": s, "comparator": comparator,
                             "scenario": scenario, "n_blocks": len(d), "mean": d.mean(), "median": d.median(),
                             "n_positive": int((d > 0).sum()), "n_tied": int((d == 0).sum())})
    table = pd.DataFrame(rows)
    base = table[(table.kind == "holding") & (table.holding_multiplier == 1.0)]
    expected = main_blocks.groupby("scenario")["raw_vs_adaptive"].mean()
    check = base[base.comparator == "adaptive"].set_index("scenario")["mean"]
    if (check - expected.loc[check.index]).abs().max() > 1e-6:
        raise ValueError("Valuation scenario a=1, s=1 does not reproduce the primary contrast")
    return table


# ---------------------------------------------------------------- heterogeneity (P1.3)

def heterogeneity(main_blocks: pd.DataFrame, episodes: pd.DataFrame) -> pd.DataFrame:
    """Spread of the block contrasts; a series is a store-product pair, a window one of its evaluation windows."""
    ids = episodes[["block_id", "store_id", "product_id", "window_id"]].drop_duplicates()
    df = main_blocks.merge(ids, on="block_id", how="left", validate="many_to_one")
    df["series"] = df["store_id"] + "/" + df["product_id"]
    df["window"] = df["window_id"]
    df["relative_vs_adaptive"] = df["raw_vs_adaptive"] / df["contribution_adaptive"]
    rows = []
    for scenario, g in df.groupby("scenario", sort=False):
        x = g["raw_vs_adaptive"]
        series_mean = g.groupby("series")["raw_vs_adaptive"].mean()
        loso = [g.loc[g["series"] != s, "raw_vs_adaptive"].mean() for s in g["series"].unique()]
        lowo = [g.loc[g["window"] != w, "raw_vs_adaptive"].mean() for w in g["window"].unique()]
        window_mean = g.groupby("window")["raw_vs_adaptive"].mean()
        rows.append({
            "scenario": scenario, "n_blocks": len(g), "n_series": g["series"].nunique(),
            "mean": x.mean(), "median": x.median(), "q25": x.quantile(.25), "q75": x.quantile(.75),
            "n_positive": int((x > 0).sum()), "n_tied": int((x == 0).sum()),
            "series_negative": int((series_mean < 0).sum()), "series_mean_min": series_mean.min(),
            "series_mean_max": series_mean.max(), "window_mean_min": window_mean.min(),
            "window_mean_max": window_mean.max(),
            "loso_mean_min": min(loso), "loso_mean_max": max(loso),
            "lowo_mean_min": min(lowo), "lowo_mean_max": max(lowo),
            "relative_median": g["relative_vs_adaptive"].median(),
            "relative_q25": g["relative_vs_adaptive"].quantile(.25),
            "relative_q75": g["relative_vs_adaptive"].quantile(.75),
            "adaptive_contribution_min": g["contribution_adaptive"].min(),
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- operational audit (P1.4, P0.8)

ERROR_CATEGORIES = [  # (category, pattern on the validation message); first match wins
    ("cash", r"exceeds current funds"),
    ("not_finished", r"did not finish normally"),
    ("tool_or_refusal", r"tool calls or refusal"),
    ("action_keys", r"Action keys must exactly match"),
    ("field_set", r"exactly order_quantity and price_multiplier"),
    ("quantity", r"Quantity must be"),
    ("price_multiplier", r"Price multiplier must be"),
    ("duplicate_key", r"Duplicate JSON key"),
    ("json_parse", r"Expecting|Extra data|Unterminated|Invalid control|JSON|delimiter"),
]


def error_category(message: str) -> str:
    return next((c for c, p in ERROR_CATEGORIES if re.search(p, message)), "other")


def with_setting(rows: pd.DataFrame, llm: pd.DataFrame) -> pd.DataFrame:
    """Label per-branch log rows (keyed by source and identity) with their branch's setting."""
    setting = {(s, i): setting_of(h, e) for s, i, h, e in zip(llm["source"], llm["identity"], llm["history"],
                                                               llm["elasticity"])}
    return rows.assign(setting=[setting[key] for key in zip(rows["source"], rows["identity"])])


def error_taxonomy(errors: pd.DataFrame) -> pd.DataFrame:
    errors = errors.assign(category=errors["message"].map(error_category))
    table = errors.groupby(["setting", "stage", "category"]).size().rename("errors").reset_index()
    totals = errors.groupby(["setting", "stage"]).size().rename("stage_total")
    table = table.join(totals, on=["setting", "stage"])
    table["share_of_stage"] = table["errors"] / table["stage_total"]
    return table


def latency_summary(requests: pd.DataFrame) -> pd.DataFrame:
    rows = []
    groups = list(requests.groupby("setting", sort=False)) + [("all", requests)]
    for setting, g in groups:
        ok = g[g["status"] == "completed"]
        lat = ok["latency_seconds"].astype(float)
        rows.append({"setting": setting, "finished_requests": len(g), "completed_requests": len(ok),
                     "p50": lat.quantile(.5), "p95": lat.quantile(.95), "p99": lat.quantile(.99), "max": lat.max(),
                     "mean": lat.mean(), "input_tokens_mean": ok["input_tokens"].mean(),
                     "output_tokens_mean": ok["output_tokens"].mean(),
                     "repair_requests": int(ok["repair"].sum()),
                     "returned_model_values": json.dumps(ok["returned_model"].fillna("missing").value_counts().to_dict()),
                     "returned_equals_requested": int((ok["returned_model"] == ok["requested_model"]).sum())})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- reliability selection (P0.7)

PEER_MEASURES = {"contribution": "contribution_minus_peers", "first_pass_valid": "first_pass_minus_peers",
                 "fallback_days": "fallback_minus_peers"}


def restart_comparison(llm: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Restarted completed branches versus never-restarted runs of the same block, condition and setting.

    A branch without a never-restarted peer gets peers = 0 and missing differences.
    """
    restarted = set(zip(events["cohort"], events["interrupted_identity"]))
    df = llm.assign(restarted=[(s, i) in restarted for s, i in zip(llm["source"], llm["identity"])])
    if df["restarted"].sum() != len(restarted):
        raise ValueError("A restarted branch is not among the completed LLM branches")
    keys = ["block_id", "scenario", "history", "elasticity"]
    peers = df[~df["restarted"]].groupby(keys)
    peer_means = peers[list(PEER_MEASURES)].mean().join(peers.size().rename("peers"))
    out = df[df["restarted"]].join(peer_means, on=keys, rsuffix="_peers")
    out["peers"] = out["peers"].fillna(0).astype(int)
    for measure, name in PEER_MEASURES.items():
        out[name] = out[measure] - out[f"{measure}_peers"]
    out = out.rename(columns={"source": "cohort"})
    return out[["cohort", "identity", *keys, "peers", *PEER_MEASURES.values()]].reset_index(drop=True)


FLOW_COLUMNS = ["cohort", "planned_branches", "completed_branches", "branches_with_restart", "restart_events",
                "branch_restart_share", "ledger_attempts", "attempts_in_interrupted_runs", "final_evidence_requests",
                "completed_decisions", "requests_per_completed_decision", "attempts_per_completed_decision",
                "first_pass_valid", "repair_attempts", "successful_repairs", "fallback_days", "known_credits_final",
                "known_credits_all", "total_exposure"]


def reliability_flow(llm: pd.DataFrame, events: pd.DataFrame, ops: pd.DataFrame,
                     planned: dict[str, int]) -> pd.DataFrame:
    """Per LLM cohort and in total: planned and completed branches, restarts, requests and decision provenance."""
    ledger = ops.set_index("cohort")
    rows = []
    for cohort, g in llm.groupby("source", sort=False):
        ev = events[events["cohort"] == cohort]
        o = ledger.loc[cohort]
        rows.append({
            "cohort": cohort, "planned_branches": planned[cohort], "completed_branches": len(g),
            "branches_with_restart": ev["interrupted_identity"].nunique(), "restart_events": len(ev),
            "ledger_attempts": int(o["ledger_attempts"]),
            "attempts_in_interrupted_runs": int(o["attempts_in_interrupted_runs"]),
            "final_evidence_requests": int(g["api_attempts"].sum()),
            **{c: int(g[c].sum()) for c in ("completed_decisions", "first_pass_valid", "repair_attempts",
                                            "successful_repairs", "fallback_days")},
            "known_credits_final": g["known_credits"].sum(), "known_credits_all": o["known_credits"],
            "total_exposure": o["total_exposure"],
        })
    out = pd.DataFrame(rows)
    out = pd.concat([out, pd.DataFrame([{"cohort": "total", **{c: out[c].sum() for c in out.columns if c != "cohort"}}])],
                    ignore_index=True)
    out["branch_restart_share"] = out["branches_with_restart"] / out["completed_branches"]
    out["requests_per_completed_decision"] = out["final_evidence_requests"] / out["completed_decisions"]
    out["attempts_per_completed_decision"] = out["ledger_attempts"] / out["completed_decisions"]
    return out[FLOW_COLUMNS]


# ---------------------------------------------------------------- recovery (P1.5)

def recovery_thresholds(episodes: pd.DataFrame, daily: pd.DataFrame) -> pd.DataFrame:
    """Main blocks at elasticity 1.5: recovery share under several tolerances; lost sales on days 15-21.

    Pairing as in the frozen rule (`report2_stage5.paired_trajectories`).
    """
    rows = []
    for r, shock, control in paired_trajectories(main_cohort(episodes), daily):
        rec = {"group": "llm" if r.policy == "llm_with_fallback" else r.policy, "scenario": r.scenario,
               "lost_sales_15_21": shock.loc[shock["day"] >= 15, "lost_sales"].sum(),
               "control_lost_sales_15_21": control.loc[control["day"] >= 15, "lost_sales"].sum()}
        for tol in RECOVERY_TOLERANCES:
            rec[f"recovered_{tol}"] = recovery_delay(shock["closing_inventory"].to_numpy(),
                                                     shock["lost_sales"].to_numpy(),
                                                     control["closing_inventory"].to_numpy(),
                                                     tolerance=tol) is not None
        rows.append(rec)
    df = pd.DataFrame(rows)
    agg = {f"recovered_{t}": "mean" for t in RECOVERY_TOLERANCES}
    agg.update(lost_sales_15_21="mean", control_lost_sales_15_21="mean")
    out = df.groupby(["group", "scenario"]).agg(agg)
    out["trajectories"] = df.groupby(["group", "scenario"]).size()
    return out.reset_index()


# ---------------------------------------------------------------- rule variants (P1.1)

def rule_variant_tables(episodes: pd.DataFrame, root: Path = ROOT) -> dict[str, pd.DataFrame]:
    folder = root / RULE_VARIANT_RESULTS
    if not (folder / "evaluation.csv").exists():
        raise FileNotFoundError(f"No rule-variant results in {folder}: run scripts/run_report2_rule_variants.py first")
    manifest = read_json(folder / "manifest.json")
    ev = pd.read_csv(folder / "evaluation.csv")
    selected, premium = manifest["selected_on_development"], manifest["premium_only"]
    llm = (episodes[(episodes["source"] != "baseline") & (episodes["history"] == "full")]
           .groupby(["block_id", "elasticity", "scenario"])["contribution"].mean().rename("llm"))
    fixed = (episodes[episodes["policy"] == "fixed"].set_index(["block_id", "elasticity", "scenario"])["contribution"]
             .rename("fixed"))
    wide = ev.pivot_table(index=["block_id", "elasticity", "scenario"], columns="policy", values="contribution")
    # Elasticities 0.75 and 2.25 exist only for the diagnostic blocks, so the inner joins keep exactly those.
    wide = wide.join(llm, how="inner").join(fixed, how="inner").reset_index()

    rows = []
    for e in (1.5, 0.75, 2.25):
        part = wide[wide["elasticity"] == e]
        for scenario in CONDITIONS:
            g = part[part["scenario"] == scenario]
            row = {"elasticity": e, "scenario": scenario, "n_blocks": len(g)}
            for name in ("llm", "adaptive", "fixed", selected, premium):
                row[f"mean_{name}"] = g[name].mean()
            for name in (selected, premium):
                d = g["llm"] - g[name]
                row[f"llm_minus_{name}"] = d.mean()
                row[f"llm_ahead_of_{name}"] = int((d > 0).sum())
                a = g[name] - g["adaptive"]
                row[f"{name}_minus_adaptive"] = a.mean()
                row[f"{name}_ahead_of_adaptive"] = int((a > 0).sum())
            rows.append(row)
    summary = pd.DataFrame(rows)
    main = ev[ev["elasticity"] == 1.5]
    grid = main.groupby(["policy", "scenario"])[["contribution", "fill_rate", "terminal_inventory",
                                                "holding_cost"]].mean().reset_index()
    dev = pd.read_csv(folder / "development.csv").groupby("policy")["contribution"].mean().rename(
        "development_mean_contribution").reset_index()
    grid = grid.merge(dev, on="policy", how="left")
    return {"rule_variant_summary": summary, "rule_variant_grid": grid,
            "rule_variant_meta": pd.DataFrame([{"selected": selected, "premium_only": premium,
                                                "evaluation_runs": manifest["evaluation_runs"],
                                                "adaptive_replay_branches_matched":
                                                    manifest["adaptive_replay_branches_matched"]}])}


# ---------------------------------------------------------------- entry point

def revision_tables(evidence: Evidence, t: dict, root: Path = ROOT) -> dict:
    # V_end: purchase-cost value of stock on hand and paid orders in transit after day 21.
    episodes = evidence.episodes
    episodes = episodes.assign(terminal_stock_value=episodes["terminal_assets"] - episodes["final_funds"])
    llm = episodes[episodes["source"] != "baseline"]
    main_blocks = t["main_block_contrasts"]
    out = {
        "valuation_sensitivity": valuation_sensitivity(episodes, main_blocks),
        "heterogeneity": heterogeneity(main_blocks, episodes),
        "restart_comparison": restart_comparison(llm, t["restart_events"]),
        "reliability_flow": reliability_flow(llm, t["restart_events"], t["operational_accounting"],
                                             {c: len(production_plan(c, root)["episodes"]) for c in llm["source"].unique()}),
        "recovery_thresholds": recovery_thresholds(episodes, evidence.daily),
        "error_taxonomy": error_taxonomy(with_setting(evidence.validation_errors, llm)),
        "latency_summary": latency_summary(with_setting(evidence.requests, llm)),
    }
    out.update(rule_variant_tables(episodes, root))
    return out
