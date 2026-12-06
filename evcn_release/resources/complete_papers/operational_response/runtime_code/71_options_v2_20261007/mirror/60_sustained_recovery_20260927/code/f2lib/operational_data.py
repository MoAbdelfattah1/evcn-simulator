"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
import pandas as pd, numpy as np

P1F="<imported_original_home>/Downloads/Tipping/results_final_artifacts_v14/data/TABLE3_MAXIMUM_SELECTED84_v14.csv"
P2F="<original_project_folder>/LATEST_PAPERS_JUNE_JULY_2026/03_Operational_Response/17_v5_analysis_layer_20260904/results/v5_all_runs_p1method_canonical.csv"

CF=["D3","D4","D5","D6","D4+D6","D3+D4+D5"]
LU={"D3":"I","D4":"R","D5":"C","D6":"R","D4+D6":"R+R","D3+D4+D5":"I+R+C"}
DUR=[3,6,9,12,15,18,21,24,36,48,60,72,96,120]
MEAS=["ufi","ufr","rconn","wt","nvd","tlr"]

def load():
    p1=pd.read_csv(P1F).rename(columns={"connection_reliability_change":"rconn","waiting_time_change_min":"wt",
        "voltage_deviation_change_pu":"nvd","thermal_loading_change":"tlr",
        "uf_increase_pct":"ufi","uf_recovery_h":"ufr","configuration":"cfg","duration_h":"dur"})
    p1=p1[["cfg","dur"]+MEAS]
    d=pd.read_csv(P2F)
    d=d[(d.source!="tipping_reference")&(~d.flag_ablation_or_v5b_run)]
    d=d[~d.case_id.astype(str).str.contains("wele")]   # 2026-09-08: drop the elevated-window twins; every partial charging cell = outage-window run
    LOC={"d3":"D3","d4":"D4","d5":"D5","d6":"D6","d4d6":"D4+D6","d3d4d5":"D3+D4+D5"}
    d=d[d.location.isin(LOC)].copy()
    d["cfg"]=d.location.map(LOC); d["dur"]=d.duration_h
    d["ufi"]=d.tipping_ref_uf_peak_pct; d["ufr"]=d.tipping_ref_uf_recovery_h
    d["rconn"]=-d.tipping_ref_rconn_drop_positive
    d["wt"]=d.tipping_ref_wt_rise_positive_min
    d["nvd"]=d.tipping_ref_nvd_rise_positive; d["tlr"]=d.tipping_ref_tlr_rise_positive
    d["avail_h"]=d["tipping_ref_uf_available_post_restoration_h"].where(d["tipping_ref_uf_available_post_restoration_h"].notna(),d["uf_available_post_restoration_h"])
    runs=d[["cfg","dur","control_state","cap_label","seed"]+MEAS+["avail_h"]].copy()
    # nine (cfg,dur,state,cap,seed) cells carry the same scenario under two case names with identical values: keep one row per seed
    runs=runs.groupby(["cfg","dur","control_state","cap_label","seed"],as_index=False).mean(numeric_only=True)
    return p1,runs

P1,RUNS=load()

def p1cell(cfg,dur,mk):
    r=P1[(P1.cfg==cfg)&(P1.dur==dur)][mk]
    return r.iloc[0] if len(r) else np.nan


