"""Report 2 Stage 5: offline analysis of the validated production evidence (no model calls).

Definitions follow the frozen protocol (`configs/report2/protocol.json`, "analysis"):

- Primary outcome: contribution summed over response days 8-21 (revenue - COGS - holding cost).
- Raw contrast: LLM(shock) - adaptive(shock), per condition.
- Control-adjusted interaction: (LLM_shock - LLM_control) - (adaptive_shock - adaptive_control).
- History contrasts: full - frozen and full - none, plus their shock-minus-control differences.
- Aggregation: LLM realizations are averaged within block x condition first; blocks are weighted equally.
- Inference: descriptive only (mean, median, range, sign counts); no intervals or significance tests.
- Recovery: first candidate day in 15..19 that starts 3 consecutive qualifying days (zero lost sales and
  |inventory - own paired-control inventory| <= 20% of max(control inventory, 1)); delay = day - 14;
  right-censored at day 21.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from src.experiments.report2_production import check_prior_claim
from src.research.report2 import read_json
from src.research.report2_production import baseline_plan, episode_identity, production_plan

ROOT = Path(__file__).resolve().parents[2]
CONDITIONS = ["control", "demand_surge", "demand_decline", "delivery_disruption"]
SHOCKS = CONDITIONS[1:]
FIRST_RESPONSE_DAY = 8
RESPONSE_DAYS = 14
FROZEN_TIMEOUT_SECONDS = 90
COHORT_DIRS = {"main": "production", "history": "history", "elasticity": "elasticity"}
BASELINE_DIR = "production/baselines"
EPISODE_KEYS = ["block_id", "store_id", "product_id", "window_id", "scenario", "history",
                "elasticity", "realization", "policy"]


# ---------------------------------------------------------------- branch-level metrics

def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def branch_outcomes(daily: pd.DataFrame, actions: list[dict]) -> dict:
    """Economic and service outcomes over the response period of one trajectory."""
    orders = [sum(a["order_quantity"] for a in act["actions"].values()) for act in actions]
    multipliers = [m for act in actions for m in (a["price_multiplier"] for a in act["actions"].values())]
    demand = daily["demand"].sum()
    return {
        "contribution": daily["contribution"].sum(),
        "revenue": daily["revenue"].sum(),
        "cogs": daily["cost_of_goods_sold"].sum(),
        "gross_margin": daily["revenue"].sum() - daily["cost_of_goods_sold"].sum(),
        "holding_cost": daily["holding_cost"].sum(),
        "demand": demand,
        "sales": daily["sales"].sum(),
        "lost_sales": daily["lost_sales"].sum(),
        "fill_rate": daily["sales"].sum() / demand if demand > 0 else 1.0,
        "stockout_days": int((daily["lost_sales"] > 0).sum()),
        "mean_inventory": daily["closing_inventory"].mean(),
        "terminal_inventory": daily["closing_inventory"].iloc[-1],
        "total_ordered": sum(orders),
        "order_days": sum(q > 0 for q in orders),
        "mean_price_multiplier": float(np.mean(multipliers)) if multipliers else np.nan,
        "discount_days": sum(m < 1 for m in multipliers),
        "premium_days": sum(m > 1 for m in multipliers),
    }


def api_usage(attempts: list[dict]) -> dict:
    """Usage from the final (validated) evidence of one branch; archived failures are counted elsewhere."""
    finished = [e for e in attempts if e.get("event") == "finished"]
    latencies = [e.get("latency_seconds") or 0.0 for e in finished]
    completed = [e for e in finished if e.get("status") == "completed"]
    return {
        "api_attempts": len(finished),
        "api_failed": len(finished) - len(completed),
        "input_tokens": sum((e.get("usage") or {}).get("prompt_tokens", 0) for e in completed),
        "output_tokens": sum((e.get("usage") or {}).get("completion_tokens", 0) for e in completed),
        "known_credits": sum(e.get("cost_usd") or 0.0 for e in completed),
        "latency_total": sum(latencies),
        "latency_max": max(latencies, default=0.0),
        "over_frozen_timeout": sum(1 for e in completed if (e.get("latency_seconds") or 0) > FROZEN_TIMEOUT_SECONDS),
    }


def recovery_delay(shock_inventory, shock_lost_sales, control_inventory, *, candidate_days=(15, 19),
                   consecutive=3, tolerance=0.20, last_day=21):
    """Frozen recovery rule. Inputs are 14-element sequences for days 8..21. Returns delay or None (censored)."""
    def qualifies(day):
        i = day - FIRST_RESPONSE_DAY
        ref = max(control_inventory[i], 1.0)
        return shock_lost_sales[i] == 0 and abs(shock_inventory[i] - control_inventory[i]) <= tolerance * ref

    for day in range(candidate_days[0], candidate_days[1] + 1):
        if day + consecutive - 1 > last_day:
            break
        if all(qualifies(d) for d in range(day, day + consecutive)):
            return day - 14
    return None


# ---------------------------------------------------------------- evidence loading

def branch_logs(actions: list[dict], attempts: list[dict]) -> tuple[list[dict], list[dict]]:
    """One LLM branch's validation errors (one row per message) and finished API requests."""
    errors = [{"date": action["date"], "stage": "first_response" if i == 0 else "repair", "message": message}
              for action in actions for i, message in enumerate(action.get("validation_errors", []))]
    requests = [{"status": e.get("status"), "latency_seconds": e.get("latency_seconds"),
                 "returned_model": e.get("returned_model"), "requested_model": e.get("requested_model"),
                 "input_tokens": (e.get("usage") or {}).get("prompt_tokens", 0),
                 "output_tokens": (e.get("usage") or {}).get("completion_tokens", 0),
                 "repair": str(e.get("logical_request_id", "")).endswith(":repair:1")}
                for e in attempts if e.get("event") == "finished"]
    return errors, requests


