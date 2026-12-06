import sys, subprocess, pickle, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_table_options_duration_columns as base
import numpy as np, pandas as pd
ROOT=base.ROOT; BASE="N1_normal_v3_14d_final_ng_nightch"
SUP = Path(os.environ["TIPPING_CALCULATION_OUTPUT"])/"key_results/revision"
R2=SUP/"r2_v1"; MAIN=SUP/"main_v8"; MAIN.mkdir(parents=True,exist_ok=True)
reg=base.build_registry()
STAGE = Path(os.environ["TIPPING_CALCULATION_OUTPUT"])/"unused_stage"
if STAGE.exists():
    for agg in STAGE.rglob("seed42/*/aggregated_metrics.csv"):
        leaf=agg.parent; dd=base.districts_from_name(leaf.name)
        if dd:
            dur=float(pd.read_csv(agg,usecols=["outage_duration_h"]).outage_duration_h.iloc[0]); reg[(dd,dur)]=leaf
SCEN=base.SINGLE_LOCATIONS+base.COMPOUND_LOCATIONS
FULL=[3.0,6.0,7.5,9.0,12.0,15.0,18.0,21.0,24.0,36.0,48.0,60.0,72.0,96.0,120.0]
DURS=[d for d in FULL if all((s,d) in reg for s in SCEN)]

def read_agg(path):
    a=pd.read_csv(path/"aggregated_metrics.csv",usecols=["day","district_id","r_conn_erlang_b","nvd_delta","tlr"])
    return a[(a.day>=3)&(a.district_id!=1)]
def read_ce(path):
    p=path/"charging_events.csv"
    if not p.exists() or p.stat().st_size==0: return None
    ce=pd.read_csv(p,usecols=["day","district_id","start_time_h","queue_wait_h","reroute_travel_time_h"])
    for c in ["queue_wait_h","reroute_travel_time_h","start_time_h"]: ce[c]=pd.to_numeric(ce[c],errors="coerce").fillna(0)
    ce=ce[(ce.day>=3)&(ce.district_id!=1)].copy()
    ce["h"]=((ce.day-3)*24+ce.start_time_h).astype(int)                       # hourly bin
    ce["t30"]=((ce.day-3)*48+np.floor(ce.start_time_h*2)).astype(int)         # 30-min bin
    ce["wq"]=ce.queue_wait_h*60; ce["wt"]=(ce.queue_wait_h+ce.reroute_travel_time_h)*60
    return ce
def wmax(ce,dd,col,binc):
    c=ce[~ce.district_id.isin(dd)]
    return float(c.groupby(["district_id",binc])[col].mean().max()) if len(c) else 0.0
def wmed(ce,col,binc):
    return float(ce.groupby(["district_id",binc])[col].mean().median())

# normals (single pass)
nb=read_agg(ROOT/BASE); nvc=nb.nvd_delta.where(nb.nvd_delta<0.99)
NORM={"rconn":float(nb.r_conn_erlang_b.median()),"nvd":float(nvc.median()),"tlr":float(nb.tlr.median())}
nce=read_ce(ROOT/BASE)
NW={"wq_h":wmed(nce,"wq","h"),"wq_30":wmed(nce,"wq","t30"),"wt_h":wmed(nce,"wt","h"),"wt_30":wmed(nce,"wt","t30")}

CACHE=R2/"tables_v9_cache.pkl"
if CACHE.exists() and os.environ.get("FRESH")!="1":
    DATA,NORM,NW,DURS=pickle.load(open(CACHE,"rb"))
else:
    DATA={}
    for s in SCEN:
        for d in DURS:
            path=reg[(s,d)]; a=read_agg(path); a=a[~a.district_id.isin(s)]; nv=a.nvd_delta.where(a.nvd_delta<0.99)
            rc=float(a.r_conn_erlang_b.min()); vv=float(nv.max()); tl=float(a.tlr.max())
            ce=read_ce(path)
            w={k:0.0 for k in ("wq_h","wq_30","wt_h","wt_30")}
            if ce is not None:
                w["wq_h"]=wmax(ce,s,"wq","h"); w["wq_30"]=wmax(ce,s,"wq","t30")
                w["wt_h"]=wmax(ce,s,"wt","h"); w["wt_30"]=wmax(ce,s,"wt","t30")
            cell={"rconn":(rc-NORM["rconn"],NORM["rconn"],rc),"nvd":(vv-NORM["nvd"],NORM["nvd"],vv),"tlr":(tl-NORM["tlr"],NORM["tlr"],tl)}
            for k in w: cell[k]=(w[k]-NW[k],NW[k],w[k])
            DATA[(s,d)]=cell
        print("done",base.loc_label(s))
    pickle.dump((DATA,NORM,NW,DURS),open(CACHE,"wb"))
print("durations:",DURS)


