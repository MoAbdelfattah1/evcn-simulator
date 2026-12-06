#!/usr/bin/env python3
"""Recalculate the Tipping Points paper from its recorded, projected observations.

This command performs no physical simulation. Its vendored numerical functions
retain the original calculations. Output directories must be new and empty.
"""
from __future__ import annotations
import argparse,hashlib,importlib.util,json,os,runpy,sys,time
from pathlib import Path

HERE=Path(__file__).resolve().parent

def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
 return h.hexdigest()

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def validate_inputs(root):
 manifest=json.loads((root/'INPUTS_MANIFEST.json').read_text())
 for item in manifest['files']:
  path=root/item['path']
  if not path.is_file() or digest(path)!=item['sha256']:raise RuntimeError('Missing or changed analysis input: '+item['path'])
 return manifest

def main(argv=None):
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--analysis-inputs',type=Path,default=HERE/'recorded_inputs')
 parser.add_argument('--output',required=True,type=Path)
 parser.add_argument('--check-reference',action='store_true',help='Compare only after recalculation, using separately retained reference arrays')
 args=parser.parse_args(argv);out=args.output.resolve();inputs=args.analysis_inputs.resolve()
 if out.exists() and any(out.iterdir()):raise RuntimeError('Use a new empty output directory')
 manifest=validate_inputs(inputs);out.mkdir(parents=True,exist_ok=True)
 for name in ['data','stage4','stage7','tables','audit']:(out/name).mkdir(exist_ok=True)
 os.environ['TIPPING_RECORDED_RUNS']=str(inputs/'runs');os.environ['TIPPING_CALCULATION_OUTPUT']=str(out)
 os.environ['MPLCONFIGDIR']=str(out/'audit/mpl');os.environ['XDG_CACHE_HOME']=str(out/'audit/cache');os.environ['FRESH']='1';os.environ['PYTHONDONTWRITEBYTECODE']='1'
 import numpy as np
 import pandas as pd
 import matplotlib
 sys.path.insert(0,str(HERE/'portable_builders'))
 import build_table_options_duration_columns as base
 import build_figure_v6 as bf
 registry=base.build_registry();durations=[3.,6.,7.5,9.,12.,15.,18.,21.,24.,36.,48.,60.,72.,96.,120.]
 expected={(s,d) for s in base.ALL_LOCATIONS for d in durations}
 if set(registry)!=expected:raise RuntimeError('The portable analysis input grid must contain exactly180selectedconditions')
 print('Calculating the original service and grid statistics for180conditions',flush=True)
 tables=runpy.run_path(str(HERE/'portable_builders/build_tables_v9.py'),run_name='tipping_original_tables')
 print('Calculating the original recovery curves for180conditions',flush=True)
 # Run the calculation part of the retained recovery builder.
 recovery_path=HERE/'portable_builders/build_recovery_curve.py';recovery_source=recovery_path.read_text()
 recovery={'__name__':'tipping_original_recovery','__file__':str(recovery_path)};exec(compile(recovery_source,str(recovery_path),'exec'),recovery)
 peaks=[];time_rows=[];normal=bf.baseline()
 for i,((districts,duration),path) in enumerate(sorted(registry.items()),1):
  c=bf.curve(registry,normal,districts,duration);rh=recovery['RH'][(districts,duration)]
  label=base.loc_label(districts)
  peaks.append({'config':label,'duration_h':duration,'smoothed_uf_peak_pct':c['peak_v'],'peak_receiving_district':c['peak_recv'],'recovery_days':rh,'source_folder':path.name})
  for t,v,receiver in zip(c['t'],c['v'],c['dist']):time_rows.append({'configuration':label,'duration_h':duration,'hours_since_outage_start':float(t),'hours_after_restoration':float(t-duration),'smoothed_uf_increase_percent':float(v),'receiving_district':int(receiver)})
  if i%30==0:print('Calculated UF curves:',i,flush=True)
 peak_path=out/'stage4/uf180_calculated.csv';pd.DataFrame(peaks).to_csv(peak_path,index=False)
 pd.DataFrame(time_rows).to_csv(out/'data/uf_curves_all180.csv',index=False)
 chain=HERE/'selection_chain'
 v4=load('tipping_v4',chain/'results_decision_package_v4/scripts/build_tables_v4.py')
 v4.MAX_CACHE=out/'key_results/revision/r2_v1/tables_v9_cache.pkl'
 v4.RECOVERY_CACHE=out/'key_results/revision/recovery_v1/recovery_cache.pkl';v4.UF_CSV=peak_path
 frame4,normal_reference=v4.load_maximum_frame();frame4.to_csv(out/'stage4/all_180_maximum_values_v4.csv',index=False)
 v7=load('tipping_v7',chain/'results_final_artifacts_v7/build_final_maximum_tables_v7.py')
 v7.SOURCE=out/'stage4/all_180_maximum_values_v4.csv';frame7=v7.prepare_frame();stage7=out/'stage7/maximum_all180_with_recovery_hours_v7.csv';frame7.to_csv(stage7,index=False)
 recovery_frame=frame7[['configuration','duration_h','uf_recovery_days']].rename(columns={'duration_h':'outage_hours'})
 recovery_frame.to_csv(out/'stage7/figure3_uf_recovery_all180_v7.csv',index=False)
 v14=load('tipping_v14',chain/'results_final_artifacts_v14/build_paper_review_v14.py')
 v14.V10.V9.SOURCE=stage7;selected=v14.select_table_data()
 selected.to_csv(out/'data/selected84_paper_values.csv',index=False)
 frame7.to_csv(out/'data/all180_paper_values.csv',index=False)
 (out/'tables/original_v14_combined_table_body.tex').write_text(v14.table_body(selected))
 (out/'audit/normal_references.json').write_text(json.dumps(normal_reference,indent=2)+'\n')
 # Final paper splits these quantities across Tables3–4. Retain the original
 # selection and original values, then export their figure inputs separately.
 selected[['duration_h','configuration','uf_increase_pct','uf_recovery_h']].to_csv(out/'data/table3_numeric_values.csv',index=False)
 consequence_cols=['connection_reliability_change','waiting_time_change_min','voltage_deviation_change_pu','thermal_loading_change']
 selected[['duration_h','configuration',*consequence_cols]].to_csv(out/'data/table4_numeric_values.csv',index=False)
 selected.groupby('duration_h',sort=True)[['uf_increase_pct','uf_recovery_h']].agg(['mean','min','max']).to_csv(out/'data/figure3_mean_min_max.csv')
 selected[['duration_h','configuration',*consequence_cols]].to_csv(out/'data/figure4_raw_values.csv',index=False)
 (out/'audit/calculation_scope.json').write_text(json.dumps({'conditions_recalculated':len(frame7),'paper_selected_cells':len(selected),'twelve_configurations':True,'fifteen_calculation_durations':durations,'selected_durations':v14.TABLE_DURATIONS,'selected_configurations':v14.V10.V9.CONFIGURATIONS,'physical_simulations_run':0,'reference_inputs_used_in_calculation':False,'original_functions_retained':True,'fresh_recorded_observation_analysis':True,'input_projection':manifest.get('projection'),'environment':{'python':sys.version,'numpy':np.__version__,'pandas':pd.__version__,'matplotlib':matplotlib.__version__},'final_artwork_builder_scope':'Original numerical source only; basic default plots in plain_plots. The manuscript figure styling is not part of this release.'},indent=2)+'\n')
 from render_views import render
 render(out,v14.V10.V9)
 from plain_plots import draw
 draw(out)
 # Reference values are deliberately opened only after all calculated arrays
 # have been written. They cannot select inputs or change a result.
 if args.check_reference:
  reference=HERE/'reference_targets';ref=pd.read_csv(reference/'all_180_maximum_values_v4.csv')
  cols=['connection_reliability_change','waiting_time_change_min','voltage_deviation_change_pu','thermal_loading_change','uf_increase_pct','uf_recovery_days']
  paired=frame4.merge(ref,on=['configuration','duration_h'],suffixes=('_actual','_reference'),validate='one_to_one')
  diffs={col:float(np.max(np.abs(paired[col+'_actual']-paired[col+'_reference']))) for col in cols}
  saved=json.loads((reference/'original_cache_values.json').read_text());cache_errors=[]
  for rec in saved['data']:
   key=(tuple(rec['districts']),rec['duration_h']);actual=tables['DATA'][key]
   for metric,values in rec['metrics'].items():
    cache_errors.extend(abs(float(a)-float(b)) for a,b in zip(actual[metric],values))
  rh_errors=[abs(float(recovery['RH'][(tuple(rec['districts']),rec['duration_h'])])-float(rec['recovery_days'])) for rec in saved['recovery']]
  summary={'complete_array_rows':len(paired),'cells_per_metric':len(paired),'metric_maximum_absolute_differences':diffs,'original_cache_scalar_values_compared':len(cache_errors),'original_cache_maximum_difference':max(cache_errors),'original_recovery_values_compared':len(rh_errors),'original_recovery_maximum_difference':max(rh_errors),'tolerance':1e-8}
  selected_ref=pd.read_csv(reference/'selected84_v14.csv')
  selected_pair=selected.merge(selected_ref,on=['configuration','duration_h'],suffixes=('_actual','_reference'),validate='one_to_one')
  selected_columns=cols[:-1]+['uf_recovery_h']
  selected_diffs={col:float(np.max(np.abs(selected_pair[col+'_actual']-selected_pair[col+'_reference']))) for col in selected_columns}
  import csv
  actual_display={}
  for table in ['table3','table4']:
   with (out/('data/'+table+'_display.csv')).open() as f:
    for row in csv.DictReader(f):
     for config in ['D3','D4','D5','D6','D4+D6','D3+D4+D5']+(['mean'] if table=='table3' else []):actual_display[(table,row['metric'],float(row['duration_h']),config)]=row[config]
  display_reference=json.loads((reference/'paper_display_reference.json').read_text())
  display_mismatches=[]
  for row in display_reference['cells']:
   key=(row['table'],row['metric'],row['duration_h'],row['configuration']);actual=actual_display.get(key)
   if actual is None or float(actual)!=float(row['printed']):display_mismatches.append({'cell':row,'actual':actual})
  summary.update({'selected84_rows':len(selected_pair),'selected84_maximum_differences':selected_diffs,'printed_values_compared':len(display_reference['cells']),'printed_value_mismatches':display_mismatches})
  summary['passed']=len(paired)==180 and max(diffs.values())<=1e-8 and max(cache_errors)<=1e-8 and max(rh_errors)<=1e-8 and len(selected_pair)==84 and max(selected_diffs.values())<=1e-8 and len(display_reference['cells'])==532 and not display_mismatches
  (out/'audit/reference_check.json').write_text(json.dumps(summary,indent=2)+'\n')
  if not summary['passed']:raise RuntimeError('Recalculated arrays differ from retained source; seeaudit/reference_check.json')
 print('Recorded analysis complete:',out,flush=True)

if __name__=='__main__':main()
