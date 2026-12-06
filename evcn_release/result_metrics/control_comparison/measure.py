"""Read-only measurements for grid controls and partial charging."""
from __future__ import annotations
import argparse
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
import numpy as np
import pandas as pd
from . import aggregate_contract as A
from . import waiting_contract as W
from . import recovery_contract as R
from .normal_waiting_contract import normal_waiting_reference

METRICS=('ufi','rconn','wt','ufr')

def checked_path(value):
    """Resolve an explicitly supplied result path without modifying its files."""
    return Path(value).expanduser()

def json_file(path):
    return json.loads(checked_path(path).read_text())

def charging_bytes(leaf):
    leaf=checked_path(leaf)
    for name in ('charging_events.csv','charging_events.csv.gz','charging_events_slim.csv.gz'):
        p=leaf/name
        if p.is_file():
            raw=checked_path(p).read_bytes()
            return (gzip.decompress(raw) if name.endswith('.gz') else raw),name
    raise FileNotFoundError('No supported charging-events file in '+str(leaf))

def hash_match(raw,meta,key):
    expected=(meta.get('output_sha256') or {}).get(key)
    if expected is None:return None
    match=hashlib.sha256(raw).hexdigest()==expected
    if not match:raise ValueError('Retained output hash differs for '+key)
    return True

def normal_reference(leaf):
    leaf=checked_path(leaf);cfg=json_file(leaf/'config_snapshot.json')
    if bool((cfg.get('outage') or {}).get('enabled',False)):
        raise ValueError('The matched normal configuration has an enabled outage.')
    meta=json_file(leaf/'run_metadata.json') if (leaf/'run_metadata.json').exists() else {}
    raw=checked_path(leaf/'aggregated_metrics.csv').read_bytes()
    profile,fixed=A.fixed_and_profile_from_aggregate(raw)
    # Exact original median-of-bin-means statements, not the outage maximum statistic.
    ce,name=charging_bytes(leaf)  # validates the selected file path before the original pandas reader
    fixed['wt'],wt_file=normal_waiting_reference(leaf)
    integrity={'aggregated_metrics':hash_match(raw,meta,'aggregated_metrics.csv'),
               'charging_events':None if name.endswith('_slim.csv.gz') else hash_match(ce,meta,'charging_events.csv')}
    return {'profile':profile,'fixed':fixed,'case_id':cfg.get('scenario_id',leaf.name),
            'seed':cfg.get('seed',(cfg.get('metadata') or {}).get('seed')),
            'normal_leaf':str(leaf),'integrity':integrity,'wt_file':wt_file}

