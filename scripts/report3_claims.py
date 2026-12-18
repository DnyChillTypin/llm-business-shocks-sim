"""Qualitative statements in the Report 2 manuscript, each checked against the Stage 5 analysis tables.

Numbers in the prose come from generated macros; words such as "never", "every" or "all four" cannot. Each
such statement is listed here once with the table it rests on and a predicate that must hold. The build checks
all of them before generating anything and lists them in the claim map.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from scripts.report3_tex import tables_file


@dataclass(frozen=True)
class Claim:
    key: str
    statement: str
    table: str
    holds: Callable[[dict], bool]


def _restarts_without_reserve(t: dict) -> bool:
    total = t["restart_summary"].set_index("cohort").loc["total"]
    return not total["cause_other"] and (
        total["restart_events"] - total["restarts_with_reserve"] == total["cause_no_failed_request"])


def _elasticity_control_never_ahead(t: dict) -> bool:
    el = t["elasticity_summary"]
    raw = el[(el["measure"] == "raw_vs_adaptive") & (el["scenario"] == "control")]
    return int(raw["n_positive"].max()) == 0


def _valuation_negative_without_holding(t: dict) -> bool:
    vs = t["valuation_sensitivity"]
    a0 = vs[(vs["kind"] == "holding") & (vs["holding_multiplier"] == 0) & (vs["comparator"] == "adaptive")]
    return bool((a0["mean"] < 0).all())


def _control_series_all_negative(t: dict) -> bool:
    control = t["heterogeneity"].set_index("scenario").loc["control"]
    return control["series_negative"] == control["n_series"]


def rule_main(t: dict) -> tuple[pd.DataFrame, str, str]:
    """Main-cohort rows of the rule-variant summary, with the selected and premium-only rule names."""
    meta = t["rule_variant_meta"].iloc[0]
    rs = t["rule_variant_summary"]
    return rs[rs["elasticity"] == 1.5].set_index("scenario"), meta["selected"], meta["premium_only"]


def _rule_beats_adaptive_everywhere(which: str) -> Callable[[dict], bool]:
    def holds(t: dict) -> bool:
        main, sel, prem = rule_main(t)
        name = sel if which == "selected" else prem
        return len(main) == 4 and bool((main[f"{name}_minus_adaptive"] > 0).all())
    return holds


def _selected_rule_ahead_of_llm(t: dict) -> bool:
    main, sel, _ = rule_main(t)
    return bool((main[f"llm_minus_{sel}"] < 0).all())


def _selected_rule_gap_larger(t: dict) -> bool:
    main, sel, _ = rule_main(t)
    return bool(((-main[f"llm_minus_{sel}"]) > (-main["mean_llm"] + main["mean_adaptive"])).all())


CLAIMS = [
    Claim("claim.main_no_ties", "Table caption: no block-condition pair of the main cohort is tied",
          "main_block_contrasts", lambda t: not (t["main_block_contrasts"]["raw_vs_adaptive"] == 0).any()),
    Claim("claim.restarts_without_reserve",
          "Every restart without a failed request is the only kind of restart without a reserve",
          "restart_summary", _restarts_without_reserve),
    Claim("claim.elasticity_control_never_ahead",
          "The LLM policy is never ahead under control in the elasticity cohort",
          "elasticity_summary", _elasticity_control_never_ahead),
    Claim("claim.errors_all_cash", "Every validation error was a cash-constraint violation",
          "error_taxonomy", lambda t: set(t["error_taxonomy"]["category"]) == {"cash"}),
    Claim("claim.llm_no_late_lost_sales", "The LLM policy had no lost sales on days 15-21 after any shock",
          "recovery_thresholds",
          lambda t: t["recovery_thresholds"].loc[lambda r: r["group"] == "llm", "lost_sales_15_21"].max() == 0),
    Claim("claim.valuation_negative_without_holding",
          "The contrast with the adaptive rule stays negative in every condition with no holding cost",
          "valuation_sensitivity", _valuation_negative_without_holding),
    Claim("claim.control_series_negative", "Every series has a negative mean contrast under control",
          "heterogeneity", _control_series_all_negative),
    Claim("claim.selected_rule_beats_adaptive",
          "The selected rule's mean contribution exceeds the adaptive rule's in all four main-cohort conditions",
          "rule_variant_summary", _rule_beats_adaptive_everywhere("selected")),
    Claim("claim.premium_rule_beats_adaptive",
          "The premium-only rule's mean contribution exceeds the adaptive rule's in all four main-cohort conditions",
          "rule_variant_summary", _rule_beats_adaptive_everywhere("premium")),
    Claim("claim.selected_rule_ahead_of_llm",
          "The LLM shortfall against the selected rule holds in every condition",
          "rule_variant_summary", _selected_rule_ahead_of_llm),
    Claim("claim.selected_rule_gap_larger",
          "The LLM shortfall is larger against the selected rule than against the adaptive rule",
          "rule_variant_summary", _selected_rule_gap_larger),
]


def check_claims(t: dict) -> None:
    failed = [c for c in CLAIMS if not c.holds(t)]
    if failed:
        raise ValueError("Manuscript statements no longer hold: "
                         + "; ".join(f"{c.key} ({c.statement})" for c in failed))


def claim_rows() -> list[dict]:
    """Claim-map rows for the checked statements (shape of `build_report3.manuscript_claim_map`)."""
    return [{"key": c.key, "kind": "prose_check", "value": "holds", "latex": "", "source": tables_file(c.table),
             "derivation": c.statement} for c in CLAIMS]
