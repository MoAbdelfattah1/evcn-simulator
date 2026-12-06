from pathlib import Path
import sys,runpy,json,os,traceback
sys.dont_write_bytecode=True
root=Path(sys.argv[1]).resolve(); rel=sys.argv[2]; log=Path(sys.argv[3]); extra=sys.argv[4] if len(sys.argv)>4 and sys.argv[4]!='-' else None; builder_args=json.loads(sys.argv[5]) if len(sys.argv)>5 else None; reads=[]
f=log.open('w')
writing_flags=os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_APPEND|os.O_TRUNC
import tempfile
TMP_PREFIXES=tuple({os.path.realpath(tempfile.gettempdir())+os.sep, tempfile.gettempdir()+os.sep})  # computed once, before the audit hook is installed
def audit(event,args):
 if event=='open'and len(args)>=3:
  p,m,fl=args[:3]
  if isinstance(p,(str,bytes,os.PathLike)):
   q=os.path.realpath(os.fsdecode(p));w=(isinstance(m,str)and any(c in m for c in 'wax+'))or(isinstance(fl,int)and fl&writing_flags)
   if w and not(q.startswith(str(root)+os.sep)or q.startswith(TMP_PREFIXES)):raise PermissionError('Release analysis write outside new work copy: '+q)
   if not w and Path(q).suffix in ['.csv','.json','.tex','.py','.pkl']and not any(x in q for x in ['/Python.framework/','/site-packages/','/lib/python','/matplotlib/mpl-data/']):reads.append(q)
sys.addaudithook(audit)
try:
 if builder_args is not None: sys.argv=[str(root/rel)]+builder_args
 stop=os.environ.get('EVCN_BUILDER_STOP_BEFORE')
 if stop:
  # Run only the calculation part of a retained builder; its drawing code after the marker is not executed.
  code=(root/rel).read_text()
  if code.count(stop)!=1:raise RuntimeError('Unexpected builder source: '+rel)
  ns={'__name__':'__main__','__file__':str(root/rel)};exec(compile(code[:code.index(stop)],str(root/rel),'exec'),ns)
 else:ns=runpy.run_path(str(root/rel),run_name='__main__')
 if extra:
  runpy.run_path(extra,init_globals={'ORIGINAL_NAMESPACE':ns,'EXPORT_PARENT':root/Path(rel).parts[0]/'audit/calculated_grid_full'})
 f.write(json.dumps({'status':'PASS','reads':sorted(set(reads))},indent=2));f.close()
except BaseException as e:
 f.write(json.dumps({'status':'FAIL','error':repr(e),'traceback':traceback.format_exc(),'reads':sorted(set(reads))},indent=2));f.close();raise