def measure_one(run_leaf,normal_leaf=None,*,reference=None):
    leaf=checked_path(run_leaf)
    ref=reference if reference is not None else normal_reference(normal_leaf)
    cfg_bytes=checked_path(leaf/'config_snapshot.json').read_bytes();cfg=json.loads(cfg_bytes)
    meta=json_file(leaf/'run_metadata.json') if (leaf/'run_metadata.json').exists() else {}
    agg_bytes=checked_path(leaf/'aggregated_metrics.csv').read_bytes()
    integrity={'config_snapshot':hash_match(cfg_bytes,meta,'config_snapshot.json'),
               'aggregated_metrics':hash_match(agg_bytes,meta,'aggregated_metrics.csv')}
    # Select the reference-based metric definitions used by this comparison.
    values=A.compute_one_aggregate(agg_bytes,cfg,ref['profile'],ref['fixed'],ref['profile'],ref['fixed'])
    outaged={int(x) for x in (cfg.get('outage') or {}).get('outage_districts',[])}
    ce,name=charging_bytes(leaf)
    reached,_=W.wt_reached_min(ce,outaged)
    if name.endswith('_slim.csv.gz'):
        integrity['charging_events']=None
        transfer=leaf/'TRANSFER_MANIFEST.txt'
        if transfer.is_file():
            kv=dict(line.strip().split('=',1) for line in checked_path(transfer).read_text().splitlines() if '=' in line)
            rows=ce.count(b'\n')-1+(0 if ce.endswith(b'\n') else 1)
            integrity['slim_rows']=None if 'rows' not in kv else rows==int(kv['rows'])
            if integrity['slim_rows'] is False:raise ValueError('Slim charging-events row count differs from transfer record.')
    else:integrity['charging_events']=hash_match(ce,meta,'charging_events.csv')
    agg=pd.read_csv(__import__('io').BytesIO(agg_bytes),usecols=A.AGG_COLS)
    receiving=A.receiving_scope(agg,outaged)
    t,twice,duration=R.curve(receiving,cfg,ref['profile'])
    recovery=R.rules(t,twice,duration)
    p1=float(values['tipping_ref_uf_recovery_h']);check=float(recovery['rec_p1'])
    if not ((math.isnan(p1) and math.isnan(check)) or abs(p1-check)<1e-9):
        raise AssertionError('The sustained rule changed the original first recovery calculation.')
    raw_recovery=float(recovery['rec_sus']);rounded=R.r05(raw_recovery) if math.isfinite(raw_recovery) else math.nan
    days=int((cfg.get('audit') or {}).get('simulation_num_days_override',(cfg.get('simulation') or {}).get('num_days')))
    pc=cfg.get('partial_charging') or {};grid=cfg.get('grid_reactive') or {}
    out={'case_id':cfg.get('scenario_id',leaf.name),'seed':cfg.get('seed',(cfg.get('metadata') or {}).get('seed')),
         'layout_seed':cfg.get('layout_seed'),'simulation_days':days,
         'outage_districts':sorted(outaged),'duration_h':duration,
         'relay_enabled':bool(grid.get('relay_trip_enabled')),'load_shedding_enabled':bool(grid.get('load_shedding_enabled')),
         'requested_energy_percent':float(pc.get('cap_percent',100)) if pc.get('enabled') else 100,
         'ufi':float(values['tipping_ref_uf_peak_pct']),'rconn':-float(values['tipping_ref_rconn_drop_positive']),
         'wt':float(reached)-float(ref['fixed']['wt']),'ufr':rounded,'rec_sus':raw_recovery,
         'sus_status':recovery['sus_status'],'matched_normal_case_id':ref['case_id'],
         'matched_normal_seed':ref['seed'],'normal_constants':ref['fixed'],'integrity':integrity}
    # The historical table/plot treatment for censoring is reported separately from the raw value.
    out['ufr_table_value']=rounded if math.isfinite(rounded) else days*24.0-60.0-duration
    return out

def measure_comparison(run_leaves,normal_leaf):
    ref=normal_reference(normal_leaf)
    return [measure_one(leaf,reference=ref) for leaf in run_leaves]

def expected_differences(observed,expected_csv,atol=1e-8):
    by={r['case_id']:r for r in observed};differences=[];checked=0
    with checked_path(expected_csv).open() as f:
        for row in csv.DictReader(f):
            if row['case_id'] not in by:continue
            value=float(by[row['case_id']][row['metric']]);expected=float(row['value']);checked+=1
            if not math.isfinite(value) or abs(value-expected)>atol:
                differences.append({'case_id':row['case_id'],'metric':row['metric'],'expected':expected,'observed':value})
    return {'checked_metric_rows':checked,'atol':atol,'differences':differences,'pass':checked>0 and not differences}

def strict_json(value):
    if isinstance(value,dict):return {k:strict_json(v) for k,v in value.items()}
    if isinstance(value,list):return [strict_json(x) for x in value]
    if isinstance(value,(float,np.floating)) and not math.isfinite(value):return None
    if isinstance(value,np.generic):return value.item()
    return value

def main():
    p=argparse.ArgumentParser(description='Measure retained/generated the operational response study example outputs; no simulation.')
    p.add_argument('--normal',required=True);p.add_argument('--run',action='append',required=True)
    p.add_argument('--expected');p.add_argument('--output')
    a=p.parse_args();observed=measure_comparison(a.run,a.normal)
    report={'observed':observed,'new_simulations_started':0}
    if a.expected:report['expected_check']=expected_differences(observed,a.expected)
    text=json.dumps(strict_json(report),indent=2,allow_nan=False)+'\n'
    if a.output:checked_path(a.output).write_text(text)
    else:print(text,end='')
    return 1 if a.expected and not report['expected_check']['pass'] else 0

if __name__=='__main__':raise SystemExit(main())
