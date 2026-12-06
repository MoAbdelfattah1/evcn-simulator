"""Start the selected simulation code in a separate interpreter and workspace."""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys


def main() -> int:
    if os.environ.get("EVCN_DIAG_STACK_SECONDS"):
        import faulthandler
        faulthandler.dump_traceback_later(float(os.environ["EVCN_DIAG_STACK_SECONDS"]), repeat=False)
    runtime = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(runtime / "src"))
    from evcn.simulation import master
    cfg = json.loads((runtime / "scenario.json").read_text(encoding="utf-8"))
    if "--validate" in sys.argv[2:]:
        if not hasattr(master, "dry_validate_config"):
            print("This preserved implementation has no separate dry validation entry point. Use 'check' for input availability; no simulation was run.", file=sys.stderr)
            return 2
        result = master.dry_validate_config(cfg)
    else:
        result = master.run_simulation(cfg)
    (runtime.parent / "engine_return.json").write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    print("Finished. Outputs are in the selected run directory.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
