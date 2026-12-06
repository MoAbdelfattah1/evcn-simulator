#!/usr/bin/env python3
"""Portable original-observation Operational Response grid analysis."""
from pathlib import Path
import argparse, csv, hashlib, json, os, shutil, subprocess, sys
HERE=Path(__file__).resolve().parent
ORIGINAL_OPS='<original_project_folder>/LATEST_PAPERS_JUNE_JULY_2026/03_Operational_Response'
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--output',type=Path,required=True)
p.add_argument('--data-root',type=Path,required=True,help='Root of the separately supplied original observation inputs')
a=p.parse_args();out=a.output.resolve()
if out.exists():p.error('Choose a new output directory; existing work is preserved.')
out.mkdir(parents=True);runtime=out/'runtime_tree'
shutil.copytree(HERE/'runtime_code',runtime,copy_function=shutil.copyfile)
# Require the explicit dataset root; never fall back to a historical machine path.
split=json.loads((HERE/'CODE_DATA_SPLIT.json').read_text())
for record in split['records']:
 if record['kind']!='recorded_scientific_input':continue
 relative=record['relative_path'];source=a.data_root.resolve()/relative
 if not source.is_file():raise FileNotFoundError('Required original observation input missing: '+str(source))
 observed=hashlib.sha256(source.read_bytes()).hexdigest()
 if observed!=record['sha256']:raise ValueError('Original observation identity mismatch: '+str(source))
 target=runtime/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
adapt=[]
for f in runtime.rglob('*.py'):
 text=f.read_text();new=text.replace(ORIGINAL_OPS,str(runtime))
 if new!=text:
  f.write_text(new);adapt.append(dict(relative=str(f.relative_to(runtime)),operation='Absolute source root portability only',occurrences=text.count(ORIGINAL_OPS)))
parents={f.parent.parent for f in runtime.rglob('*.py')if f.parent.name=='code'}|{f for f in runtime.iterdir()if f.is_dir()}
for d in parents:
 for sub in ['fig','tab','data','logs','output','source/fig','output/png','audit']:(d/sub).mkdir(parents=True,exist_ok=True)
env=os.environ.copy();env.update(MPLBACKEND='Agg',MPLCONFIGDIR=str(out/'mplcache'),PYTHONDONTWRITEBYTECODE='1')
# The calculation part of the retained builder creates the objects from which Table 2 and the Figure 3 and 4 values are exported.
steps=[('GRID_CALCULATION','86_results_plain_durations_reference_rules_20261012_v4/code/build_plain_duration_figure2.py',str(HERE/'export_original_grid_analysis.py'),None,None)]
calc=runtime/'86_results_plain_durations_reference_rules_20261012_v4/audit/calculated_grid_full'
reports=[]
for name,script,extra,args,stop in steps:
 cmd=[sys.executable,'-B',str(HERE/'run_retained_builder.py'),str(runtime),script,str(out/(name+'_READ_LOG.json')),extra or '-']
 if args is not None:cmd.append(json.dumps(args))
 step_env=dict(env,EVCN_BUILDER_STOP_BEFORE=stop) if stop else env
 with(out/(name+'_STDOUT_STDERR.log')).open('w')as log:r=subprocess.run(cmd,env=step_env,stdout=log,stderr=subprocess.STDOUT)
 if r.returncode:raise RuntimeError(name+' failed; see '+str(out/(name+'_STDOUT_STDERR.log')))
 read=json.loads((out/(name+'_READ_LOG.json')).read_text());external=[x for x in read['reads']if not x.startswith(str(runtime))and not x.startswith(str(HERE))and not x.startswith(str(out))and not x.startswith(tuple({os.path.realpath(__import__('tempfile').gettempdir())+os.sep, __import__('tempfile').gettempdir()+os.sep}))]
 if external:raise RuntimeError('Unstaged scientific source read: '+repr(external))
 reports.append(dict(step=name,status='PASS',external_scientific_reads=external))
# All science is calculated before layout templates or optional reference assertions are opened.
ch=json.loads((calc/'table2_changes.json').read_text());base=json.loads((calc/'table2_references.json').read_text());D={(x['metric'],x['duration_h'],x['setting']):x for x in ch};B={(x['metric'],x['duration_h']):x for x in base}
layout=(HERE/'table2_layout_without_values.tex').read_text()
for mk in ['ufi','rconn','wt','ufr']:
 for du in [3,12,15,24,36,48,120]:
  cells=[B[(mk,du)]['formatted']]+[D[(mk,du,st)]['formatted']for st in ['relay_only','shed_only','both']]
  for i,v in enumerate(cells):layout=layout.replace('@@'+mk+'_'+str(du)+'_'+str(i)+'@@',v)
if '@@'in layout:raise RuntimeError('Unresolved table layout placeholder')
(out/'Table2_recalculated.tex').write_text(layout)
with(out/'Table2_recalculated_cells.csv').open('w',newline='')as f:
 writer=csv.DictWriter(f,fieldnames=['metric','duration_h','setting','mean','minimum','maximum','formatted']);writer.writeheader()
 for x in base:writer.writerow({k:('base'if k=='setting'else x[k])for k in writer.fieldnames})
 for x in ch:writer.writerow({k:x[k]for k in writer.fieldnames})
manifest=[]
for f in [out/'Table2_recalculated.tex',out/'Table2_recalculated_cells.csv']+list(calc.glob('*.json')):manifest.append(dict(relative=str(f.relative_to(out)),bytes=f.stat().st_size,sha256=hashlib.sha256(f.read_bytes()).hexdigest()))
report=dict(status='PASS_ORIGINAL_OBSERVATION_ANALYSIS',stage='retained case measurements to grid-control means; no fresh simulation',steps=reports,path_adaptations=adapt,outputs=manifest,numerical_scope=dict(source_location_values=6720,table2_change_cells=84,table2_reference_cells=28,duration_curve_records=56,event_duration_records=14),reference_targets_read_by_launcher=False)
(out/'ANALYSIS_REPORT.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(dict(status=report['status'],output=str(out),table2_cells=112),indent=2))
