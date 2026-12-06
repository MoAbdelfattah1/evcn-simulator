"""Recalculate the full published Operational Response Table 3 / Figure 5 data.

Inputs are the original per-condition measurement stages. No fleet run or
raw-event remeasurement occurs here. Expected means are checked only afterwards.
"""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
from types import SimpleNamespace
from pathlib import Path
import argparse, csv, hashlib, json
import numpy as np
import pandas as pd
from scipy import stats as SST
SEEDS=[42,100042,200042,300042,400042]
LOC={"d3":"D3","d4":"D4","d5":"D5","d6":"D6","d4d6":"D4+D6","d3d4d5":"D3+D4+D5"}
ND={"ufi":0,"ufr":1,"rconn":2,"wt":0}
THR={"ufi":10.0,"ufr":2.0,"rconn":0.01,"wt":2.0}
MINUS_TEX="$-$"
DURATIONS=[12,24,48,120]
LEVELS=list(range(10,100,10))
ES={}
BS={}
def half_up(v: float, nd: int) -> float:
    q = Decimal(1).scaleb(-nd)
    r = float(Decimal(repr(float(v))).quantize(q, rounding=ROUND_HALF_UP))
    return 0.0 if r == 0 else r

def r05(v: float) -> float:
    return float((Decimal(repr(float(v))) * 2).quantize(Decimal(1), rounding=ROUND_HALF_UP)) / 2

def fmt_tex(mk: str, v: float, plus=True) -> str:
    """'+613', '$-$45', '0.00' (the T1 format)."""
    nd = ND[mk]
    v = round(v, nd)
    if v == 0:
        return f"{0:.{nd}f}"
    return ("+" if v > 0 else MINUS_TEX) + f"{abs(v):,.{nd}f}"

def worse(mk, e):
    return e < -THR[mk] - 1e-9 if mk == "rconn" else e > THR[mk] + 1e-9

def better(mk, e):
    return e > THR[mk] + 1e-9 if mk == "rconn" else e < -THR[mk] - 1e-9

def pcell(s, mk, st, du, lv):
    """Table 2 cell of seed s (pc_options_all + threshold dash), 'NR' when not run."""
    e = ES[s].get((mk, st, du, lv))
    if e is None:
        return "NR"
    old = dict(A_PC.THR); A_PC.THR["ufr"] = 2.0
    try:
        ch = A_PC.worse(mk, e) | A_PC.better(mk, e)
    finally:
        A_PC.THR.update(old)
    if not ch.any():
        return None
    raw = float(e[ch].mean())
    v = A_PC.p.half_up(raw, ND[mk])
    return None if v == 0 or abs(v) <= THR[mk] + 1e-12 else raw

def tfac(n):
    return float(SST.t.ppf(0.975, n - 1) / np.sqrt(n)) if n > 1 else np.nan

def t2_seed(est, s, mk, st, du, lv):
    if est == "b2h":
        x = S.pcell(s, mk, st, du, lv)
        return None if x == "NR" else (0.0 if x is None else float(x))
    e = S.ES[s].get((mk, st, du, lv))
    return None if e is None else float(np.mean(e))

def summ(vals, spread):
    """mean, half length of the bar (one SD or the half width of the 95% CI), n"""
    x = np.array([v for v in vals if v is not None], float)
    n = len(x)
    m = float(x.mean())
    sd = float(x.std(ddof=1)) if n > 1 else np.nan
    return m, (sd if spread == "sd" else sd * tfac(n)), n

def is_dash(mk, v):
    return v is None or (isinstance(v, float) and not np.isfinite(v)) or abs(B.half_up(v, ND[mk])) <= THR[mk] + 1e-12

def pfmt(mk, v):
    return A_PC.p.fmt_tex(mk, A_PC.p.half_up(v, ND[mk]))

def base_str(mk, b):
    if mk == "ufr":                                     # printed as TT6 / Table 3 print it (Python format rounding)
        v = float(f"{np.mean([p.r05(x) for x in b]):.1f}")
        return f"{v:.1f}", v
    if mk == "rconn":
        v = p.half_up(float(-np.mean(b) / 100.0), 2)
    else:
        v = p.half_up(float(np.mean(b)), ND[mk])
    return p.fmt_tex(mk, v), v

