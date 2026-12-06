from pathlib import Path
import ast,json,csv,math,decimal
ns=ORIGINAL_NAMESPACE
S=ns['S'];B=ns['B'];M=ns['M'];np=ns['np'];pd=M.pd
out=Path(EXPORT_PARENT);out.mkdir(parents=True,exist_ok=True)
# Original formatting helpers retained verbatim from the historical table assembler.
source=(Path(ns['OPS'])/'97_table2_sd_range_options_20261013_v1/code/build_table2_comparison.py').read_text()
tree=ast.parse(source)
node=[n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name in ['rounded','fmt']]
assert len(node)==2
exec(compile(ast.Module(body=node,type_ignores=[]),'original_table2_format_helpers','exec'))
metrics=['ufi','rconn','wt','ufr'];settings=['relay_only','shed_only','both'];seeds=list(S.SEEDS)
records=[];base=[];full=[];curves=[];loc=[]
for seed in seeds:
 for (mk,setting),series in S.VS[seed].items():
  for (cf,du),value in series.items():loc.append(dict(seed=int(seed),metric=mk,setting=setting,location=cf,duration_h=int(du),value=float(value)))
for mk in metrics:
 for du in S.DUR:
  for st in settings:
   raw=[S.gcell(seed,mk,st,du)for seed in seeds]
   valid=[None if v=='NR'else 0.0 if v is None else float(v)for v in raw]
   full.append(dict(metric=mk,duration_h=int(du),setting=st,seeds=seeds,per_seed=valid,source_cell_state=['not_run'if v=='NR'else'negligible_to_zero'if v is None else'number'for v in raw]))
  raw=[S.gcell(seed,mk,'both',du)for seed in seeds];assert all(v!='NR'for v in raw)
  values=np.array([0.0 if v is None else float(v)for v in raw]);bas=[S.gbase(seed,mk,du)for seed in seeds];assert all(v is not None for v in bas)
  curves.append(dict(metric=mk,duration_h=int(du),per_seed=values.tolist(),mean=float(values.mean()),sample_sd=float(values.std(ddof=1)),baseline_per_seed=[float(v)for v in bas],baseline_mean=float(np.mean(bas))))
 for du in S.R7:
  nd=S.ND[mk];bs=[float(S.gbase(seed,mk,du))for seed in seeds];mean=float(np.mean(bs));low=min(bs);high=max(bs)
  base.append(dict(metric=mk,duration_h=int(du),seeds=seeds,per_seed=bs,mean=mean,minimum=low,maximum=high,formatted=ns['E72'].bstr(mk,mean)+'{\\scriptsize\\,['+fmt(low,nd,mk!='ufr')+', '+fmt(high,nd,mk!='ufr')+']}'))
  for st in settings:
   raw=[S.gcell(seed,mk,st,du)for seed in seeds];assert all(v!='NR'for v in raw);v=np.array([0.0 if z is None else float(z)for z in raw]);mean=float(v.mean());lo=float(v.min());hi=float(v.max())
   # Final accepted97v4display rule: dash only when every per-seed summary is zero.
   shown='--'if all(z==0.0 for z in v)else fmt(mean,nd,True)+'{\\scriptsize\\,['+fmt(lo,nd,True)+', '+fmt(hi,nd,True)+']}'
   records.append(dict(metric=mk,duration_h=int(du),setting=st,seeds=seeds,per_seed=v.tolist(),negligible_seeds=sum(z is None for z in raw),mean=mean,sample_sd=float(v.std(ddof=1)),minimum=lo,maximum=hi,formatted=shown))
# Original event selection/count averaging from opts80.figure3; accepted87/88change uses mean of per-seed shares.
e42=pd.read_csv(S.OPS/'67_new_corpus_results_20261006/data/events_both_seed42_newcorpus.csv')
rows=[dict(seed=42,dur=int(r.dur),td=r.trips_during,ta=r.trips_after,sd=r.sheds_during,sa=r.sheds_after)for r in e42.itertuples()]
m=S.M[(S.M.control_mode=='both')&(S.M.cap==100)]
rows +=[dict(seed=int(r.seed),dur=int(r.duration_h),td=r.trips_during,ta=r.trips_after,sd=r.sheds_during,sa=r.sheds_after)for r in m.itertuples()]
d=pd.DataFrame(rows).fillna(0.0);g=d.groupby(['seed','dur'])[['td','ta','sd','sa']].mean().reset_index()
J=dict(a={},ev={},base={},TS=[],SS=[],thr=2.0,bar_label='bars: ± one standard deviation across the five seeds');events=[]
for du in S.DUR:
 c=next(c for c in curves if c['metric']=='ufr'and c['duration_h']==du);J['a'][str(du)]=dict(mean=c['mean'],sd=c['sample_sd']);J['base'][str(du)]=c['baseline_mean'];q=g[g.dur==du];assert len(q)==5
 J['ev'][str(du)]=dict(td=float(q.td.mean()),ta=float(q.ta.mean()),sd=float(q.sd.mean()),sa=float(q.sa.mean()),trips_tot=float((q.td+q.ta).mean()),trips_sd=float((q.td+q.ta).std(ddof=1)),sheds_tot=float((q.sd+q.sa).mean()),sheds_sd=float((q.sd+q.sa).std(ddof=1)))
 assert ((q.td+q.ta)>0).all()and((q.sd+q.sa)>0).all()
 tr=100*q.ta/(q.td+q.ta);sh=100*q.sa/(q.sd+q.sa)
 J['TS'].append(f'{float(tr.mean()):.0f}');J['SS'].append(f'{float(sh.mean()):.0f}')
 events.append(dict(duration_h=int(du),n=5,trip_share_mean=float(tr.mean()),trip_share_sample_sd=float(tr.std(ddof=1)),shed_share_mean=float(sh.mean()),shed_share_sample_sd=float(sh.std(ddof=1)),per_seed=[dict(seed=int(r.seed),td=float(r.td),ta=float(r.ta),sd=float(r.sd),sa=float(r.sa),trip_share=float(100*r.ta/(r.td+r.ta)),shed_share=float(100*r.sa/(r.sd+r.sa)))for r in q.itertuples()]))
for name,value in [('table2_changes.json',records),('table2_references.json',base),('all_grid_duration_seed_cells.json',full),('figure3_duration_curves.json',curves),('source_location_values.json',loc),('event_share_calculated.json',events),('Figure4_calculated_values.json',J)]:
 (out/name).write_text(json.dumps(value,indent=2)+'\n')
(out/'CALCULATION_COMPLETED_BEFORE_FINAL_REFERENCES.json').write_text(json.dumps(dict(status='CALCULATED',table2_changes=len(records),table2_baselines=len(base),figure3_duration_records=len(curves),source_location_values=len(loc),event_duration_records=len(events),references_opened_by_this_exporter=False),indent=2)+'\n')
