"""Executable specification of the Report 2 simulator, as described in the manuscript (Section 3).

These tests pin the facts the paper states about timing, information and accounting, so that the
written specification and the code cannot drift apart. They use a frozen development case only.
"""
import math
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src.agents.baselines import choose_actions
from src.envs.kaggle_retailbench import KaggleRetailEnvironment
from src.experiments.kaggle import apply_actions
from src.experiments.report2 import treat_history
from src.experiments.report2_fixtures import prepare_case
from src.research.report2 import ROOT, PROTOCOL, read_json

PROTOCOL_JSON = read_json(ROOT / PROTOCOL)
CASE = PROTOCOL_JSON["sampling"]["development_cases"][0]


def hold(observation, quantity=0, multiplier=1.0):
    return {sku: {"order_quantity": quantity, "price_multiplier": multiplier} for sku in observation["products"]}


class SimulatorSpecificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.prepared = prepare_case(CASE, Path(cls._tmp.name) / "case")
        cls.manifest = read_json(cls.prepared / "manifest.json")
        cls.product = cls.manifest["catalog"][0]
        cls.sku = cls.product["sku_id"]
        cls.settings = cls.manifest["settings"]
        cls.episode = pd.read_csv(cls.prepared / "episode.csv")
        cls.runs = 0

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def env(self, scenario):
        type(self).runs += 1
        return KaggleRetailEnvironment(self.prepared, Path(self._tmp.name) / f"run{self.runs}", scenario)

    def base_demand(self, day):
        start = date.fromisoformat(self.manifest["test_start"])
        target = (start + timedelta(days=day - 1)).isoformat()
        row = self.episode[(self.episode["Date"] == target) & (self.episode["Product ID"].astype(str) == self.sku)]
        return float(row["Demand"].iloc[0])

    # ------------------------------------------------------------ initial conditions

    def test_initial_conditions(self):
        p = self.product
        self.assertAlmostEqual(p["unit_cost"], self.settings["purchase_cost_ratio"] * p["reference_price"])
        self.assertEqual(p["max_order_quantity"], math.ceil(p["training_mean_demand"] * self.settings["max_order_days"]))
        self.assertAlmostEqual(self.manifest["initial_funds"],
                               p["training_mean_demand"] * p["unit_cost"] * self.settings["initial_cash_days"])
        env = self.env("control")
        obs = env.observe()
        self.assertEqual(obs["products"][self.sku]["inventory"], p["initial_inventory"])
        self.assertEqual(obs["products"][self.sku]["on_order"], 0)
        # Pre-window history: the dataset's demand for the 14 days before the episode, oldest first.
        history = obs["products"][self.sku]["history"]
        self.assertEqual(len(history), 14)
        self.assertTrue(all(row["date"] < obs["date"] for row in history))

    # ------------------------------------------------------------ one day, by hand

    def test_one_day_by_hand(self):
        """Prices, then the paid order, then demand and sales, then holding cost on closing stock."""
        env = self.env("demand_surge")
        p, s = self.product, self.settings
        for _ in range(7):  # days 1-7: no shock, hold price, no orders
            apply_actions(env, env.observe(), hold(env.observe()))
        obs = env.observe()
        opening, funds = obs["products"][self.sku]["inventory"], obs["funds"]
        quantity, m = 10, 0.9
        apply_actions(env, obs, hold(obs, quantity, m))
        row = env.ledger[-1]
        requested = math.floor(self.base_demand(8) * s["surge_multiplier"] * m ** -s["elasticity"] + 0.5)
        sold = min(opening, requested)
        closing = opening - sold
        price = m * p["reference_price"]
        holding = s["holding_cost_ratio"] * p["unit_cost"] * closing
        self.assertEqual(row["demand"], requested)
        self.assertEqual(row["sales"], sold)
        self.assertEqual(row["lost_sales"], requested - sold)
        self.assertEqual(row["closing_inventory"], closing)
        self.assertAlmostEqual(row["contribution"], sold * (price - p["unit_cost"]) - holding, places=6)
        # The order is paid when placed; revenue is received the same day; holding cost is then charged.
        self.assertAlmostEqual(env.funds, funds - quantity * p["unit_cost"] + sold * price - holding, places=6)

    # ------------------------------------------------------------ lead times and order crossing

    def test_disruption_lead_time_is_fixed_at_order_date_and_orders_cross(self):
        env = self.env("delivery_disruption")
        seen_lead = {}
        orders = {7: 3, 14: 5, 15: 7}  # distinct quantities identify each order
        arrivals = {}
        for day in range(1, 22):
            obs = env.observe()
            seen_lead[day] = obs["lead_days"]
            before = obs["products"][self.sku]["inventory"]
            apply_actions(env, obs, hold(obs, orders.get(day, 0)))
            row = env.ledger[-1]
            if row["arrivals_next_day"]:
                arrivals[day + 1] = row["arrivals_next_day"]
            self.assertLessEqual(row["sales"], before)  # sales come only from stock on hand at the start of the day
            if not env.done:  # arrivals are added after the day's sales, before the next observation
                self.assertEqual(env.observe()["products"][self.sku]["inventory"],
                                 row["closing_inventory"] + row["arrivals_next_day"])
        # The current lead time is observable: 2 days outside the shock window, 5 days on days 8-14.
        self.assertEqual({d for d, v in seen_lead.items() if v == 5}, set(range(8, 15)))
        # Day-7 order: 2-day lead (arrives day 9). Day-14 order: 5-day lead (day 19). Day-15 order: 2-day lead
        # (day 17), so it overtakes the day-14 order.
        self.assertEqual(arrivals, {9: 3, 17: 7, 19: 5})

    # ------------------------------------------------------------ information set

    def test_history_is_uncensored_price_normalised_requested_demand(self):
        env = self.env("demand_surge")
        s = self.settings
        for day in range(1, 12):  # no replenishment: stock eventually runs out
            obs = env.observe()
            apply_actions(env, obs, hold(obs, 0, 1.1))
        rows = env.ledger
        self.assertTrue(any(r["lost_sales"] > 0 for r in rows), "fixture should reach a stockout")
        history = {h["date"]: h["reference_demand"] for h in env.observe()["products"][self.sku]["history"]}
        for r in rows[-11:]:
            if r["date"] in history:
                # Requested (not sold) demand, divided back to the reference price.
                self.assertAlmostEqual(history[r["date"]], r["demand"] * 1.1 ** s["elasticity"], places=9)
        # Nothing about the shock schedule or multiplier is observable.
        obs = env.observe()
        flat = repr(obs)
        for word in ("surge", "decline", "shock", "multiplier\": 1.5"):
            self.assertNotIn(word, flat)
        self.assertNotIn("scenario", obs)

    def test_history_treatments_never_expose_current_or_future_rows(self):
        env = self.env("control")
        for _ in range(9):
            apply_actions(env, env.observe(), hold(env.observe()))
        obs = env.observe()
        frozen = {self.sku: obs["products"][self.sku]["history"][:-2]}
        for variant in ("full", "frozen", "none"):
            treated = treat_history(obs, variant, frozen)
            rows = treated["products"][self.sku]["history"]
            self.assertTrue(all(r["date"] < obs["date"] for r in rows))
        self.assertEqual(treat_history(obs, "none", frozen)["products"][self.sku]["history"], [])
        bad = dict(obs)
        bad["products"] = {self.sku: dict(obs["products"][self.sku],
                                          history=[{"date": obs["date"], "reference_demand": 1.0}])}
        with self.assertRaises(ValueError):
            treat_history(bad, "full", frozen)

    # ------------------------------------------------------------ the adaptive rule

    def test_adaptive_rule_empty_history_pending_orders_and_cash(self):
        env = self.env("control")
        obs = env.observe()
        p = obs["products"][self.sku]
        # Empty history: the demand estimate falls back to the training-period mean.
        empty = treat_history(obs, "none", {})
        mean = p["training_mean_demand"]
        expected = max(0, math.ceil(5 * mean - p["inventory"] - p["on_order"]))
        expected = min(expected, p["max_order_quantity"], math.floor(obs["funds"] / p["unit_cost"]))
        self.assertEqual(choose_actions(empty, "adaptive")[self.sku]["order_quantity"], expected)
        # Ordering uses the inventory position (on hand + on order); pricing uses on-hand coverage only.
        pending = dict(obs, products={self.sku: dict(p, on_order=p["inventory"] + 10_000)})
        action = choose_actions(pending, "adaptive")[self.sku]
        self.assertEqual(action["order_quantity"], 0)
        self.assertEqual(action["price_multiplier"], choose_actions(obs, "adaptive")[self.sku]["price_multiplier"])
        # Cash caps the order quantity.
        poor = dict(obs, funds=3.5 * p["unit_cost"], products={self.sku: dict(p, inventory=0)})
        self.assertEqual(choose_actions(poor, "adaptive")[self.sku]["order_quantity"], 3)
        # Fixed rule: training mean, reference price.
        self.assertEqual(choose_actions(obs, "fixed")[self.sku]["price_multiplier"], 1.0)


if __name__ == "__main__":
    unittest.main()
