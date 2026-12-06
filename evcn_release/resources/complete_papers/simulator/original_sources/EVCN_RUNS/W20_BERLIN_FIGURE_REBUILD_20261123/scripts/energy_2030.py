"""energy_2030.py (23 Nov 2026): daily charged energy by location of the 10 W20 Berlin-2030 normal runs, analysed week
(days 3-9), same location groups as the paper (normal_common.berlin_energy): home = L1_home + L1_home_overnight,
work = L2_work, public = L0_safety + L3_public, from charging_events energy_kwh (the rule the paper's 2030 bar used:
OFFICIAL_DAILY_ENERGY home + work + public). Also the battery-side total from agent_day_traces (present-day rule) as a check.
Output: CSV (horizon, seed, simulation_day, home_mwh, work_mwh, public_mwh, total_mwh, trace_total_mwh)."""
import sys, json
import pandas as pd
V, out = sys.argv[1:3]
rows = []
for k in range(10):
    s = 42 + 100000 * k
    for hz, run in (("2030", f"BE2030__normal__s{s}"), ("present", f"BE__normal__s{s}")):
        d = f"{V}/{run}"
        ev = pd.read_csv(f"{d}/charging_events.csv.gz", usecols=["day", "layer", "energy_kwh"])
        e = ev.groupby(["day", "layer"]).energy_kwh.sum().unstack(fill_value=0) / 1000.0
        tr = pd.read_csv(f"{d}/agent_day_traces.csv.gz", usecols=["day", "charged_energy_kwh"]).groupby("day").charged_energy_kwh.sum() / 1000.0
        n = json.load(open(f"{d}/causal_execution_manifest.json")).get("agents")
        for day in range(3, 10):
            g = lambda c: float(e.loc[day, c]) if c in e.columns else 0.0
            h, w, p = g("L1_home") + g("L1_home_overnight"), g("L2_work"), g("L0_safety") + g("L3_public")
            rows.append(dict(horizon=hz, seed=s, simulation_day=day, home_mwh=h, work_mwh=w, public_mwh=p, total_mwh=h + w + p,
                             trace_total_mwh=float(tr.loc[day]), agents=n, layers=";".join(map(str, e.columns))))
        print(run, n, flush=True)
pd.DataFrame(rows).to_csv(out, index=False)
