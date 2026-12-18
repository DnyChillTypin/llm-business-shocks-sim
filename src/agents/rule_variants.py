"""Post hoc rule baselines for the Report 2 revision (configs/report2/revision_analyses.json).

Not part of the frozen protocol: `src/agents/baselines.py` (fixed, adaptive) is unchanged. This module owns
the grid, the variant names and their labels; nothing else parses a variant name.
"""
from __future__ import annotations

import math

DAYS = (3, 5, 7)
MULTIPLIERS = (0.9, 1.0, 1.1)


def variant_name(days: int, multiplier: float) -> str:
    return f"order{days}_price{multiplier:.1f}"


GRID = {variant_name(d, m): (d, m) for d in DAYS for m in MULTIPLIERS}  # name -> (days k, price multiplier m)
PREMIUM_ONLY = variant_name(5, 1.1)
POLICIES = ("adaptive", *GRID)  # the frozen adaptive rule is replayed alongside the grid as a check


def tex_label(name: str) -> str:
    days, multiplier = GRID[name]
    return f"$k={days}$, $m={multiplier:.1f}$"


def order_up_to_actions(observation: dict, days: int, multiplier: float) -> dict:
    """Static price; order up to `days` of expected demand at that price, net of the inventory position."""
    if multiplier not in observation["price_multipliers"]:
        raise ValueError("Price multiplier is not allowed in this observation.")
    elasticity = observation["elasticity_assumption"]
    remaining = observation["funds"]
    actions = {}
    for sku, product in observation["products"].items():
        past = product["history"][-14:]
        mean = sum(r["reference_demand"] for r in past) / len(past) if past else product["training_mean_demand"]
        expected = mean * multiplier ** -elasticity
        target = max(0, math.ceil(days * expected - product["inventory"] - product["on_order"]))
        affordable = max(0, math.floor(remaining / product["unit_cost"]))
        quantity = min(target, product["max_order_quantity"], affordable)
        remaining -= quantity * product["unit_cost"]
        actions[sku] = {"order_quantity": quantity, "price_multiplier": multiplier}
    return actions


def choose(observation: dict, name: str) -> dict:
    """Actions of policy `name` (one of POLICIES) for one observation."""
    if name == "adaptive":
        # Imported on use: baselines loads the vendored simulator, which reading the grid does not need.
        from src.agents.baselines import choose_actions
        return choose_actions(observation, "adaptive")
    return order_up_to_actions(observation, *GRID[name])