def pbase(s, mk, st, du):
    b = BS[s].get((mk, st, du))
    return None if b is None else A_PC.base_str(mk, b)[1]

# Shared numerical namespaces preserve the original function bodies above.
p=SimpleNamespace(half_up=half_up,r05=r05,fmt_tex=fmt_tex)
A_PC=SimpleNamespace(THR=THR,worse=worse,better=better,p=p,base_str=base_str)
B=SimpleNamespace(half_up=half_up)
S=SimpleNamespace(pcell=pcell,ES=ES)

def load_measurements(inputs):
    own=pd.read_csv(inputs/"seed_runs_measures_own_normal.csv")
    first=pd.read_csv(inputs/"partial_charging_effects_sustained_with_36_60.csv")
    if len(own)!=3936 or len(first)!=3456:
        raise ValueError("Expected the complete original 3,936 and 3,456 row measurement stages.")
    if not own.gate_ok.all() or not own.error.fillna("").eq("").all():
        raise ValueError("Original measurement gates/errors do not pass.")
    own=own[own.outage_enabled.astype(bool)].copy()
    own["ufr_v"]=[float(r.ufr) if r.ufr==r.ufr else float(r.sim_days)*24.0-60.0-float(r.duration_h) for r in own.itertuples()]
    ES.clear();BS.clear()
    provenance=[]
    for seed in SEEDS[1:]:
        q=own[own.seed==seed];ES[seed]={};BS[seed]={}
        for mode,setting in [("both","on"),("none","off")]:
            for duration in DURATIONS:
                full=q[(q.control_mode==mode)&(q.cap==100)&(q.duration_h==duration)].set_index("location").reindex(list(LOC))
                if full.case_id.isna().any():raise ValueError("Missing complete six-location reference.")
                BS[seed][("ufi",setting,duration)]=full.ufi.to_numpy(float)
                BS[seed][("ufr",setting,duration)]=full.ufr_v.to_numpy(float)
                BS[seed][("rconn",setting,duration)]=(-100.0*full.rconn).to_numpy(float)
                BS[seed][("wt",setting,duration)]=full.wt.to_numpy(float)
                for limit in LEVELS:
                    part=q[(q.control_mode==mode)&(q.cap==limit)&(q.duration_h==duration)].set_index("location").reindex(list(LOC))
                    if part.case_id.isna().any():raise ValueError("Missing complete six-location comparison.")
                    for metric in ["ufi","rconn","wt"]:
                        ES[seed][(metric,setting,duration,limit)]=(part[metric]-full[metric]).to_numpy(float)
                    ES[seed][("ufr",setting,duration,limit)]=np.array([r05(x)-r05(y) for x,y in zip(part.ufr_v,full.ufr_v)])
                    for location,a,b in zip(LOC,part.itertuples(),full.itertuples()):
                        provenance.append({"seed":seed,"controls":setting,"duration_h":duration,"limit_pct":limit,"location":location,"partial_case_id":a.case_id,"reference_case_id":b.case_id,"partial_ce_file":str(a.ce_file),"reference_ce_file":str(b.ce_file)})
    ES[42]={};BS[42]={}
    for metric,stored in [("ufi","utilisation"),("rconn","reliability"),("wt","waiting"),("ufr","recovery")]:
        for setting,stored_setting in [("on","both"),("off","neither")]:
            for duration in DURATIONS:
                q=first[(first.metric==stored)&(first.control_setting==stored_setting)&(first.duration_h==duration)]
                baseline=q[q.partial_charging_percent==10].set_index("location").reindex(list(LOC))
                if baseline.same_setting_100_percent_outcome.isna().any():raise ValueError("Missing seed-42 reference measurements.")
                BS[42][(metric,setting,duration)]=baseline.same_setting_100_percent_outcome.values.astype(float)
                for limit in LEVELS:
                    g=q[q.partial_charging_percent==limit].set_index("location").reindex(list(LOC))
                    if g.partial_outcome.isna().any():raise ValueError("Missing seed-42 partial measurements.")
                    if metric=="ufr":values=np.array([r05(x)-r05(y) for x,y in zip(g.partial_outcome,g.same_setting_100_percent_outcome)])
                    elif metric=="rconn":values=-(g.partial_outcome-g.same_setting_100_percent_outcome).values/100.0
                    else:values=(g.partial_outcome-g.same_setting_100_percent_outcome).values.astype(float)
                    ES[42][(metric,setting,duration,limit)]=values
    if any(not np.isfinite(v).all() for d in [ES,BS] for seed in d for v in d[seed].values()):raise ValueError("Non-finite original measurement vector.")
    return provenance

