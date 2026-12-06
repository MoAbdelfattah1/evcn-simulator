"""Real Berlin case data in the preserved dashboard's map schema."""
from pathlib import Path
from functools import lru_cache
import json,csv,sqlite3
import pandas as pd
from pyproj import Transformer
from evcn.config import project_root
ROOT=Path(__file__).resolve().parent;ENGINE=project_root();TRANS=Transformer.from_crs(25832,4326,always_xy=True)
def year(network_id):
 y=network_id.split('_')[1]if'_'in network_id else'today'
 return y if y in {'today','2030','2040'}else'today'
def cache(network_id):return ENGINE/'data'/('network_cache_berlin_bnetza'+{'today':'','2030':'_SENATE_2030_full','2040':'_SENATE_2040_full'}[year(network_id)])
@lru_cache(maxsize=6)
def stations(network_id):
 p=ROOT/'static/case_data'/f'berlin_sites_{year(network_id)}.json'
 rows=[{'id':s['id'],'node':s['district'],'district_id':s['district'],'lat':s['lat'],'lon':s['lon'],'n_chargers':s['ports'],'power_kw_max':s['power']}for s in json.loads(p.read_text())]
 if year(network_id)=='today':
  db=sqlite3.connect(f'file:{ENGINE}/data/exact_road/berlin_today.sqlite?mode=ro',uri=True)
  indices=dict(db.execute('SELECT station_id,station_road_node_i FROM station_sites'));db.close()
  for row in rows:row['station_road_node_i']=indices.get(row['id'])
 return rows
@lru_cache(maxsize=6)
def road_graph(network_id):
 ns=pd.read_csv(cache(network_id)/'district_nodes.csv');ls=pd.read_csv(cache(network_id)/'district_links.csv');nodes=[]
 for r in ns.itertuples():
  lon,lat=TRANS.transform(float(r.x),float(r.y));nodes.append({'id':int(r.node),'district_id':int(r.district_id),'x':float(r.x),'y':float(r.y),'lat':lat,'lon':lon,'viz_x':float(r.x),'viz_y':float(r.y),'is_district_center':True,'num_chargers':int(getattr(r,'num_chargers',0))})
 edges=[{'from':int(r.init_node),'to':int(r.term_node),'length_km':float(r.length_km),'is_interdistrict':True,'district_id':0,'speed_limit_kmh':float(getattr(r,'speed_limit_kmh',30))}for r in ls.itertuples()]
 return {'nodes':nodes,'edges':[],'stations':stations(network_id),'bounds':{'lat_min':min(n['lat']for n in nodes),'lat_max':max(n['lat']for n in nodes),'lon_min':min(n['lon']for n in nodes),'lon_max':max(n['lon']for n in nodes)},'summary':{'node_count':len(nodes),'edge_count':len(edges),'station_count':len(stations(network_id))}}
@lru_cache(maxsize=6)
def topology(network_id):
 data=road_graph(network_id);return {'geographic':True,'engine_supported':True,'buses':[{'id':n['district_id'],'x':n['x'],'y':n['y'],'lat':n['lat'],'lon':n['lon'],'type':'PGR','p_mw':0.,'label':f'Planning area {n["district_id"]} (reference point)'}for n in data['nodes']],'lines':[]}
@lru_cache(maxsize=3)
def locations(network_id):
 y=year(network_id);df=pd.read_csv(ENGINE/f'data/population_cache/berlin_{y}_review5000.csv');points={}
 for label in ['home','work','shop']:
  rows=df.dropna(subset=[f'{label}_x',f'{label}_y']);g=rows.groupby([f'{label}_x',f'{label}_y']).size();pts=[]
  for (x,y),n in g.items():
   lon,lat=TRANS.transform(x,y);pts.append({'lat':lat,'lon':lon,'count':int(n)})
  points[label]=pts
 return points
@lru_cache(maxsize=1)
def street_graph():
 db=sqlite3.connect(f'file:{ENGINE}/data/exact_road/berlin_today.sqlite?mode=ro',uri=True);rows=db.execute('SELECT road_node_id,x_25832,y_25832 FROM road_nodes').fetchall();db.close();nodes={}
 for node,x,y in rows:
  lon,lat=TRANS.transform(x,y);nodes[str(node)]=[lat,lon]
 edges=[];seen=set()
 with (ENGINE/'data/exact_road/road_links.csv').open()as f:
  for r in csv.DictReader(f):
   if 'car' not in r['modes'].split(','):continue
   key=(r['from'],r['to'])
   if r['from']in nodes and r['to']in nodes and key not in seen:
    seen.add(key);edges.append([nodes[r['from']],nodes[r['to']]])
 return {'edges':edges,'node_count':len(nodes),'edge_count':len(edges),'description':'All directed car-road links in the supplied Berlin routing graph. Coordinates are transformed from EPSG:25832 to WGS84; straight link geometry joins the supplied road nodes.'}
