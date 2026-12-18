"""LaTeX macros and tables for the post hoc analyses of the Report 2 revision (no model calls).

The analyses are declared in configs/report2/revision_analyses.json and computed by
src/analysis/report2_revision.py. Statements the prose makes about them are checked in
scripts/report3_claims.py.
"""
from __future__ import annotations

from scripts.report3_tex import (
    POLICY_NAMES, SCENARIO_TEX, SCENARIOS, SHOCKS, Values, filters_text, frac, num, numkey, pct, tables_file,
)
from src.agents import rule_variants
from src.analysis.revision_declaration import HOLDING_MULTIPLIERS, RECOVERY_TOLERANCES, SALVAGE_FRACTIONS

COHORT_NAMES = {"main": "Main", "history": "History", "elasticity": "Elasticity", "total": "Total"}


# ---------------------------------------------------------------- macros

def add_revision_macros(v: Values, t: dict) -> None:
    """Macros for the post hoc analyses of the revision (configs/report2/revision_analyses.json)."""
    src = tables_file("reliability_flow")
    for _, r in t["reliability_flow"].iterrows():
        b, where = f"flow.{r['cohort']}", f"row cohort={r['cohort']}"
        for c in ("completed_branches", "branches_with_restart", "restart_events", "ledger_attempts",
                  "attempts_in_interrupted_runs", "final_evidence_requests", "completed_decisions"):
            v.add(f"{b}.{c}", num(r[c]), src, f"{where}; column {c}")
        v.add(f"{b}.branch_restart_share", pct(r["branch_restart_share"], 2), src, f"{where}; column branch_restart_share")
        for c in ("requests_per_completed_decision", "attempts_per_completed_decision"):
            v.add(f"{b}.{c}", num(r[c], 2), src, f"{where}; column {c}")

    rc = t["restart_comparison"]
    src = tables_file("restart_comparison")
    d = rc["contribution_minus_peers"].dropna()
    v.add("rstc.n", str(len(rc)), src, "number of rows (restarted completed branches)")
    v.add("rstc.with_peers", str(len(d)), src, "rows with at least one never-restarted peer")
    v.add("rstc.mean", num(d.mean(), sign=True), src, "mean of contribution_minus_peers")
    v.add("rstc.median", num(d.median(), sign=True), src, "median of contribution_minus_peers")
    v.add("rstc.pos", str(int((d > 0).sum())), src, "count of contribution_minus_peers > 0")

    et = t["error_taxonomy"]
    src = tables_file("error_taxonomy")
    for (setting, stage), grp in et.groupby(["setting", "stage"]):
        b = f"err.{setting}.{stage}"
        v.add(f"{b}.total", num(grp["stage_total"].iloc[0]), src, f"rows setting={setting}, stage={stage}; stage_total")
        for _, r in grp.iterrows():
            where = f"row setting={setting}, stage={stage}, category={r['category']}"
            v.add(f"{b}.{r['category']}.share", pct(r["share_of_stage"]), src, f"{where}; column share_of_stage")
            v.add(f"{b}.{r['category']}.count", num(r["errors"]), src, f"{where}; column errors")

    v.add("err.all.total", num(et["errors"].sum()), src, "sum of column errors over all settings and stages")

    src = tables_file("recovery_thresholds")
    for _, r in t["recovery_thresholds"].iterrows():
        b, where = f"rect.{r['group']}.{r['scenario']}", f"row group={r['group']}, scenario={r['scenario']}"
        v.add(f"{b}.lost", num(r["lost_sales_15_21"], 1), src, f"{where}; column lost_sales_15_21 (mean units)")
        for tol in RECOVERY_TOLERANCES:
            v.add(f"{b}.rec{str(tol).replace('0.', '')}", pct(r[f"recovered_{tol}"], 0), src,
                  f"{where}; column recovered_{tol}")

    src = tables_file("latency_summary")
    for _, r in t["latency_summary"].iterrows():
        b, where = f"lat.{r['setting']}", f"row setting={r['setting']}"
        for c in ("p50", "p95", "p99", "max", "mean"):
            v.add(f"{b}.{c}", num(r[c], 1), src, f"{where}; column {c} (seconds)")
        for c in ("completed_requests", "returned_equals_requested"):
            v.add(f"{b}.{c}", num(r[c]), src, f"{where}; column {c}")

    src = tables_file("valuation_sensitivity")
    for _, r in t["valuation_sensitivity"].iterrows():
        tag = f"a{numkey(r['holding_multiplier'])}" if r["kind"] == "holding" else f"s{numkey(r['salvage_fraction'])}"
        b = f"valn.{tag}.{r['comparator']}.{r['scenario']}"
        where = "row " + filters_text(r, ["kind", "holding_multiplier", "salvage_fraction", "comparator", "scenario"])
        v.add(f"{b}.mean", num(r["mean"]), src, f"{where}; column mean")
        v.add(f"{b}.pos", str(int(r["n_positive"])), src, f"{where}; column n_positive")

    src = tables_file("heterogeneity")
    for _, r in t["heterogeneity"].iterrows():
        b, where = f"het.{r['scenario']}", f"row scenario={r['scenario']}"
        for c in ("q25", "q75", "median", "loso_mean_min", "loso_mean_max", "lowo_mean_min", "lowo_mean_max",
                  "series_mean_min", "series_mean_max"):
            v.add(f"{b}.{c.replace('_mean', '')}", num(r[c]), src, f"{where}; column {c}")
        for c in ("n_series", "series_negative"):
            v.add(f"{b}.{c}", str(int(r[c])), src, f"{where}; column {c}")
        for c in ("relative_median", "relative_q25", "relative_q75"):
            v.add(f"{b}.{c}", pct(r[c]).replace("-", "$-$", 1), src, f"{where}; column {c}")

    add_rule_macros(v, t)


