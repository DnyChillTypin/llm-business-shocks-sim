"""Post hoc revision analyses: rule variants, error taxonomy, heterogeneity and valuation."""
import math
import random
import unittest

import pandas as pd

from scripts.report3_claims import CLAIMS, check_claims, claim_rows
from src.agents import rule_variants
from src.analysis.report2_revision import error_category, heterogeneity, valuation_sensitivity


def observation(history, inventory=10, on_order=0, funds=1e6, elasticity=1.5):
    return {"funds": funds, "price_multipliers": [0.9, 1.0, 1.1], "elasticity_assumption": elasticity,
            "products": {"P1": {"inventory": inventory, "on_order": on_order, "unit_cost": 6.0,
                                "training_mean_demand": 50.0, "max_order_quantity": 500,
                                "history": [{"date": f"d{i}", "reference_demand": v} for i, v in enumerate(history)]}}}


class RuleVariantTests(unittest.TestCase):
    def test_grid_and_names(self):
        self.assertEqual(len(rule_variants.GRID), 9)
        self.assertEqual(rule_variants.GRID[rule_variants.PREMIUM_ONLY], (5, 1.1))
        self.assertEqual(rule_variants.POLICIES, ("adaptive", *rule_variants.GRID))
        self.assertEqual(rule_variants.tex_label("order7_price0.9"), "$k=7$, $m=0.9$")

    def test_order_up_to_expected_demand_at_price(self):
        obs = observation([100.0] * 14, inventory=20, on_order=30)
        action = rule_variants.choose(obs, "order5_price1.1")["P1"]
        self.assertEqual(action["price_multiplier"], 1.1)
        self.assertEqual(action["order_quantity"], math.ceil(5 * 100 * 1.1 ** -1.5 - 20 - 30))

    def test_empty_history_uses_training_mean_and_cash_caps(self):
        obs = observation([], inventory=0)
        self.assertEqual(rule_variants.choose(obs, "order3_price1.0")["P1"]["order_quantity"], 150)
        poor = observation([], inventory=0, funds=6.0 * 7.5)
        self.assertEqual(rule_variants.choose(poor, "order3_price1.0")["P1"]["order_quantity"], 7)

    def test_order5_price1_matches_frozen_adaptive_ordering(self):
        """rule_variants copies the ordering core of baselines.choose_actions (which is hash-pinned and cannot be
        shared): at k=5 and m=1.0 the expected demand is the plain 14-day mean, so order quantities must agree."""
        rng = random.Random(0)
        for _ in range(200):
            products = {f"P{i}": {"inventory": rng.randint(0, 400), "on_order": rng.randint(0, 200),
                                  "unit_cost": rng.choice([0.5, 3.0, 6.0, 25.0]),
                                  "training_mean_demand": rng.uniform(1, 120),
                                  "max_order_quantity": rng.choice([50, 500, 5000]), "reference_price": 10.0,
                                  "history": [{"date": f"d{d}", "reference_demand": rng.uniform(0, 150)}
                                              for d in range(rng.choice([0, 1, 7, 14, 30]))]}
                        for i in range(rng.randint(1, 6))}
            obs = {"funds": rng.choice([0.0, 40.0, 900.0, 1e6]), "price_multipliers": [0.9, 1.0, 1.1],
                   "elasticity_assumption": rng.choice([0.75, 1.5, 2.25]), "products": products}
            adaptive = rule_variants.choose(obs, "adaptive")
            variant = rule_variants.choose(obs, "order5_price1.0")
            self.assertEqual({s: a["order_quantity"] for s, a in variant.items()},
                             {s: a["order_quantity"] for s, a in adaptive.items()})

    def test_disallowed_multiplier_rejected(self):
        obs = observation([1.0])
        obs["price_multipliers"] = [1.0]
        with self.assertRaises(ValueError):
            rule_variants.choose(obs, "order5_price1.1")


