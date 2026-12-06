#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PAPER_ROOT = ROOT.parent
V9_SCRIPT = (
    PAPER_ROOT
    / "results_final_artifacts_v9"
    / "build_table3_paper_format_v9.py"
)


def load_v9_module():
    spec = importlib.util.spec_from_file_location("table_v9", V9_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {V9_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V9 = load_v9_module()