def add_rule_macros(v: Values, t: dict) -> None:
    meta = t["rule_variant_meta"].iloc[0]
    sel, prem = meta["selected"], meta["premium_only"]
    src = "results/report2/analysis/rule_variants/manifest.json"
    v.add("rv.selected_tex", rule_variants.tex_label(sel), src, "selected_on_development")
    v.add("rv.adaptive_replay", num(meta["adaptive_replay_branches_matched"]), src, "adaptive_replay_branches_matched")
    rs = t["rule_variant_summary"]
    src = tables_file("rule_variant_summary")
    main = rs[rs["elasticity"] == 1.5].set_index("scenario")
    for e, part in rs.groupby("elasticity"):
        for _, r in part.iterrows():
            b, where = f"rv.{numkey(e)}.{r['scenario']}", "row " + filters_text(r, ["elasticity", "scenario"])
            for name, tag in ((sel, "sel"), (prem, "prem")):
                v.add(f"{b}.llm_minus_{tag}", num(r[f"llm_minus_{name}"]), src, f"{where}; column llm_minus_{name}")
                v.add(f"{b}.{tag}_minus_adaptive", num(r[f"{name}_minus_adaptive"], sign=True), src,
                      f"{where}; column {name}_minus_adaptive")
                v.add(f"{b}.{tag}_ahead", frac(r[f"{name}_ahead_of_adaptive"], r["n_blocks"]), src,
                      f"{where}; {name}_ahead_of_adaptive / n_blocks")
    # Ranges and counts quoted in the prose next to the rules table (wording checked in report3_claims).
    where = "rows elasticity=1.5"
    for key, column in (("sel_gain", f"{sel}_minus_adaptive"), ("prem_gain", f"{prem}_minus_adaptive"),
                        ("llm_gap", f"llm_minus_{sel}")):
        v.add(f"rv.{key}_min", num(main[column].min()), src, f"{where}; min of column {column}")
        v.add(f"rv.{key}_max", num(main[column].max()), src, f"{where}; max of column {column}")
    v.add("rv.llm_ahead_sel", str(int(main[f"llm_ahead_of_{sel}"].sum())), src, f"{where}; sum of llm_ahead_of_{sel}")
    v.add("rv.main_comparisons", str(int(main["n_blocks"].sum())), src, f"{where}; sum of n_blocks")
    others = rs[rs["elasticity"] != 1.5]
    v.add("rv.other_sel_ahead", str(int((others[f"{sel}_minus_adaptive"] > 0).sum())), src,
          f"rows elasticity!=1.5; count of {sel}_minus_adaptive > 0")
    v.add("rv.other_cells", str(len(others)), src, "number of rows with elasticity != 1.5")


# ---------------------------------------------------------------- tables

def table_flow(t) -> str:
    rows = []
    for _, r in t["reliability_flow"].iterrows():
        if r["cohort"] == "total":
            rows.append("\\midrule")
        d = r["completed_decisions"]
        rows.append(f"{COHORT_NAMES[r['cohort']]} & {num(r['completed_branches'])} & {num(r['branches_with_restart'])} & "
                    f"{num(r['ledger_attempts'])} & {num(r['final_evidence_requests'])} & "
                    f"{num(r['requests_per_completed_decision'], 2)} & {pct(r['first_pass_valid'] / d)} & "
                    f"{pct(r['successful_repairs'] / d)} & {pct(r['fallback_days'] / d)} & {num(r['total_exposure'], 2)} \\\\")
    return "\n".join(rows) + "\n"


def table_valuation(t) -> str:
    vs = t["valuation_sensitivity"]
    vs = vs[vs["comparator"] == "adaptive"]
    rows = []
    for sc in SCENARIOS:
        part = vs[vs["scenario"] == sc]
        cells = []
        for kind, col, values in (("holding", "holding_multiplier", HOLDING_MULTIPLIERS),
                                  ("salvage", "salvage_fraction", SALVAGE_FRACTIONS[1:])):
            for x in values:
                r = part[(part["kind"] == kind) & (part[col] == x)].iloc[0]
                cells.append(f"{num(r['mean'])} ({int(r['n_positive'])})")
        rows.append(f"{SCENARIO_TEX[sc]} & " + " & ".join(cells) + " \\\\")
    return "\n".join(rows) + "\n"