def calculate(inputs):
    provenance=load_measurements(inputs)
    cells=[];location_changes=[]
    for metric in ["ufi","ufr","rconn","wt"]:
        for setting in ["on","off"]:
            for duration in DURATIONS:
                vals=[pbase(seed,metric,setting,duration) for seed in SEEDS]
                if any(v is None for v in vals):raise ValueError("A printed baseline needs all five seeds.")
                mean,sd,n=summ(vals,"sd")
                cells.append({"metric":metric,"grid_controls":setting,"duration_h":duration,"limit_pct":100,"seed_values":vals,"mean":mean,"sample_standard_deviation":sd,"n_seeds":n,"plotted_value":0.0,"table_cell_tex":pfmt(metric,mean),"table_cell":pfmt(metric,mean),"bold":False})
                partial=[]
                for limit in LEVELS[::-1]:
                    vals=[t2_seed("b2h",seed,metric,setting,duration,limit) for seed in SEEDS]
                    if any(v is None for v in vals):raise ValueError("A printed comparison needs all five seeds.")
                    counts=[]
                    for seed in SEEDS:
                        e=ES[seed][(metric,setting,duration,limit)];chosen=worse(metric,e)|better(metric,e);counts.append(int(chosen.sum()))
                        for location,delta,picked in zip(LOC,e,chosen):location_changes.append({"metric":metric,"grid_controls":setting,"duration_h":duration,"limit_pct":limit,"seed":seed,"location":location,"paired_change":float(delta),"selected":bool(picked)})
                    mean,sd,n=summ(vals,"sd");dash=is_dash(metric,mean);display="--" if dash else pfmt(metric,mean)
                    item={"metric":metric,"grid_controls":setting,"duration_h":duration,"limit_pct":limit,"seed_values":vals,"selected_location_counts":counts,"seed_dash_counted_as_zero":[pcell(seed,metric,setting,duration,limit) is None for seed in SEEDS],"mean":mean,"sample_standard_deviation":sd,"n_seeds":n,"plotted_value":0.0 if dash else (-mean if metric=="rconn" else mean),"table_cell_tex":display,"table_cell":display.replace("$-$","−"),"bold":False}
                    partial.append(item)
                candidates=[(c["mean"],c["limit_pct"]) for c in partial if not is_dash(metric,c["mean"])]
                if candidates:
                    best,limit=(max if metric=="rconn" else min)(candidates)
                    if (metric=="rconn" and best>0) or (metric!="rconn" and best<0):
                        next(c for c in partial if c["limit_pct"]==limit)["bold"]=True
                for item in partial:
                    item["table_cell"]=(r"\textbf{"+item["table_cell_tex"]+"}") if item["bold"] else item["table_cell_tex"]
                cells.extend(partial)
    return {"stage":"complete original per-condition measurements to Table 3 / Figure 5; no simulation or raw-event remeasurement","seeds":SEEDS,"durations_h":DURATIONS,"limits_pct":[100]+LEVELS[::-1],"locations":list(LOC),"cells":cells,"location_changes":location_changes,"later_seed_source_pairings":provenance}

