#!/usr/bin/env python3
"""Post-calculation checks against independent retained paper records."""
from pathlib import Path
import argparse,csv,json,re,math,hashlib
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--assertions',required=True,type=Path);args=p.parse_args();out=args.output.resolve();a=args.assertions.resolve();calc=out/'runtime_tree/86_results_plain_durations_reference_rules_20261012_v4/audit/calculated_grid_full'
assert (out/'ANALYSIS_REPORT.json').exists(),'Calculate first.'
failures=[];counts={}
def eq(x,y,where):
 if isinstance(x,(int,float))and isinstance(y,(int,float)):
  ok=(math.isnan(x)and math.isnan(y))or abs(x-y)<=1e-10
 else:ok=x==y
 if not ok:failures.append(dict(where=where,calculated=x,expected=y))
ch=json.loads((calc/'table2_changes.json').read_text());ba=json.loads((calc/'table2_references.json').read_text());D={(x['metric'],x['duration_h'],x['setting']):x for x in ch};B={(x['metric'],x['duration_h']):x for x in ba}
# Actual printed cells and independent per-seed/range records are assertion-only.
titles={'Utilisation factor increase':'ufi','Connection reliability drop':'rconn','Waiting time rise':'wt','Recovery time':'ufr'};mk=None;cell_n=0
for line in(a/'Table2_reference.tex').read_text().splitlines():
 if '\\multicolumn{5}'in line:
  for title,m in titles.items():
   if title in line:mk=m
 if re.match(r'^\d+\s*&',line):
  parts=line.removesuffix('\\\\').split(' & ');du=int(parts[0]);v=[B[(mk,du)]['formatted']]+[D[(mk,du,st)]['formatted']for st in ['relay_only','shed_only','both']]
  for i,(x,y)in enumerate(zip(v,parts[1:])):eq(x,y,f'Table2:{mk}:{du}:{i}');cell_n+=1
assert cell_n==112;counts['table2_printed_cells']=cell_n
rc=json.loads((a/'Table2_expected_change_records.json').read_text())['all_records'];n=0
for r in rc:
 c=D[(r['metric'],r['duration'],r['setting'])];z=r['raw']
 for key in ['per_seed','mean','sample_sd','minimum','maximum']:
  if isinstance(z[key],list):
   for i,(x,y)in enumerate(zip(c[key],z[key])):eq(x,y,str((r['metric'],r['duration'],r['setting'],key,i)));n+=1
  else:eq(c[key],z[key],str((r['metric'],r['duration'],r['setting'],key)));n+=1
counts['table2_change_numeric_fields']=n
n=0
for r in json.loads((a/'Table2_expected_baseline_records.json').read_text())['records']:
 c=B[(r['metric'],r['duration'])]
 for key in ['per_seed','mean','minimum','maximum']:
  if isinstance(r[key],list):
   for i,(x,y)in enumerate(zip(c[key],r[key])):eq(x,y,str(('baseline',r['metric'],r['duration'],key,i)));n+=1
  else:eq(c[key],r[key],str(('baseline',r['metric'],r['duration'],key)));n+=1
counts['table2_reference_numeric_fields']=n
curves=json.loads((calc/'figure3_duration_curves.json').read_text());C={(x['metric'],x['duration_h']):x for x in curves};n=0
for panel in json.loads((a/'Figure3_expected_series.json').read_text())['figure2']:
 for seed,values in panel['series'].items():
  durations=[int(t['label'])for t in panel['ticks']]
  for du,v in zip(durations,values):eq(C[(panel['metric'],du)]['per_seed'][[42,100042,200042,300042,400042].index(int(seed))],v,str(('Figure3',panel['metric'],du,seed)));n+=1
counts['figure3_seed_curve_values']=n
J=json.loads((calc/'Figure4_calculated_values.json').read_text());E=json.loads((a/'Figure4_expected_values.json').read_text());n=0
def recurse(x,y,path='Figure4'):
 global n
 if isinstance(x,dict):
  eq(sorted(x),sorted(y),path+'keys')
  for k in x:recurse(x[k],y[k],path+'.'+k)
 elif isinstance(x,list):eq(x,y,path);n+=len(x)
 else:eq(x,y,path);n+=1
recurse(J,E);counts['figure4_values_and_labels']=n
calc_ev={int(x['duration_h']):x for x in json.loads((calc/'event_share_calculated.json').read_text())};n=0
with(a/'event_share_statistics.csv').open()as f:
 for r in csv.DictReader(f):
  du=int(r['duration_h']);seed=int(r['seed']);kind=r['series'];item=calc_ev[du];s=next(x for x in item['per_seed']if x['seed']==seed);pre='trip'if kind=='trips'else'shed';keys=('td','ta')if kind=='trips'else('sd','sa')
  computed=[s[keys[0]],s[keys[1]],s[keys[0]]+s[keys[1]],s[pre+'_share'],item[pre+'_share_mean'],item[pre+'_share_sample_sd']]
  for k,v in zip(['during_mean','after_mean','total_mean','share_percent','mean_share_percent','sample_SD_percentage_points'],computed):eq(v,float(r[k]),str(('event',kind,du,seed,k)));n+=1
counts['event_count_share_fields']=n
# Generate experimental-design count proof from input-stage observations, independently of the printed design table.
loc=json.loads((calc/'source_location_values.json').read_text());full={(r['seed'],r['setting'],r['location'],r['duration_h'])for r in loc};s42=sum(s==42 and st in ['base','both']for s,st,l,d in full);a42=sum(s==42 and st in ['relay_only','shed_only']for s,st,l,d in full);newg=sum(s!=42 and st in ['base','both']for s,st,l,d in full);newa=sum(s!=42 and st in ['relay_only','shed_only']for s,st,l,d in full)
with(out/'runtime_tree/71_options_v2_20261007/data/partial_charging_effects_sustained_with_36_60.csv').open()as f:pc42={(r['control_setting'],r['location'],r['duration_h'],r['partial_charging_percent'])for r in csv.DictReader(f)}
with(out/'runtime_tree/80_own_seed_normal_20261012/data/seed_runs_measures_own_normal.csv').open()as f:pcnew=[r for r in csv.DictReader(f)if float(r['cap'])<100 and r['outage_enabled']=='True']
design=dict(seed42_grid=s42,seed42_ablation=a42,seed42_partial=len(pc42),four_further_seeds_grid=newg,four_further_seeds_ablation=newa,four_further_seeds_partial=len(pcnew),seed42_partial_durations=sorted({int(float(x[2]))for x in pc42}),further_seed_partial_durations=sorted({int(float(r['duration_h']))for r in pcnew}),normal_references_excluded=True)
for k,v in [('seed42_grid',168),('seed42_ablation',168),('seed42_partial',864),('four_further_seeds_grid',672),('four_further_seeds_ablation',672),('four_further_seeds_partial',2592)]:eq(design[k],v,'Table1count:'+k)
(out/'EXPERIMENTAL_DESIGN_COUNT_CHECK.json').write_text(json.dumps(design,indent=2)+'\n');counts['table1_run_counts']=6
report=dict(status='PASS'if not failures else'FAIL',stage='Post-calculation assertions only; no targets used as scientific inputs',counts=counts,failures=failures)
(out/'REFERENCE_VERIFICATION.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2));raise SystemExit(0 if not failures else 1)