def load_branch(run_dir: Path, request_dir: Path | None) -> tuple[dict, pd.DataFrame, tuple[list[dict], list[dict]]]:
    """Validated outcomes, daily rows and (for LLM branches, else empty) the branch_logs of one branch."""
    summary = read_json(run_dir / "summary.json")
    manifest = read_json(run_dir / "run_manifest.json")
    prefix = read_json(run_dir / "prefix_audit.json")
    daily = pd.read_csv(run_dir / "daily_results.csv")
    actions = read_jsonl(run_dir / "actions.jsonl")
    if len(daily) != RESPONSE_DAYS or len(actions) != RESPONSE_DAYS:
        raise ValueError(f"{run_dir.name}: expected {RESPONSE_DAYS} response days")
    if summary.get("status") != "validated_complete" or not summary.get("accounting_reconciled"):
        raise ValueError(f"{run_dir.name}: branch not validated or accounting not reconciled")
    if abs(daily["contribution"].sum() - summary["post_split_contribution"]) > 1e-6:
        raise ValueError(f"{run_dir.name}: daily contribution does not reconcile with summary")
    if prefix.get("status") != "passed":
        raise ValueError(f"{run_dir.name}: prefix audit did not pass")
    record = {
        **branch_outcomes(daily, actions),
        "manifest_scenario": manifest["scenario"],
        "manifest_history": manifest["history"],
        "manifest_policy": manifest["policy"],
        "prefix_sha256": prefix["prefix_sha256"],
        "restored_state_sha256": prefix["restored_state_sha256"],
        "initial_assets": summary["initial_assets_at_split"],
        "terminal_assets": summary["terminal_assets"],
        "final_funds": summary["final_funds"],
        "completed_decisions": summary["completed_decisions"],
        "first_pass_valid": summary["first_pass_valid"],
        "repair_attempts": summary["repair_attempts"],
        "successful_repairs": summary["successful_repairs"],
        "fallback_days": summary["fallback_days"],
    }
    logs = [], []
    if request_dir is not None:
        attempts = read_jsonl(request_dir / "api_attempts.jsonl")
        record.update(api_usage(attempts))
        logs = branch_logs(actions, attempts)
    daily = daily.assign(day=range(FIRST_RESPONSE_DAY, FIRST_RESPONSE_DAY + RESPONSE_DAYS))
    return record, daily, logs


