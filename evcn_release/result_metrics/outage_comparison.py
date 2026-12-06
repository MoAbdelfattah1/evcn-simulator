"""Utilisation peak and sustained recovery for a D4 outage comparison.

No original module is imported: its top-level mkdir/plot calls are intentionally excluded.
NumPy and pandas are the same dependencies used by the original functions.
"""
from __future__ import annotations
from pathlib import Path
from types import SimpleNamespace
import json
import numpy as np
import pandas as pd

RECOV_BAND = 40.0      # recovery band: 40 percent above matched normal

SUSTAIN_H = 24.0       # the worst curve must stay below the band for a full day (skips daily spikes)

UF_FLOOR = 0.05

def outage_timing(path: Path) -> tuple[int, float, float]:
    cfg = json.load(open(path / "config_snapshot.json", encoding="utf-8"))["outage"]
    return int(cfg.get("injection_day", 3)), float(cfg.get("outage_start_hour", 12.0)), float(
        cfg["outage_duration_h"]
    )

def envelope_recovery(curves, duration):
    """Recovery = first time the WORST curve in the panel drops below RECOV_BAND and stays
    below it for SUSTAIN_H. Returns hours after restoration (or None if never)."""
    idx = sorted(set().union(*[set(c["t"]) for c in curves]))
    mat = np.vstack([pd.Series(c["v"], index=c["t"]).reindex(idx).fillna(0.0).to_numpy() for c in curves])
    env = smooth(np.nanmax(mat, axis=0))
    t = np.asarray(idx, float)
    n = int(round(SUSTAIN_H / 0.5)); pk = int(np.nanargmax(env))
    for i in range(pk, len(env) - n + 1):
        if np.nanmax(env[i:i + n]) < RECOV_BAND:
            return float(t[i] - duration)
    return None

def baseline():
    n = pd.read_csv(base.ROOT / "N1_normal_v3_14d_final_ng_nightch" / "aggregated_metrics.csv",
                    usecols=["day", "day_type", "time_bin", "district_id", "uf"])
    n = n[(n.day >= 3) & (n.district_id != 1)]
    return n.groupby(["day_type", "time_bin", "district_id"], as_index=False).uf.mean().rename(columns={"uf": "base_uf"})

def smooth(v, w=12):
    return pd.Series(v).rolling(w, center=True, min_periods=1).median().clip(lower=0.0).to_numpy()

def curve(reg, normal, districts, duration):
    p = reg[(districts, duration)]
    sd, sh, _ = base.outage_timing(p)
    df = pd.read_csv(p / "aggregated_metrics.csv",
                     usecols=["day", "day_type", "time_bin", "district_id", "hour_of_day", "uf"])
    df = df[(df.district_id != 1) & (~df.district_id.isin(districts))].merge(
        normal, on=["day_type", "time_bin", "district_id"], how="left")
    df["rel_h"] = (df.day - sd) * 24.0 + df.hour_of_day - sh
    df = df[df.rel_h >= 0.0].copy()
    df["incr"] = ((df.uf - df.base_uf) / df.base_uf.clip(lower=UF_FLOOR) * 100.0).clip(lower=0.0)
    # Select the largest receiving-district increase at each time step, then smooth.
    g = df.loc[df.groupby("rel_h").incr.idxmax()][["rel_h", "incr", "district_id"]].sort_values("rel_h")
    t = g.rel_h.to_numpy(float)
    v = smooth(g.incr.to_numpy())                    # centred rolling median
    dist = g.district_id.to_numpy(int)
    pk = int(np.nanargmax(v))
    return {"districts": districts, "duration": duration, "t": t, "v": v, "dist": dist,
            "peak_t": float(t[pk]), "peak_v": float(v[pk]), "peak_recv": int(dist[pk]),
            "horizon_day": float((t[-1] - duration) / 24.0)}

class _NormalInputRoot:
    """Resolve the original normal-folder literal to an explicitly supplied result directory."""
    def __init__(self, directory):
        self.directory = Path(directory)
    def __truediv__(self, child):
        if child != "N1_normal_v3_14d_final_ng_nightch":
            raise ValueError("Unexpected original baseline path component")
        return self.directory

def measure_pair(outage_directory, normal_directory):
    """Measure this D4/24h comparison only; no simulation or output writes."""
    global base
    outage_directory, normal_directory = Path(outage_directory), Path(normal_directory)
    cfg = json.loads((outage_directory / "config_snapshot.json").read_text())
    if cfg["outage"]["outage_districts"] != [4] or float(cfg["outage"]["outage_duration_h"]) != 24.0:
        raise ValueError("This exact retained measurement is scoped to D4, 24 hours")
    base = SimpleNamespace(ROOT=_NormalInputRoot(normal_directory), outage_timing=outage_timing)
    normal = baseline()
    c = curve({((4,), 24.0): outage_directory}, normal, (4,), 24.0)
    recovery = envelope_recovery([c], 24.0)
    return {"maximum_utilisation_increase_percent": c["peak_v"],
            "maximum_utilisation_increase_rounded_percent": round(c["peak_v"]),
            "recovery_hours_after_restoration": recovery,
            "peak_hours_after_outage_onset": c["peak_t"],
            "peak_receiving_district_from_original_helper": c["peak_recv"],
            "analysed_normal_groups": len(normal), "curve_intervals": len(c["t"]),
            "expected_printed_utilisation_percent": 1001, "expected_printed_recovery_hours": 42.5,
            "utilisation_printed_value_matches": round(c["peak_v"]) == 1001,
            "recovery_printed_value_matches": recovery == 42.5}

def measure(run_paths):
    """Convenience adapter: {'outage': result_directory, 'normal': result_directory}."""
    return measure_pair(run_paths["outage"], run_paths["normal"])

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--outage-directory", required=True)
    parser.add_argument("--normal-directory", required=True)
    args = parser.parse_args()
    print(json.dumps(measure_pair(args.outage_directory, args.normal_directory), indent=2))
