"""Compile the official simulator-paper results (RBTS x3, Berlin present day pair, Berlin 2030 pair if present) into KPI tables, outage-window
impact tables and daily series. Usage: compile_official_results.py OUT_DIR TAG RBTS_ROOT BERLIN_ROOT   (runs: <RBTS_ROOT>/<tag>free_<S>, <BERLIN_ROOT>/<tag>_<Y>_<K>_full)
Read-only on runs. KPIs over the reported days 3..last (warm-up days 1-2 dropped). Existing indicator definitions are reported as produced; censored/extended
variants (dev33-G5, dev35-M1..M3) are reported alongside, never instead."""
import os, sys, json, zipfile, hashlib, pandas as pd, numpy as np
OUT,TAG,RB,BE=sys.argv[1],sys.argv[2],sys.argv[3],sys.argv[4]; os.makedirs(OUT,exist_ok=True)
FAIL=['queue_timeout','no_time_after_queue','missed_parking_window','reroute_drained_unreachable','no_station']
def rd(p,**k):
    try: return pd.read_csv(p,low_memory=False,**k)
    except (pd.errors.EmptyDataError,FileNotFoundError): return pd.DataFrame()
def mean(a,c): return float(a[c].mean()) if c in a and a[c].notna().any() else float('nan')
def kpis(R,first=3):
    if not os.path.exists(f'{R}/charging_events.csv'): return None
    c=rd(f'{R}/charging_events.csv'); d=rd(f'{R}/deferred_events.csv'); s=rd(f'{R}/stranded_events.csv'); m=rd(f'{R}/movement_events.csv',usecols=['day','reason','distance_km'])
    a=rd(f'{R}/aggregated_metrics.csv'); last=min(9,int(c.day.max()))  # chapter convention: reported days 3-9 (normal runs are longer; outage runs have a day-10 spin-down)
    w=lambda x: x[(x.day>=first)&(x.day<=last)] if 'day' in x else x; c,d,s,m,a=w(c),w(d),w(s),w(m),w(a)
    p=c[c.location_kind=='public']; f=d[d.reason.isin(FAIL)] if 'reason' in d else d; e=c.groupby('location_kind').energy_kwh.sum()/1000; nd=max(1,last-first+1)
    acc=m[m.reason=='public_station_access']
    return {'reported days':f'{first}-{last}','public sessions':len(p),'failed public attempts (published reasons)':len(f),'public success C29 %':round(100*len(p)/max(1,len(p)+len(f)),2),
        'pre-submit rejections (dev35-M3)':int((d.get('failure_stage',pd.Series(dtype=str))=='pre_submit').sum()) if 'failure_stage' in d else '',
        'r_conn mean (as published)':round(mean(a,'r_conn'),4),'r_conn censored mean (no-attempt bins excluded)':round(mean(a,'r_conn_censored'),4),
        'r_conn over all attempts, censored':round(mean(a,'r_conn_all_attempts_censored'),4),'zero-attempt district bins %':round(100*float((a.charging_attempts_evt.fillna(0)<=0).mean()),1) if 'charging_attempts_evt' in a else '',
        'mean queue wait, served public (min)':round(60*p.queue_wait_h.mean(),2),'p95 queue wait (min)':round(60*p.queue_wait_h.quantile(.95),2),
        'mean access time (min)':round(60*p['access_time_h'].mean(),2) if 'access_time_h' in p and p.access_time_h.notna().any() else '',
        'energy MWh/day (all)':round(c.energy_kwh.sum()/1000/nd,1),'home / public / work MWh/day':f"{e.get('home',0)/nd:.1f} / {e.get('public',0)/nd:.1f} / {e.get('work',0)/nd:.1f}",
        'battery strandings':int(s.reason.astype(str).str.contains('battery').sum()) if 'reason' in s else 0,'recovery tows':int((m.reason=='recovery_tow').sum()),
        'drives to a charger / km':f"{len(acc)} / {acc.distance_km.sum():,.0f}",'UF mean / p95':f"{mean(a,'uf'):.3f} / {a.uf.quantile(.95):.3f}" if 'uf' in a else '',
        'UF occupied mean':round(mean(a,'uf_occupied'),3),'TLR mean / max (lines)':f"{mean(a,'tlr'):.3f} / {a.tlr.max():.3f}" if 'tlr' in a else '',
        'TLR incl. transformers mean / max':f"{mean(a,'tlr_incl_transformers'):.3f} / {a.tlr_incl_transformers.max():.3f}" if 'tlr_incl_transformers' in a else '',
        'NVD delta mean / max (censored)':f"{mean(a,'nvd_delta_censored'):.4f} / {a.nvd_delta_censored.max():.4f}" if 'nvd_delta_censored' in a else '',
        'km driven (M)':round(m[m.reason!='recovery_tow'].distance_km.sum()/1e6,2)}