def verify_claim_evidence(batch_dir: Path, claim_path: Path, *, llm: bool) -> dict:
    """Verify a branch's evidence files against the hashes recorded in its claim; raise on any mismatch.

    Reuses the production runner's own check (`check_prior_claim`): claim and run-manifest status, the
    `evidence_sha256` file set of `evidence_hashes`, and the full `request_artifact_sha256` file map. For LLM
    branches the request-artifact hashes and directory are required, so that check cannot be skipped silently.
    """
    claim = read_json(claim_path)
    if llm:
        if not claim.get("request_artifact_sha256"):
            raise ValueError(f"LLM claim has no request_artifact_sha256: {claim_path.stem}")
        if not (batch_dir / "requests" / claim_path.stem).is_dir():
            raise ValueError(f"Request artifacts missing for LLM claim: {claim_path.stem}")
    if not claim.get("evidence_sha256"):
        raise ValueError(f"Claim has no evidence_sha256: {claim_path.stem}")
    check_prior_claim(batch_dir, claim_path)
    return claim


def claim_dirs(root: Path = ROOT) -> list[Path]:
    results = root / "results/report2"
    return [results / folder / "claims" for folder in COHORT_DIRS.values()] + [results / BASELINE_DIR / "claims"]


def evidence_fingerprint(root: Path = ROOT) -> dict:
    """Fingerprint of the evidence and analysis code that a cache of loaded evidence depends on.

    Hashes every claim file (each claim carries its branch's evidence and request-artifact hashes) together
    with the source of this analysis module (line endings normalised).
    """
    digest = hashlib.sha256()
    files = 0
    for folder in claim_dirs(root):
        for path in sorted(folder.glob("*.json")):
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode() + b"\n")
            files += 1
    source = hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    digest.update(b"analysis_source:" + source.encode())
    return {"fingerprint": digest.hexdigest(), "claim_files": files, "analysis_source_sha256": source}


class Evidence(NamedTuple):
    """Everything the analysis reads from the validated branches, loaded once by `load_evidence`."""
    episodes: pd.DataFrame           # one row per branch
    daily: pd.DataFrame              # one row per branch and response day
    validation_errors: pd.DataFrame  # LLM branches: one row per validation message (branch_logs)
    requests: pd.DataFrame           # LLM branches: one row per finished API request (branch_logs)
    integrity: dict


