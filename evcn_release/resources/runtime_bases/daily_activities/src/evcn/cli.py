"""Engine-level command entry points and configuration-path handling.

The functions load settings, run a simulation, build a network or create
plots using the engine APIs. Relative paths are resolved from project_root().
The optional visualization entry point requires its separate visualization
module.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_script(name: str):
    """Import a script from the project's ``scripts/`` folder by name."""
    project_root = Path(__file__).resolve().parents[2]
    script_path = project_root / "scripts" / f"{name}.py"
    if not script_path.exists():
        raise FileNotFoundError(f"Console script wrapper could not locate {script_path}.")
    spec = importlib.util.spec_from_file_location(f"evcn.cli._{name}", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def run_scenario_main() -> int:
    """Run a single scenario by id (``evcn-run --scenario <id>``)."""
    return int(_load_script("run_scenario").main() or 0)


def run_parallel_main() -> int:
    """Run a scenario set in parallel (``evcn-run-parallel ...``)."""
    return int(_load_script("run_parallel").main() or 0)


def generate_population_main() -> int:
    """Generate the deterministic EV population cache (``evcn-generate-population``)."""
    return int(_load_script("generate_population").main() or 0)


def build_network_main() -> int:
    """Build the tiled Sioux-Falls / RBTS-6 network cache (``evcn-build-network``)."""
    return int(_load_script("build_network").main() or 0)


if __name__ == "__main__":
    sys.exit(run_scenario_main())
