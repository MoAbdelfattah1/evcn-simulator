"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
import os, sys, pickle
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_table_options_duration_columns as base
import build_figure_v6 as bf
import numpy as np
OUT=Path(os.environ["TIPPING_CALCULATION_OUTPUT"])/"key_results/revision/recovery_v1"; OUT.mkdir(parents=True,exist_ok=True)
reg=base.build_registry(); normal=bf.baseline()
FULL=[3.0,6.0,7.5,9.0,12.0,15.0,18.0,21.0,24.0,36.0,48.0,60.0,72.0,96.0,120.0]
ALL=base.SINGLE_LOCATIONS+base.COMPOUND_LOCATIONS
DURS=[d for d in FULL if all((s,d) in reg for s in ALL)]
CACHE=OUT/"recovery_cache.pkl"
if CACHE.exists() and os.environ.get("FRESH")!="1":
    RH=pickle.load(open(CACHE,"rb"))
else:
    RH={}
    for s in ALL:
        for d in DURS:
            try:
                c=bf.curve(reg,normal,s,d); rh=bf.envelope_recovery([c],d)
            except Exception: rh=None
            RH[(s,d)]=(None if rh is None else max(0.0,rh)/24.0)   # days after outage end (None=not within horizon)
        print("done",base.loc_label(s))
    pickle.dump(RH,open(CACHE,"wb"))
finite=[v for v in RH.values() if v is not None]
CEIL=float(np.ceil(max(finite)+1.0)); NR=CEIL+0.6   # plot value for "did not recover within horizon"