def load_evidence(root: Path = ROOT) -> Evidence:
    """Load every planned LLM and baseline branch; fail if any planned branch is missing or inconsistent.

    Every branch's evidence files are verified against the hashes recorded in its claim before loading.
    """
    results = root / "results/report2"
    records, dailies, error_rows, request_rows = [], [], [], []
    verified = {"llm": 0, "baseline": 0}

    def add(plan, batch_dir, label, with_requests):
        for episode in plan["episodes"]:
            identity = episode_identity(plan, episode)
            claim_path = batch_dir / "claims" / f"{identity}.json"
            if not claim_path.exists() or read_json(claim_path).get("status") != "validated_complete":
                raise ValueError(f"Missing validated branch {identity} in {batch_dir}")
            claim = verify_claim_evidence(batch_dir, claim_path, llm=with_requests)
            verified["llm" if with_requests else "baseline"] += 1
            if claim["episode"] != episode:
                raise ValueError(f"Claim episode differs from frozen plan for {identity}")
            branch = batch_dir / "branches" / identity
            requests = batch_dir / "requests" / identity if with_requests else None
            record, daily, (branch_errors, branch_requests) = load_branch(branch, requests)
            if (record["manifest_scenario"], record["manifest_history"]) != (episode["scenario"], episode["history"]):
                raise ValueError(f"Run manifest differs from plan for {identity}")
            meta = {"identity": identity, "source": label, **{k: episode[k] for k in EPISODE_KEYS}}
            records.append({**meta, **record})
            error_rows.extend({"identity": identity, "source": label, **e} for e in branch_errors)
            request_rows.extend({"identity": identity, "source": label, **r} for r in branch_requests)
            dailies.append(daily.assign(**{k: meta[k] for k in ("identity", "source", "block_id", "scenario",
                                                                "history", "elasticity", "realization", "policy")}))

    for cohort, folder in COHORT_DIRS.items():
        add(production_plan(cohort, root), results / folder, cohort, True)
    add(baseline_plan("all", root), results / BASELINE_DIR, "baseline", False)

    episodes = pd.DataFrame(records)
    daily = pd.concat(dailies, ignore_index=True)

    # Matched-prefix integrity: one prefix and restored state per block x elasticity across every policy.
    groups = episodes.groupby(["block_id", "elasticity"])
    integrity = {
        "llm_branches": int((episodes["source"] != "baseline").sum()),
        "baseline_branches": int((episodes["source"] == "baseline").sum()),
        "prefix_groups": int(groups.ngroups),
        "prefix_groups_with_single_prefix": int((groups["prefix_sha256"].nunique() == 1).sum()),
        "prefix_groups_with_single_restored_state": int((groups["restored_state_sha256"].nunique() == 1).sum()),
        "daily_rows": int(len(daily)),
        "evidence_hash_verified_llm_branches": verified["llm"],
        "evidence_hash_verified_baseline_branches": verified["baseline"],
    }
    if integrity["prefix_groups_with_single_prefix"] != integrity["prefix_groups"]:
        raise ValueError("Matched-prefix check failed: a block/elasticity group has more than one prefix")
    return Evidence(episodes, daily, pd.DataFrame(error_rows), pd.DataFrame(request_rows), integrity)


# ---------------------------------------------------------------- recovery

PAIRING_KEY = ["source", "block_id", "history", "elasticity", "realization", "policy"]


def paired_trajectories(episodes: pd.DataFrame, daily: pd.DataFrame):
    """Yield (episode row, shock daily rows, control daily rows) for every shocked trajectory in `episodes`.

    Each shocked trajectory is paired with the control trajectory of the same source, block, history,
    elasticity, realization index and policy; daily rows are sorted by day.
    """
    by_branch = {ident: g.sort_values("day") for ident, g in
                 daily[daily["identity"].isin(episodes["identity"])].groupby("identity")}
    controls = episodes[episodes["scenario"] == "control"].set_index(PAIRING_KEY)["identity"]
    for row in episodes[episodes["scenario"] != "control"].itertuples(index=False):
        yield row, by_branch[row.identity], by_branch[controls.loc[tuple(getattr(row, k) for k in PAIRING_KEY)]]


def add_recovery(episodes: pd.DataFrame, daily: pd.DataFrame) -> pd.DataFrame:
    """Attach recovery delay to shock trajectories, pairing each with its own control trajectory."""
    delays = {row.identity: recovery_delay(shock["closing_inventory"].to_numpy(), shock["lost_sales"].to_numpy(),
                                           control["closing_inventory"].to_numpy())
              for row, shock, control in paired_trajectories(episodes, daily)}
    out = episodes.copy()
    out["recovery_delay"] = [np.nan if delays.get(i) is None else delays[i] for i in out["identity"]]
    out["recovered"] = np.where(out["scenario"] == "control", np.nan, out["recovery_delay"].notna().astype(float))
    return out


# ---------------------------------------------------------------- contrasts

OUTCOMES = ["contribution", "revenue", "cogs", "gross_margin", "holding_cost", "sales", "fill_rate",
            "lost_sales", "stockout_days", "mean_inventory", "terminal_inventory", "total_ordered",
            "mean_price_multiplier", "discount_days", "premium_days", "terminal_assets"]


def setting_of(history: str, elasticity: float) -> str:
    """Setting label of an LLM branch: main, history_<variant> or elasticity_<e>."""
    if history != "full":
        return f"history_{history}"
    return "main" if elasticity == 1.5 else f"elasticity_{elasticity}"