def table_heterogeneity(t) -> str:
    h = t["heterogeneity"].set_index("scenario")
    rows = []
    for sc in SCENARIOS:
        r = h.loc[sc]
        rel = lambda x: pct(x).replace("-", "$-$", 1)
        rows.append(f"{SCENARIO_TEX[sc]} & {num(r['median'])} & [{num(r['q25'])}; {num(r['q75'])}] & "
                    f"{int(r['series_negative'])}/{int(r['n_series'])} & [{num(r['loso_mean_min'])}; "
                    f"{num(r['loso_mean_max'])}] & [{num(r['lowo_mean_min'])}; {num(r['lowo_mean_max'])}] & "
                    f"{rel(r['relative_median'])} & [{rel(r['relative_q25'])}; {rel(r['relative_q75'])}] \\\\")
    return "\n".join(rows) + "\n"


def table_rules(t) -> str:
    rs = t["rule_variant_summary"]
    meta = t["rule_variant_meta"].iloc[0]
    sel, prem = meta["selected"], meta["premium_only"]
    main = rs[rs["elasticity"] == 1.5].set_index("scenario")
    rows = []
    for sc in SCENARIOS:
        r = main.loc[sc]
        rows.append(f"{SCENARIO_TEX[sc]} & {num(r['mean_llm'])} & {num(r['mean_adaptive'])} & {num(r['mean_fixed'])} & "
                    f"{num(r[f'mean_{sel}'])} & {num(r[f'mean_{prem}'])} & "
                    f"{frac(r[f'{sel}_ahead_of_adaptive'], r['n_blocks'])} & "
                    f"{frac(r[f'{prem}_ahead_of_adaptive'], r['n_blocks'])} \\\\")
    return "\n".join(rows) + "\n"


def table_grid(t) -> str:
    gr = t["rule_variant_grid"]
    meta = t["rule_variant_meta"].iloc[0]
    rows = []
    for policy in rule_variants.POLICIES:
        part = gr[gr["policy"] == policy].set_index("scenario")
        if policy == "adaptive":
            label = "Adaptive rule"
        else:
            label = rule_variants.tex_label(policy) + (" (selected)" if policy == meta["selected"] else "") + \
                    (" (premium-only)" if policy == meta["premium_only"] else "")
        cells = [num(part.loc[sc, "contribution"]) for sc in SCENARIOS]
        rows.append(f"{label} & " + " & ".join(cells) + f" & {num(part['development_mean_contribution'].iloc[0])} \\\\")
    return "\n".join(rows) + "\n"


def table_recthresholds(t) -> str:
    r = t["recovery_thresholds"].set_index(["scenario", "group"])
    rows = []
    for sc in SHOCKS:
        for i, grp in enumerate(("llm", "adaptive", "fixed")):
            x = r.loc[(sc, grp)]
            shares = " & ".join(pct(x[f"recovered_{tol}"], 0) for tol in RECOVERY_TOLERANCES)
            rows.append(f"{SCENARIO_TEX[sc] if i == 0 else ''} & {POLICY_NAMES[grp]} & {shares} & "
                        f"{num(x['lost_sales_15_21'], 1)} \\\\")
        if sc != SHOCKS[-1]:
            rows.append("\\addlinespace")
    return "\n".join(rows) + "\n"


REVISION_TABLES = {"tab_flow": table_flow, "tab_valuation": table_valuation, "tab_heterogeneity": table_heterogeneity,
                   "tab_rules": table_rules, "tab_grid": table_grid, "tab_recthresholds": table_recthresholds}

# Source and derivation of every generated table, for the manuscript claim map.
REVISION_TABLE_SOURCES = {
    "tab_flow": (tables_file("reliability_flow"),
                 "reliability_flow completed_branches, branches_with_restart, ledger_attempts, final_evidence_requests, "
                 "requests_per_completed_decision, first_pass_valid/successful_repairs/fallback_days over "
                 "completed_decisions, total_exposure"),
    "tab_valuation": (tables_file("valuation_sensitivity"),
                      "rows comparator=adaptive by scenario; mean (n_positive) for holding multipliers 0, 0.5, 1, 2 "
                      "and salvage fractions 0.75, 0.5"),
    "tab_heterogeneity": (tables_file("heterogeneity"),
                          "median (q25 to q75), series_negative/n_series, loso and lowo mean ranges, relative median (IQR)"),
    "tab_rules": (tables_file("rule_variant_summary"),
                  "rows elasticity=1.5 by scenario: mean_llm, mean_adaptive, mean_fixed, mean of selected and "
                  "premium-only rules, and their ahead_of_adaptive/n_blocks"),
    "tab_grid": (tables_file("rule_variant_grid"),
                 "mean contribution per policy and scenario (main cohort), development_mean_contribution"),
    "tab_recthresholds": (tables_file("recovery_thresholds"),
                          "recovered_0.1/0.2/0.3 shares and mean lost_sales_15_21 by scenario and group"),
}
