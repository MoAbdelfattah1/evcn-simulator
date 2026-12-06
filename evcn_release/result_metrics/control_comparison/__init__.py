"""Measure the selected grid-control and partial-charging comparisons."""
from .measure import measure_comparison

_NAMES = {"ufi": "utilisation_increase_percent", "rconn": "connection_reliability_change", "wt": "waiting_time_increase_minutes", "ufr": "recovery_hours_after_restoration"}

def measure(run_paths):
    """Return each outage observation relative to the supplied matched normal."""
    roles = [key for key in run_paths if key != "normal"]
    rows = measure_comparison([run_paths[key] for key in roles], run_paths["normal"])
    return {role + "." + _NAMES[key]: row[key] for role, row in zip(roles, rows) for key in _NAMES}