def llm_settings(episodes: pd.DataFrame, diagnostic_blocks: set[str]) -> pd.DataFrame:
    """LLM branches labelled by setting. Main full-history branches are reused for history/elasticity."""
    llm = episodes[episodes["source"] != "baseline"].copy()
    llm["setting"] = [setting_of(h, e) for h, e in zip(llm["history"], llm["elasticity"])]
    llm["diagnostic"] = llm["block_id"].isin(diagnostic_blocks)
    return llm


def block_means(llm: pd.DataFrame) -> pd.DataFrame:
    """Average realizations within block x condition x history x elasticity; keep the realization range."""
    keys = ["block_id", "scenario", "history", "elasticity"]
    mean = llm.groupby(keys)[OUTCOMES].mean()
    spread = llm.groupby(keys)["contribution"].agg(["min", "max", "count"])
    spread.columns = ["contribution_min", "contribution_max", "realizations"]
    return mean.join(spread).reset_index()


def paired_contrasts(llm_blocks: pd.DataFrame, baselines: pd.DataFrame) -> pd.DataFrame:
    """Block-level LLM vs adaptive/fixed contrasts, plus control-adjusted interactions."""
    base = baselines.pivot_table(index=["block_id", "scenario", "elasticity"], columns="policy",
                                 values=OUTCOMES).reset_index()
    base.columns = ["_".join(c).strip("_") if isinstance(c, tuple) else c for c in base.columns]
    df = llm_blocks.merge(base, on=["block_id", "scenario", "elasticity"], how="left", validate="many_to_one")
    if df["contribution_adaptive"].isna().any():
        raise ValueError("Missing matched baseline for an LLM block")
    for policy in ("adaptive", "fixed"):
        df[f"raw_vs_{policy}"] = df["contribution"] - df[f"contribution_{policy}"]
    df["fill_rate_diff_pp"] = 100 * (df["fill_rate"] - df["fill_rate_adaptive"])
    df["mean_inventory_diff"] = df["mean_inventory"] - df["mean_inventory_adaptive"]
    df["lost_sales_diff"] = df["lost_sales"] - df["lost_sales_adaptive"]
    control = df[df["scenario"] == "control"].set_index(["block_id", "history", "elasticity"])
    for policy in ("adaptive", "fixed"):
        ctrl = control[f"raw_vs_{policy}"]
        df[f"adjusted_vs_{policy}"] = [
            np.nan if s == "control" else r - ctrl.loc[(b, h, e)]
            for s, r, b, h, e in zip(df["scenario"], df[f"raw_vs_{policy}"], df["block_id"], df["history"], df["elasticity"])]
    return df


def describe(values: pd.Series) -> dict:
    v = values.dropna()
    return {"n_blocks": int(len(v)), "mean": v.mean(), "median": v.median(), "min": v.min(), "max": v.max(),
            "n_positive": int((v > 0).sum()), "n_negative": int((v < 0).sum())}


def summarize(df: pd.DataFrame, by: list[str], columns: list[str]) -> pd.DataFrame:
    rows = []
    for keys, group in df.groupby(by, sort=False):
        keys = keys if isinstance(keys, tuple) else (keys,)
        for column in columns:
            if group[column].notna().any():
                rows.append({**dict(zip(by, keys)), "measure": column, **describe(group[column])})
    return pd.DataFrame(rows)


def history_contrasts(llm_blocks: pd.DataFrame, diagnostic_blocks: set[str]) -> pd.DataFrame:
    """Full minus frozen / none per block x condition, and the shock-minus-control difference."""
    blocks = llm_blocks[(llm_blocks["elasticity"] == 1.5) & llm_blocks["block_id"].isin(diagnostic_blocks)]
    wide = blocks.pivot_table(index=["block_id", "scenario"], columns="history",
                              values=["contribution", "fill_rate"]).reset_index()
    rows = []
    for ablation in ("frozen", "none"):
        part = pd.DataFrame({
            "block_id": wide["block_id"], "scenario": wide["scenario"], "ablation": ablation,
            "full_contribution": wide[("contribution", "full")],
            "ablation_contribution": wide[("contribution", ablation)],
            "full_minus_ablation": wide[("contribution", "full")] - wide[("contribution", ablation)],
            "fill_rate_diff_pp": 100 * (wide[("fill_rate", "full")] - wide[("fill_rate", ablation)]),
        })
        ctrl = part[part["scenario"] == "control"].set_index("block_id")["full_minus_ablation"]
        part["shock_minus_control"] = [np.nan if s == "control" else d - ctrl.loc[b]
                                       for s, d, b in zip(part["scenario"], part["full_minus_ablation"], part["block_id"])]
        rows.append(part)
    return pd.concat(rows, ignore_index=True)