class ErrorTaxonomyTests(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(error_category("Combined purchase cost exceeds current funds."), "cash")
        self.assertEqual(error_category("Expecting value: line 1 column 1 (char 0)"), "json_parse")
        self.assertEqual(error_category("Completion did not finish normally."), "not_finished")
        self.assertEqual(error_category("Price multiplier must be one of the observed allowed values."),
                         "price_multiplier")
        self.assertEqual(error_category("something new"), "other")


class HeterogeneityAndValuationTests(unittest.TestCase):
    def blocks(self):
        rows = []
        for series in ("S001_P0001", "S002_P0002"):
            for w in (1, 2, 3):
                for sc in ("control", "demand_surge", "demand_decline", "delivery_disruption"):
                    rows.append({"block_id": f"{series}_eval_{w}", "scenario": sc,
                                 "raw_vs_adaptive": -100.0 * w, "contribution_adaptive": 1000.0})
        return pd.DataFrame(rows)

    def test_series_and_window_from_identifiers(self):
        ids = pd.DataFrame([{"block_id": f"S00{s}_P000{s}_eval_{w}", "store_id": f"S00{s}", "product_id": f"P000{s}",
                             "window_id": f"eval_{w}"} for s in (1, 2) for w in (1, 2, 3)])
        h = heterogeneity(self.blocks(), ids).set_index("scenario")
        self.assertEqual(h.loc["control", "n_series"], 2)
        self.assertAlmostEqual(h.loc["control", "lowo_mean_min"], -250.0)
        self.assertAlmostEqual(h.loc["control", "lowo_mean_max"], -150.0)
        self.assertAlmostEqual(h.loc["control", "relative_median"], -0.2)

    def test_primary_scenario_reproduces_contrast(self):
        episodes, blocks = [], []
        for b in ("S001_P0001_eval_1", "S001_P0001_eval_2"):
            for sc in ("control", "demand_surge", "demand_decline", "delivery_disruption"):
                for policy, gm, h, v, runs in (("llm_with_fallback", 100.0, 30.0, 500.0, 3),
                                               ("adaptive", 120.0, 5.0, 50.0, 1), ("fixed", 110.0, 4.0, 40.0, 1)):
                    for r in range(runs):
                        episodes.append({"block_id": b, "scenario": sc, "policy": policy, "elasticity": 1.5,
                                         "history": "full", "source": "main" if runs == 3 else "baseline",
                                         "gross_margin": gm + r, "holding_cost": h, "terminal_stock_value": v})
                blocks.append({"block_id": b, "scenario": sc, "raw_vs_adaptive": (101 - 30) - (120 - 5)})
        table = valuation_sensitivity(pd.DataFrame(episodes), pd.DataFrame(blocks))
        a0 = table[(table.kind == "holding") & (table.holding_multiplier == 0) & (table.comparator == "adaptive")]
        self.assertTrue((a0["mean"] == 101 - 120).all())
        s = table[(table.kind == "salvage") & (table.salvage_fraction == 0.5) & (table.comparator == "adaptive")]
        self.assertTrue((s["mean"] == (101 - 30 - 250) - (120 - 5 - 25)).all())


def claim_tables(**overrides):
    """Minimal analysis tables on which every manuscript claim holds."""
    scenarios = ["control", "demand_surge", "demand_decline", "delivery_disruption"]
    sel = "order7_price1.1"
    t = {
        "main_block_contrasts": pd.DataFrame({"raw_vs_adaptive": [-5.0, -3.0]}),
        "restart_summary": pd.DataFrame([{"cohort": "total", "cause_other": 0, "restart_events": 10,
                                          "restarts_with_reserve": 7, "cause_no_failed_request": 3}]),
        "elasticity_summary": pd.DataFrame([{"measure": "raw_vs_adaptive", "scenario": "control", "n_positive": 0}]),
        "error_taxonomy": pd.DataFrame({"category": ["cash", "cash"]}),
        "recovery_thresholds": pd.DataFrame({"group": ["llm", "adaptive"], "lost_sales_15_21": [0.0, 4.0]}),
        "valuation_sensitivity": pd.DataFrame([{"kind": "holding", "holding_multiplier": 0.0, "comparator": "adaptive",
                                                "mean": -1.0}]),
        "heterogeneity": pd.DataFrame([{"scenario": "control", "series_negative": 12, "n_series": 12}]),
        "rule_variant_meta": pd.DataFrame([{"selected": sel, "premium_only": "order5_price1.1"}]),
        "rule_variant_summary": pd.DataFrame([{"elasticity": 1.5, "scenario": s, f"llm_minus_{sel}": -500.0,
                                               "mean_llm": 100.0, "mean_adaptive": 300.0,
                                               f"{sel}_minus_adaptive": 300.0, "order5_price1.1_minus_adaptive": 200.0}
                                              for s in scenarios]),
    }
    t.update(overrides)
    return t


class ManuscriptClaimTests(unittest.TestCase):
    def test_every_claim_holds_on_consistent_tables(self):
        check_claims(claim_tables())
        self.assertEqual(len(claim_rows()), len(CLAIMS))
        self.assertEqual(len({c.key for c in CLAIMS}), len(CLAIMS))

    def test_broken_statement_is_named(self):
        tied = claim_tables(main_block_contrasts=pd.DataFrame({"raw_vs_adaptive": [-5.0, 0.0]}))
        with self.assertRaisesRegex(ValueError, "claim.main_no_ties"):
            check_claims(tied)
        mixed = claim_tables(error_taxonomy=pd.DataFrame({"category": ["cash", "json_parse"]}))
        with self.assertRaisesRegex(ValueError, "claim.errors_all_cash"):
            check_claims(mixed)


if __name__ == "__main__":
    unittest.main()
