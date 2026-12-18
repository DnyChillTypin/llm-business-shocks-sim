"""Parameters of the post hoc revision analyses, read from their declaration.

configs/report2/revision_analyses.json is the single source for these values: the analysis
(`report2_revision`) and the build (`scripts/build_report3_revision.py`) both read them from here. This module
has no heavy imports, so the build can use it without loading the simulator.
"""
from __future__ import annotations

from pathlib import Path

from src.research.report2 import read_json

ROOT = Path(__file__).resolve().parents[2]
DECLARATION_FILE = "configs/report2/revision_analyses.json"

_ANALYSES = read_json(ROOT / DECLARATION_FILE)["analyses"]
HOLDING_MULTIPLIERS = tuple(float(a) for a in _ANALYSES["valuation_sensitivity"]["holding_multipliers"])
SALVAGE_FRACTIONS = tuple(float(s) for s in _ANALYSES["valuation_sensitivity"]["salvage_fractions"])
RECOVERY_TOLERANCES = tuple(float(x) for x in _ANALYSES["recovery_thresholds"]["tolerances"])