def check_references(result,assertions):
    # Expected values never enter calculate() or the original numerical helpers.
    ref=list(csv.DictReader((assertions/"all_partial_means.csv").open()))
    old=json.loads((assertions/"verification92.json").read_text())
    actual={(c["metric"],c["grid_controls"],c["duration_h"],c["limit_pct"]):c for c in result["cells"]}
    checks=[]
    for r in ref:
        key=(r["metric"],r["grid_controls"],int(r["duration_h"]),int(r["limit_pct"]));a=actual[key]
        checks.append({"key":list(key),"mean_exact":a["mean"]==float(r["mean"]),"absolute_mean_difference":abs(a["mean"]-float(r["mean"])),"display_exact":a["table_cell"]==str(r["table_cell"])})
    old_checks=[]
    for r in old["values"]:
        key=(r["metric"],r["grid_controls"],int(r["duration_h"]),int(r["limit_pct"]));a=actual[key]
        old_checks.append({"key":list(key),"mean_exact":a["mean"]==r["mean"],"seed_vector_exact":a["seed_values"]==r["seed_values"],"plotted_value_exact":a["plotted_value"]==r["plotted_value"],"display_exact":a["table_cell"]==str(r["table_cell"])})
    return {"target98_count":len(checks),"verification92_count":len(old_checks),"all98_exact":all(c["mean_exact"] and c["display_exact"] for c in checks),"all92_exact":all(all(v for k,v in c.items() if k!="key") for c in old_checks),"98_checks":checks,"92_checks":old_checks}

def main(args, example):
    """Calculate the complete reported observation means, then check targets."""
    from ..reproduction import _resource
    resource = _resource(example["input_manifest"]).parent
    inputs = resource / "inputs"
    if getattr(args, "write_results_map_template", None):
        raise ValueError("This observation calculation uses two measurement CSVs, not a raw-results map.")
    if args.results_map:
        mapping = json.loads(Path(args.results_map).expanduser().read_text())
        if not isinstance(mapping, dict) or set(mapping) != {"observation_stage"}:
            raise ValueError("The observation-stage map must contain only observation_stage, naming a directory with both CSVs.")
        inputs = Path(mapping["observation_stage"]).expanduser().resolve()
    if not args.output:
        raise ValueError("Supply a new --output directory.")
    output = Path(args.output).expanduser().resolve()
    software = Path(__file__).resolve().parents[2]
    if output == software or output.is_relative_to(software) or software.is_relative_to(output):
        raise ValueError("Keep calculation outputs outside the software directory.")
    if output == inputs or output.is_relative_to(inputs) or inputs.is_relative_to(output):
        raise ValueError("Keep calculation outputs separate from the input observations.")
    if output.exists():
        raise ValueError("Refusing to overwrite an existing output directory.")
    identities = {name: hashlib.sha256((inputs / name).read_bytes()).hexdigest()
                  for name in ["seed_runs_measures_own_normal.csv", "partial_charging_effects_sustained_with_36_60.csv"]}
    if args.prepare_only:
        output.mkdir(parents=True)
        (output / "calculation_plan.json").write_text(json.dumps({"stage": "original per-condition observations", "input_sha256": identities,
            "fleet_runs": 0, "calculation_performed": False}, indent=2) + "\n")
        print(f"Prepared the complete observation-analysis input plan; no simulation or calculation: {output}")
        return 0
    result = calculate(inputs)
    output.mkdir(parents=True)
    (output / "complete_results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    with (output / "all_recalculated_means.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["metric", "grid_controls", "duration_h", "limit_pct", "mean", "plotted_value", "table_cell", "bold"])
        writer.writeheader(); writer.writerows({key: cell[key] for key in writer.fieldnames} for cell in result["cells"])
    # Targets are opened only after all means, seed vectors and display cells exist.
    checks = check_references(result, resource / "assertions")
    (output / "REFERENCE_VERIFICATION.json").write_text(json.dumps(checks, indent=2) + "\n")
    passed = checks["all98_exact"] and checks["all92_exact"]
    (output / "comparison_report.json").write_text(json.dumps({"all_exact": passed, "reported_means": len(result["cells"]),
        "seed_values": sum(len(cell["seed_values"]) for cell in result["cells"]), "input_rows": [3936, 3456],
        "input_sha256": identities, "stage": result["stage"], "fresh_fleet_runs": 0,
        "scope": "complete Operational Response Table 3 / Figure 5 observation analysis; not fresh execution of every condition"}, indent=2) + "\n")
    print(f"Calculated {len(result['cells'])} original reported means; exact reference checks: {passed}: {output}")
    return 0 if passed else 1