def md(df, index=True):
    """Markdown table without the optional 'tabulate' dependency (not installed in this venv)."""
    d=df.reset_index() if index else df
    cols=[' / '.join(map(str,c)) if isinstance(c,tuple) else str(c) for c in d.columns]
    out=['| '+' | '.join(cols)+' |','|'+'---|'*len(cols)]
    for _,r in d.iterrows(): out.append('| '+' | '.join('' if (isinstance(v,float) and np.isnan(v)) else str(v) for v in r.values)+' |')
    return '\n'.join(out)
def daily(R,label):
    c=rd(f'{R}/charging_events.csv'); d=rd(f'{R}/daily_metrics.csv')
    if c.empty: return pd.DataFrame()
    e=c.groupby(['day','location_kind']).energy_kwh.sum().unstack(fill_value=0)/1000; e.columns=[f'energy_{k}_MWh' for k in e.columns]; e=e.reset_index(); e['run']=label
    return e
tables=[]; series=[]
RS={'normal':'N1_normal_v3_14d_final_ng_nightch','D3 7.5 h':'A2_our_outage_d3_0075dh_9d_final_ng_nightch','D4 31 h':'E5_tip_d4_0310dh_9d_final_ng_nightch'}
for lab,S in RS.items():
    k=kpis(f'{RB}/{TAG}free_{S}')
    if k: tables.append(('RBTS',lab,k)); series.append(daily(f'{RB}/{TAG}free_{S}',f'RBTS {lab}'))
for Y in ['today','2030']:
    for K,lab in [('normal','normal'),('koepenick31h','Köpenick 31.2 h')]:
        R=f'{BE}/{TAG}_{Y}_{K}_full'; k=kpis(R)
        if k: tables.append((f'Berlin {Y}',lab,k)); series.append(daily(R,f'Berlin {Y} {lab}'))
rows=[dict(case=cs,scenario=sc,kpi=kk,value=vv) for cs,sc,k in tables for kk,vv in k.items()]
df=pd.DataFrame(rows); df.to_csv(f'{OUT}/OFFICIAL_KPIS_long.csv',index=False)
wide=df.pivot_table(index='kpi',columns=['case','scenario'],values='value',aggfunc='first',sort=False) if len(df) else pd.DataFrame()
if len(series): pd.concat(series).to_csv(f'{OUT}/OFFICIAL_DAILY_ENERGY.csv',index=False)
with open(f'{OUT}/OFFICIAL_RESULTS.md','w') as fh:
    fh.write(f'# Official simulator-paper results, engine {TAG}\n\nCompiled {pd.Timestamp.now():%Y-%m-%d %H:%M}. Reported days 3..last (warm-up days 1-2 dropped). Columns marked censored / over all attempts / incl. transformers are additional to the published definitions, not replacements.\n\n')
    if len(wide): fh.write(md(wide)+'\n')
    for f in sorted(os.listdir(OUT)):
        if f.startswith('impact_') and f.endswith('.csv'): fh.write(f'\nOutage-window impact table: `{f}`\n')
print(f'{len(tables)} runs compiled -> {OUT}')
