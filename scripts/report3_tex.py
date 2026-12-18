"""LaTeX formatting primitives shared by the Report 2 build scripts (number formats, value registry, names)."""
from __future__ import annotations

import pandas as pd

SCENARIOS = ["control", "demand_surge", "demand_decline", "delivery_disruption"]
SHOCKS = SCENARIOS[1:]
SCENARIO_TEX = {"control": "Control", "demand_surge": "Demand surge", "demand_decline": "Demand decline",
                "delivery_disruption": "Delivery disruption"}
POLICY_NAMES = {"llm": "LLM", "adaptive": "Adaptive", "fixed": "Fixed"}


# ---------------------------------------------------------------- formatting

def num(x, digits=0, sign=False):
    """LaTeX number: thousands separators, true minus sign, optional explicit plus."""
    if pd.isna(x):
        return "--"
    text = f"{abs(x):,.{digits}f}".replace(",", "{,}")
    if round(x, digits) < 0:
        return f"$-${text}"
    return f"$+${text}" if sign and round(x, digits) > 0 else text


def pct(x, digits=1):
    return "--" if pd.isna(x) else f"{100 * x:.{digits}f}\\%"


def frac(a, b):
    return f"{int(a)}/{int(b)}"


def numkey(x) -> str:
    """Compact macro-key fragment for a number: 0.5 -> '0.5', 1.0 -> '1'."""
    return f"{x:g}"


# ---------------------------------------------------------------- macros

class Values(dict):
    """Typeset macro values (key -> LaTeX) with provenance: `source[key] = (source file, derivation)`."""

    def __init__(self):
        super().__init__()
        self.source: dict[str, tuple[str, str]] = {}

    def add(self, key: str, value: str, source: str, derivation: str) -> None:
        self[key] = value
        self.source[key] = (source, derivation)


def filters_text(row, keys) -> str:
    return ", ".join(f"{k}={row[k]}" for k in keys)


def tables_file(name: str) -> str:
    return f"results/report2/analysis/tables/{name}.csv"
