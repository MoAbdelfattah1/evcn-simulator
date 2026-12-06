"""Write the display values of the recalculated paper quantities; basic plots are drawn by plain_plots.py."""
from pathlib import Path
import csv
import pandas as pd

CONFIGS=['D3','D4','D5','D6','D4+D6','D3+D4+D5']
METRICS=[('connection_reliability_change','Connection reliability change',2,True,'min'),('waiting_time_change_min','Waiting time increase (min)',0,True,'max'),('voltage_deviation_change_pu','Nodal voltage deviation increase (p.u.)',2,True,'max'),('thermal_loading_change','Thermal loading ratio increase',2,True,'max')]

def render(out,formatter):
 out=Path(out);d=pd.read_csv(out/'data/selected84_paper_values.csv');idx=d.set_index(['duration_h','configuration']);dur=sorted(d.duration_h.unique())
 def values(col,h):return [float(idx.loc[(h,c),col]) for c in CONFIGS]
 def display(col,h,decimals,signed,recovery=False):
  vals=values(col,h)
  return [formatter.format_recovery(v) if recovery else formatter.format_number(v,decimals,signed=signed) for v in vals]
 def table(metric,decimals,signed=True,mean=False,recovery=False):
  cells=[]
  for h in dur:
   row=[f'{h:g}',*display(metric,h,decimals,signed,recovery)]
   if mean:row.append(formatter.format_number(sum(values(metric,h))/6,1,signed=signed))
   cells.append(row)
  return cells
 rows3=[]
 for col,decimals,sign,recovery in [('uf_increase_pct',0,True,False),('uf_recovery_h',1,False,True)]:
  for row in table(col,decimals,sign,mean=True,recovery=recovery):rows3.append([col,*row])
 with (out/'data/table3_display.csv').open('w',newline='') as f:w=csv.writer(f);w.writerow(['metric','duration_h',*CONFIGS,'mean']);w.writerows(rows3)
 rows4=[]
 for col,title,dec,sign,direction in METRICS:
  for row in table(col,dec,sign):rows4.append([col,*row])
 with (out/'data/table4_display.csv').open('w',newline='') as f:w=csv.writer(f);w.writerow(['metric','duration_h',*CONFIGS]);w.writerows(rows4)
 rounded=d.copy()
 for col,title,dec,sign,direction in METRICS:rounded[col]=[float(formatter.format_number(v,dec,signed=sign)) for v in rounded[col]]
 rounded[['duration_h','configuration',*[m[0] for m in METRICS]]].to_csv(out/'data/figure4_display_values.csv',index=False)
