"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

# ---------------------------------------------------------------- paths
ROOT = Path(__file__).resolve().parents[1]
MAC = Path("<original_home>/EVCN_RUNS/EVCN_RUNPACK_20261003")
BER = ROOT / "data/berlin/EVCN_RUNPACK_20261003_P620_BERLIN"
CACHE = ROOT / "data/cache"
CACHE.mkdir(parents=True, exist_ok=True)

RESP = ["none", "het", "uniform"]  # order: lower bracket, middle, upper bracket
M = {"rconn": r"Connection reliability change $\Delta R_\mathrm{conn}$", "wait": "Waiting time [min]",
     "uf": "Utilisation factor increase [%]", "tlr": "Thermal loading ratio", "nvd": r"Voltage deviation $\Delta$NVD [p.u.]"}


# ---------------------------------------------------------------- benchmark runs
SEEDS10 = [42 + 100_000 * k for k in range(10)]
DUR = {"D3": 7.5, "D4": 31.0}


@lru_cache(maxsize=1024)
def series(run: str) -> pd.DataFrame:
    """Per district and half-hour, outage run against its matched normal run (results/series): t [h since start],
    inc [utilisation factor increase %], tlr_o, nvd_delta_o, ev_load_mw_o/_n, band [normal band %], delta_r_conn,
    waiting_time_min_o/_n, episodes_o/_n."""
    return pd.read_csv(MAC / f"results/series/{run}.csv.gz")


@lru_cache(maxsize=1024)
def episodes(run: str) -> pd.DataFrame:
    """Charging episodes (strict first-attempt rule): agent_id, day, start_h [h since start], district_id (where the
    attempt happens), first_attempt_success, connected, waiting_time_min, unserved."""
    e = pd.read_csv(MAC / f"results/episodes/{run}.v2.csv.gz")
    return e


@lru_cache(maxsize=256)
def charging(run: str, cols=("agent_id", "day", "district_id", "location_kind", "layer", "start_time_h", "energy_kwh",
                             "queue_wait_h", "power_kw")) -> pd.DataFrame:
    """Charging sessions of one run (cached as parquet): t [h since start], layer (L0 safety ... L3 public)."""
    f = CACHE / f"ev_{run}.pkl"  # pickle: pyarrow is not installed in the campaign environment
    if f.exists():
        return pd.read_pickle(f)
    p = MAC / f"runs/{run}/charging_events.csv.gz"
    if not p.exists():
        p = MAC / f"runs/{run}/charging_events.csv"
    e = pd.read_csv(p, usecols=list(cols), low_memory=False)
    e["t"] = (e.day - 1) * 24 + e.start_time_h
    e.to_pickle(f)
    return e


@lru_cache(maxsize=64)
def aggregated(run: str, cols=("day", "district_id", "time_bin", "uf", "ev_load_mw", "base_load_mw", "tlr", "nvd_delta",
                               "r_conn_evt", "wt_h", "outage_active")) -> pd.DataFrame:
    root = BER / "runs" if run.startswith("BE__") else MAC / "runs"
    p = root / run / "aggregated_metrics.csv.gz"
    if not p.exists():
        p = root / run / "aggregated_metrics.csv"
    a = pd.read_csv(p, usecols=lambda c: c in cols)
    a["t"] = (a.day - 1) * 24 + a.time_bin * 0.5
    return a


def run_name(block, tag, seed):
    return f"{block}__{tag}__s{seed}"


LABELS = {
    "passive040": "Passive share 0.40", "passive050": "Passive share 0.50", "passive061": "Passive share 0.61",
    "passive074": "Passive share 0.74", "competitive000": "Charge to full 0", "competitive015": "Charge to full 0.15",
    "competitive030": "Charge to full 0.30", "competitive050": "Charge to full 0.50", "media000": "Awareness of others 0",
    "media020": "Awareness of others 0.2", "media090": "Awareness of others 0.9", "media100": "Awareness of others 1.0",
    "delay05": "Awareness delay 0.5 h", "delay25": "Awareness delay 2.5 h", "delay70": "Awareness delay 7 h",
    "announced_precaution": "Announced 12 h ahead, more precaution", "announced": "Announced 12 h ahead",
    "hometrigger_both0": "No home trigger shift", "hometrigger_panic0": "No panic shift", "hometrigger_rebound0": "No rebound shift",
    "nightcharge_off": "No night charging", "patience050": "Outage patience x0.5", "patience150": "Outage patience x1.5",
    "trigger060": "Outage trigger 60 %", "trigger080eff": "Outage trigger 80 %", "patience_reset": "Patience resets after outage",
    "window10": "Behaviour window x1.0", "window20": "Behaviour window x2.0", "window25": "Behaviour window x2.5",
    "workcancel00": "Work cancellation 0", "workcancel02": "Work cancellation 0.2", "workcancel08": "Work cancellation 0.8",
    "onset000": "Start 00:00", "onset060": "Start 06:00", "onset165": "Start 16:30", "onset180": "Start 18:00",
    "safety_margin005": "Safety margin 5 %", "safety_margin015": "Safety margin 15 %", "safety_alpha085": "Safety floor 15 %",
    "safety_alpha095": "Safety floor 5 %", "hometrigger_mean40": "Home trigger 40 %", "hometrigger_mean60": "Home trigger 60 %",
    "homeaccess030": "Home access 30 %", "homeaccess060": "Home access 60 %", "workaccess015": "Work access 15 %",
    "workaccess050": "Work access 50 %", "workstay8h": "Work stay 8 h", "workstay10h": "Work stay 10 h",
    "normalpatience10min": "Normal patience 10 min", "normalpatience30min": "Normal patience 30 min",
    "fis_soc_plus010": "Fuzzy SoC centres +0.10", "fis_soc_minus010": "Fuzzy SoC centres -0.10",
    "fis_width_x080": "Fuzzy widths x0.8", "fis_width_x120": "Fuzzy widths x1.2", "fis_outputs_up": "Fuzzy outputs up",
    "fis_outputs_down": "Fuzzy outputs down", "pricing_off": "Dynamic pricing off", "pricing_strong": "Stronger pricing",
    "homeaccess000": "Home access 0 %", "homeaccess100": "Home access 100 %", "workaccess000": "Work access 0 %",
    "workaccess100": "Work access 100 %", "homepower037": "Home charger 3.7 kW", "homepower074": "Home charger 7.4 kW",
    "dcmix_all50": "All public DC 50 kW", "dcmix_highpower": "More high-power DC", "ports075": "Public ports x0.75",
    "ports150": "Public ports x1.5", "worktrigger060": "Work trigger 60 %", "pubtrigger030": "Public trigger 30 %",
    "pubtrigger070": "Public trigger 70 %",
}


@lru_cache(maxsize=256)
def berlin_episodes(run: str) -> pd.DataFrame:
    return pd.read_csv(BER / f"results/episodes/{run}.v2.csv.gz")