def reliability(llm: pd.DataFrame, diagnostic_blocks: set[str] | None = None) -> pd.DataFrame:
    """Decision provenance with explicit denominators, from final validated evidence.

    With `diagnostic_blocks`, adds a `main_diagnostic` row: the main full-history branches restricted to the
    diagnostic blocks, i.e. the matched reference for the history and elasticity cohorts.
    """
    groups = list(llm.groupby("setting", sort=False))
    if diagnostic_blocks is not None:
        groups.append(("main_diagnostic",
                       llm[(llm["setting"] == "main") & llm["block_id"].isin(diagnostic_blocks)]))
    rows = []
    for setting, g in groups:
        decisions = g["completed_decisions"].sum()
        repairs = g["repair_attempts"].sum()
        rows.append({
            "setting": setting, "branches": len(g), "blocks": g["block_id"].nunique() if "block_id" in g else np.nan,
            "scheduled_decisions": len(g) * RESPONSE_DAYS,
            "completed_decisions": decisions,
            "first_pass_valid": g["first_pass_valid"].sum(),
            "first_pass_valid_share": g["first_pass_valid"].sum() / decisions,
            "repair_attempts": repairs, "repair_attempt_share": repairs / decisions,
            "successful_repairs": g["successful_repairs"].sum(),
            "successful_repair_share": g["successful_repairs"].sum() / decisions,
            "repair_success_rate": g["successful_repairs"].sum() / repairs if repairs else np.nan,
            "fallback_days": g["fallback_days"].sum(), "fallback_share": g["fallback_days"].sum() / decisions,
            "api_attempts": g["api_attempts"].sum(), "attempts_per_decision": g["api_attempts"].sum() / decisions,
            "input_tokens": g["input_tokens"].sum(), "output_tokens": g["output_tokens"].sum(),
            "known_credits": g["known_credits"].sum(),
            "credits_per_branch": g["known_credits"].sum() / len(g),
            "api_seconds_per_decision": g["latency_total"].sum() / decisions,
            "branches_with_fallback": int((g["fallback_days"] > 0).sum()),
        })
    return pd.DataFrame(rows)


def operational_accounting(episodes: pd.DataFrame, root: Path = ROOT) -> pd.DataFrame:
    """All ledger attempts per cohort, including interrupted runs archived during recovery."""
    ledger = root / "results/budgets/stage2_pilot_v1.sqlite"
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = pd.read_sql_query(
            "SELECT run_id, status, reserved_nanos, actual_nanos, uncertainty_reason, "
            "id IN (SELECT attempt_id FROM bounded_holds) AS held FROM attempts", db)
        total_nanos = db.execute(
            "SELECT SUM(CASE WHEN status='settled' THEN actual_nanos "
            "ELSE MAX(reserved_nanos, COALESCE(actual_nanos,0)) END) FROM attempts").fetchone()[0]
    out = []
    llm = episodes[episodes["source"] != "baseline"]
    for cohort, folder in COHORT_DIRS.items():
        ids = set(llm.loc[llm["source"] == cohort, "identity"])
        part = rows[rows["run_id"].isin(ids)]
        final = llm.loc[llm["source"] == cohort]
        settled = part[part["status"] == "settled"]
        unsettled = part[part["status"] != "settled"]
        out.append({
            "cohort": cohort,
            "ledger_attempts": len(part),
            "final_evidence_attempts": int(final["api_attempts"].sum()),
            "attempts_in_interrupted_runs": len(part) - int(final["api_attempts"].sum()),
            "known_credits": settled["actual_nanos"].sum() / 1e9,
            "unknown_charge_reserves": unsettled["reserved_nanos"].sum() / 1e9,
            "unknown_charge_attempts": len(unsettled),
            "unheld_unsettled_attempts": int((unsettled["held"] == 0).sum()),
            "total_exposure": (settled["actual_nanos"].sum() + unsettled["reserved_nanos"].sum()) / 1e9,
            "recoveries": sum(1 for p in (root / "results/report2" / folder).glob("recovery*")
                              if p.is_dir() and p.name[8:].isdigit()),
        })
    table = pd.DataFrame(out)
    table.attrs["project_exposure"] = total_nanos / 1e9
    return table


# ---------------------------------------------------------------- restarts

RESTART_CAUSES = [  # (group, pattern on the failure category); first match wins
    ("timeout", r"^api_APITimeoutError"),
    ("process_interrupted", r"^process_interrupted"),
    ("connection_error", r"^api_APIConnectionError"),
    ("server_error", r"^api_InternalServerError"),
    ("rate_limit", r"^api_RateLimitError"),
    ("no_failed_request", r"^no_failed_request$"),
]


def restart_cause(proposal: dict) -> str:
    """Failure category of the request that stopped the branch, or `no_failed_request`."""
    reason = (proposal.get("failed_attempt") or {}).get("uncertainty_reason")
    if not reason:
        failed = (proposal.get("accounting") or {}).get("failed_requests") or []
        if failed:
            reason = max(failed, key=lambda f: f.get("started_at_utc") or "").get("failure_category")
    return reason or "no_failed_request"


def cause_group(cause: str) -> str:
    return next((group for group, pattern in RESTART_CAUSES if re.search(pattern, cause)), "other")


def restart_events(root: Path = ROOT) -> pd.DataFrame:
    """One row per supervised restart (recoveryN directory) across the three LLM cohorts."""
    rows = []
    for cohort, folder in COHORT_DIRS.items():
        dirs = [p for p in (root / "results/report2" / folder).glob("recovery*") if p.is_dir() and p.name[8:].isdigit()]
        for d in sorted(dirs, key=lambda p: int(p.name[8:])):
            proposal = read_json(d / "recovery_proposal.json")
            receipt = read_json(d / "recovery_receipt.json")
            if receipt.get("interrupted_identity") != proposal.get("interrupted_identity"):
                raise ValueError(f"{cohort}/{d.name}: receipt and proposal name different branches")
            cause = restart_cause(proposal)
            http = re.search(r"_http_(\d+)$", cause)
            rows.append({
                "cohort": cohort, "recovery": d.name, "recovery_number": int(d.name[8:]),
                "interrupted_identity": proposal["interrupted_identity"],
                "interrupted_index": proposal.get("interrupted_index"),
                "cause": cause, "cause_group": cause_group(cause), "http_status": int(http.group(1)) if http else np.nan,
                "held_credits": float(proposal.get("held_credits") or 0.0),
                "receipt_approved_held_credits": float(receipt.get("approved_held_credits") or 0.0),
                "receipt_status": receipt.get("status"),
            })
    return pd.DataFrame(rows)


def restart_summary(events: pd.DataFrame) -> pd.DataFrame:
    """Restart events, distinct restarted branches and cause counts per cohort, plus a total row."""
    groups = [g for g, _ in RESTART_CAUSES] + ["other"]
    rows = []
    for cohort, g in list(events.groupby("cohort", sort=False)) + [("total", events)]:
        rows.append({
            "cohort": cohort, "restart_events": len(g),
            "distinct_branches": int(g[["cohort", "interrupted_identity"]].drop_duplicates().shape[0]),
            "restarts_with_reserve": int((g["held_credits"] > 0).sum()),
            "held_credits": g["held_credits"].sum(),
            "receipts_with_different_approved_hold": int(
                ((g["held_credits"] - g["receipt_approved_held_credits"]).abs() > 1e-12).sum()),
            **{f"cause_{c}": int((g["cause_group"] == c).sum()) for c in groups},
        })
    return pd.DataFrame(rows)
