"""Read-only, case-data adapter for Berlin charging-site road access.

This module contains no charging, queueing, power-flow or recovery algorithm.
It supplies real site identities and directed road distances to a common engine.
The station inventory must match the SQLite cache; otherwise construction fails.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from functools import lru_cache
import csv,hashlib,json,math,os,sqlite3
import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from pyproj import Transformer

@dataclass(frozen=True)
class SiteRoute:
    station_id:int
    pgr_node:int
    district_id:int
    distance_km:float
    travel_time_h:float
    origin_snap_m:float
    station_snap_m:float
    method:str

@dataclass(frozen=True)
class RoadLeg:
    distance_km:float
    travel_time_h:float
    origin_snap_m:float
    destination_snap_m:float
    method:str

class InventoryMismatch(ValueError):
    pass

_PRED_TABLES={}

def _shared_pred_table(access):
    """Read an optional memory-mapped predecessor table selected by EVCN_PRED_TABLE.

    Without that environment variable, predecessor rows are computed on demand.
    A supplied table must come from the same directed Dijkstra call used by
    _route_tree, with int32 predecessors, for the active road graph. A mismatched
    graph is rejected. Memory mapping lets parallel processes share file-backed
    rows without loading a separate full table into each process.
    """
    path=os.environ.get('EVCN_PRED_TABLE')
    if not path:return None
    hit=_PRED_TABLES.get((path,id(access)))
    if hit is not None:return hit
    access._load_graph()
    h=hashlib.sha256()
    for a in (access.graph.indptr,access.graph.indices,access.graph.data):h.update(np.ascontiguousarray(a).tobytes())
    h.update(str(access.graph.shape).encode())
    meta=json.loads(Path(path).with_suffix('.json').read_text())
    n=len(access.node_ids)
    if meta.get('graph_signature_sha256')!=h.hexdigest() or int(meta.get('nodes',-1))!=n:
        raise ValueError(f'EVCN_PRED_TABLE {path} was built for a different road graph')
    table=np.load(path,mmap_mode='r')
    if table.shape!=(n,n) or table.dtype!=np.int32:raise ValueError('EVCN_PRED_TABLE has the wrong shape or type')
    _PRED_TABLES[(path,id(access))]=table
    return table

class ExactRoadAccess:
    def __init__(self, sqlite_path, stations_csv, road_links_csv=None,*,inventory_policy='require_match'):
        if inventory_policy not in {'require_match','rebuild_routes'}:raise ValueError('Unknown inventory policy')
        self.sqlite_path=Path(sqlite_path).resolve()
        self.connection=sqlite3.connect(self.sqlite_path.as_uri()+'?mode=ro',uri=True)
        self.connection.row_factory=sqlite3.Row
        self.meta={}
        for r in self.connection.execute('SELECT * FROM meta'):
            try:value=json.loads(r['value'])
            except json.JSONDecodeError:
                if r['key'] not in {'stations_csv','road_nodes_csv','road_links_csv'}:raise
                value=str(r['value'])
            self.meta[r['key']]=value
        if self.meta.get('routing_crs')!='EPSG:25832':
            raise ValueError('Unsupported road coordinate reference system')
        self.snap_speed_kmh=float(self.meta['snap_speed_kmh'])
        if self.snap_speed_kmh<=0:raise ValueError('Invalid snap speed')
        self.sites={int(r['station_id']):dict(r) for r in self.connection.execute('SELECT * FROM station_sites')}
        with Path(stations_csv).open() as f:csv_sites={int(r['station_id']):r for r in csv.DictReader(f)}
        mismatch=[]
        if set(csv_sites)!=set(self.sites):mismatch.append('station ID sets differ')
        for sid,r in self.sites.items():
            s=csv_sites.get(sid)
            if s is None:continue
            if math.hypot(float(s['x'])-r['x_station_source'],float(s['y'])-r['y_station_source'])>.01:
                mismatch.append(f'station {sid}: coordinates differ');break
            if int(s['num_chargers'])!=r['num_chargers'] or abs(float(s['power_kw'])-r['power_kw'])>1e-6:
                mismatch.append(f'station {sid}: ports or power differ');break
            if int(s['node'])!=r['pgr_node'] or int(s['district_id'])!=r['district_id']:
                mismatch.append(f'station {sid}: PGR mapping differs');break
        if mismatch and inventory_policy=='require_match':
            self.connection.close()
            raise InventoryMismatch('; '.join(mismatch)+'. Rebuild site routes for the chosen inventory; do not join these files by station_id.')
        rows=list(self.connection.execute('SELECT * FROM road_nodes ORDER BY node_i'))
        self.node_ids=np.array([int(r['node_i']) for r in rows])
        self.node_xy=np.array([(r['x_25832'],r['y_25832']) for r in rows],dtype=float)
        assert np.array_equal(self.node_ids,np.arange(len(rows)))
        self.road_id_to_i={str(r['road_node_id']):int(r['node_i']) for r in rows}
        self.tree=cKDTree(self.node_xy);self.links_path=Path(road_links_csv) if road_links_csv else None
        self.graph=None;self.edge_length={}
        self.output_transformer=Transformer.from_crs('EPSG:25832','EPSG:4326',always_xy=True)
        self.inventory_mismatch=tuple(mismatch)
        self.use_cached_candidates=not mismatch and inventory_policy=='require_match'
        if not self.use_cached_candidates:
            if self.links_path is None:raise ValueError('Rebuilding site routes requires directed road links')
            transformer=Transformer.from_crs(self.meta['station_source_crs'],self.meta['routing_crs'],always_xy=True)
            rebuilt={}
            for sid,s in csv_sites.items():
                x,y=transformer.transform(float(s['x']),float(s['y']));node_i,snap=self.nearest_road_node(x,y)
                rebuilt[sid]={'station_id':sid,'pgr_node':int(s['node']),'district_id':int(s['district_id']),'station_road_node_i':node_i,'x_25832':x,'y_25832':y,'station_snap_m':snap,'num_chargers':int(s['num_chargers']),'power_kw':float(s['power_kw'])}
            self.sites=rebuilt

    def close(self):
        self.connection.close()
        self._routes_from_node.cache_clear()
        self._route_tree.cache_clear()
        self._cached_station_routes.cache_clear()
        getattr(self,'_site_cache',{}).clear();getattr(self,'_nearest_memo',{}).clear();getattr(self,'_pred_cache',{}).clear();getattr(self,'_site_route_memo',{}).clear()

    @lru_cache(maxsize=int(os.environ.get('EVCN_CANDIDATE_LRU','4096')))
    def _cached_station_routes(self,origin):
        return {int(r['station_id']):dict(r) for r in self.connection.execute('SELECT * FROM candidates WHERE origin_node_i=? ORDER BY rank',(int(origin),))}

    def nearest_road_node(self,x,y):
        x=float(x);y=float(y);memo=getattr(self,'_nearest_memo',None)
        if memo is None:memo=self._nearest_memo={}
        hit=memo.get((x,y))
        if hit is not None:return hit
        if not math.isfinite(x) or not math.isfinite(y):raise ValueError('Finite EPSG:25832 coordinates required')
        snap_m,idx=self.tree.query((x,y))
        hit=(int(self.node_ids[int(idx)]),float(snap_m))
        if len(memo)>=int(os.environ.get('EVCN_NEAREST_MEMO_MAX','4000000')):memo.pop(next(iter(memo)))
        memo[(x,y)]=hit;return hit

    def _route(self,row,origin_snap_m,method):
        return SiteRoute(int(row['station_id']),int(row['pgr_node']),int(row['district_id']),
            float(row['road_distance_km'])+origin_snap_m/1000.,
            float(row['road_travel_time_h'])+origin_snap_m/1000./self.snap_speed_kmh,
            origin_snap_m,float(row['station_snap_m']),method)

    def candidates(self,x,y,*,excluded_station_ids=(),blocked_districts=(),allowed_districts=None,maximum_distance_km=float('inf'),limit=None,fallback_if_empty=True):
        origin,snap_m=self.nearest_road_node(x,y)
        excluded=set(excluded_station_ids);blocked=set(blocked_districts)
        allowed=None if allowed_districts is None else set(allowed_districts)
        def accept(route):
            return math.isfinite(route.distance_km) and math.isfinite(route.travel_time_h) and route.station_id not in excluded and route.district_id not in blocked and (allowed is None or route.district_id in allowed) and route.distance_km<=maximum_distance_km
        rows=self._cached_station_routes(origin).values() if self.use_cached_candidates else []
        result=[route for row in rows if accept(route:=self._route(row,snap_m,'cached_directed_road'))]
        if (not result and fallback_if_empty) or not self.use_cached_candidates:
            if self.links_path is None:
                raise RuntimeError('No feasible cached top-200 site; road links are required to check sites beyond the cache. A cache miss is not proof that no charger is reachable.')
            result=self._fallback_candidates(origin,snap_m,excluded,blocked,allowed,maximum_distance_km)
        result.sort(key=lambda r:(r.travel_time_h,r.distance_km,r.station_id))
        return result if limit is None else result[:int(limit)]

    def route_to_station(self,x,y,station_id):
        origin,snap_m=self.nearest_road_node(x,y)
        return self._route_to_site(origin,snap_m,int(station_id))

    def route_between_sites(self,origin_station_id,destination_station_id):
        a=self.sites[int(origin_station_id)];b=self.sites[int(destination_station_id)]
        if int(origin_station_id)==int(destination_station_id):
            return SiteRoute(int(destination_station_id),int(b['pgr_node']),int(b['district_id']),0.,0.,0.,0.,'same_site')
        return self._route_to_site(int(a['station_road_node_i']),float(a['station_snap_m']),int(destination_station_id))

    def route_from_station_to_activity(self,station_id,x,y):
        """Directed outgoing leg; never substitute the reversed incoming route."""
        site=self.sites[int(station_id)];destination,snap_m=self.nearest_road_node(x,y)
        origin=int(site['station_road_node_i']);times,lengths,_=self._route_tree(origin)
        self._length_to_target(origin,destination)
        origin_snap=float(site['station_snap_m']);connectors=(origin_snap+snap_m)/1000.
        return RoadLeg(float(lengths[destination])+connectors,float(times[destination])+connectors/self.snap_speed_kmh,origin_snap,snap_m,'directed_road_outgoing')

    def route_from_station(self,station_id,x,y):
        """Common-engine integration alias for the directed outgoing leg."""
        return self.route_from_station_to_activity(station_id,x,y)

    def route_between_activities(self,origin_x,origin_y,destination_x,destination_y):
        """Directed activity-to-activity baseline for an explicit detour comparison."""
        origin,a=self.nearest_road_node(origin_x,origin_y);destination,b=self.nearest_road_node(destination_x,destination_y)
        times,lengths,_=self._route_tree(origin);self._length_to_target(origin,destination);connectors=(a+b)/1000.
        return RoadLeg(float(lengths[destination])+connectors,float(times[destination])+connectors/self.snap_speed_kmh,a,b,'directed_road_activity_leg')

    def _route_to_site(self,origin,snap_m,sid):
        if sid not in self.sites:raise KeyError(f'Unknown exact station ID {sid}')
        if self.use_cached_candidates:
            memo=getattr(self,'_site_route_memo',None)
            if memo is None:memo=self._site_route_memo={};self._site_route_memo_cap=int(os.environ.get('EVCN_SITE_ROUTE_MEMO','2000000'))
            key=(int(origin),float(snap_m),int(sid));hit=memo.get(key)
            if hit is not None:return hit
        row=self._cached_station_routes(int(origin)).get(int(sid)) if self.use_cached_candidates else None
        if row is not None:
            route=self._route(row,snap_m,'cached_directed_road')
            if len(memo)>=self._site_route_memo_cap:memo.pop(next(iter(memo)))
            memo[key]=route;return route
        self._ensure_site_arrays();s=self.sites[sid];ss=float(s['station_snap_m'])
        road_h_all,road_km_all=self._site_arrays(int(origin));i=self._site_index[int(sid)]
        road_h=float(road_h_all[i]);road_km=float(road_km_all[i])
        return SiteRoute(sid,int(s['pgr_node']),int(s['district_id']),road_km+(snap_m+ss)/1000.,road_h+(snap_m+ss)/1000./self.snap_speed_kmh,snap_m,ss,'directed_road_fallback')

    # Exact all-sites fallback without per-site predecessor walks.
    def _ensure_site_arrays(self):
        if getattr(self,'_site_ids',None) is not None:return
        order=list(self.sites)
        self._site_ids=np.array(order,dtype=np.int64)
        self._site_targets=np.array([int(self.sites[s]['station_road_node_i']) for s in order],dtype=np.int64)
        self._site_ss=np.array([float(self.sites[s]['station_snap_m']) for s in order],dtype=np.float64)
        self._site_pgr=np.array([int(self.sites[s]['pgr_node']) for s in order],dtype=np.int64)
        self._site_district=np.array([int(self.sites[s]['district_id']) for s in order],dtype=np.int64)
        self._site_index={int(s):i for i,s in enumerate(order)}
        self._site_cache={};self._site_cache_cap=int(os.environ.get('EVCN_SITE_CACHE_ORIGINS','40000'))

    def _fill_tree_lengths(self,origin):
        """Road length to every reachable node on the shortest-time tree.

        Each node's value is one addition, parent length + tree-edge length,
        exactly the addition `_length_to_target` performs for that node, so the
        filled array is bit-identical to what repeated per-target walks produce.
        Nodes are processed parent-before-child, one tree level per iteration.
        """
        times,lengths,previous=self._route_tree(int(origin))
        n=len(times);pending=np.flatnonzero(np.isfinite(times)&~np.isfinite(lengths))
        if pending.size==0:return times,lengths
        parent=previous[pending];elen=np.asarray(self.length_graph[parent,pending]).ravel()
        done=np.isfinite(lengths)
        while pending.size:
            ready=done[parent]
            if not ready.any():raise ValueError('Reachable node lacks a directed predecessor')
            r=pending[ready];lengths[r]=lengths[parent[ready]]+elen[ready];done[r]=True
            pending=pending[~ready];parent=parent[~ready];elen=elen[~ready]
        return times,lengths

    def _site_arrays(self,origin):
        self._ensure_site_arrays();origin=int(origin);hit=self._site_cache.get(origin)
        if hit is not None:return hit
        self._load_graph();times,lengths=self._fill_tree_lengths(origin)
        arrays=(times[self._site_targets].copy(),lengths[self._site_targets].copy())
        if len(self._site_cache)>=self._site_cache_cap:self._site_cache.pop(next(iter(self._site_cache)))
        self._site_cache[origin]=arrays;return arrays

    def _fallback_candidates(self,origin,snap_m,excluded,blocked,allowed,maximum_distance_km):
        """Same routes, filter and values as the per-site scan; vectorised."""
        road_h,road_km=self._site_arrays(origin);snap_m=float(snap_m)
        conn=(snap_m+self._site_ss)/1000.
        dist=road_km+conn;tt=road_h+conn/self.snap_speed_kmh
        ok=np.isfinite(dist)&np.isfinite(tt)&(dist<=maximum_distance_km)
        if excluded:ok&=~np.isin(self._site_ids,np.fromiter((int(v) for v in excluded),dtype=np.int64))
        if blocked:ok&=~np.isin(self._site_district,np.fromiter((int(v) for v in blocked),dtype=np.int64))
        if allowed is not None:ok&=np.isin(self._site_district,np.fromiter((int(v) for v in allowed),dtype=np.int64))
        return [SiteRoute(int(self._site_ids[i]),int(self._site_pgr[i]),int(self._site_district[i]),float(dist[i]),float(tt[i]),snap_m,float(self._site_ss[i]),'directed_road_fallback') for i in np.flatnonzero(ok)]

    def _predecessors(self,origin):
        """Compact per-origin predecessor array (int32) from the same Dijkstra as _route_tree.
        Unreachable nodes hold -9999 exactly as scipy returns them, so `previous[target]<0`
        is equivalent to the reference's `not isfinite(times[target])` test."""
        table=_shared_pred_table(self)  # engine_fast: shared precomputed rows (identical values), when EVCN_PRED_TABLE is set
        if table is not None:return table[int(origin)]
        cache=getattr(self,'_pred_cache',None)
        if cache is None:cache=self._pred_cache={};self._pred_cap=int(os.environ.get('EVCN_PRED_CACHE_ORIGINS','40000'))
        origin=int(origin);hit=cache.get(origin)
        if hit is not None:return hit
        _,_,previous=self._route_tree(origin);hit=np.asarray(previous,dtype=np.int32).copy()
        if len(cache)>=self._pred_cap:cache.pop(next(iter(cache)))
        cache[origin]=hit;return hit

    def _load_graph(self):
        if self.graph is not None:return
        if self.links_path is None:raise RuntimeError('Target outside cached top-200; directed road links required')
        edges={}
        with self.links_path.open() as f:
            for r in csv.DictReader(f):
                if 'car' not in r['modes'].split(','):continue
                a=self.road_id_to_i.get(r['from']);b=self.road_id_to_i.get(r['to'])
                if a is None or b is None:continue
                length=float(r['length_m'])/1000.;speed=float(r['freespeed'])*3.6
                if length<0 or speed<=0:raise ValueError('Invalid directed road link')
                candidate=(length/speed,length)
                if (a,b) not in edges or candidate<edges[(a,b)]:edges[(a,b)]=candidate
        self.edge_length={k:v[1] for k,v in edges.items()}
        self.edge_time={k:v[0] for k,v in edges.items()}
        self.length_graph=csr_matrix(([v[1] for v in edges.values()],([k[0] for k in edges],[k[1] for k in edges])),shape=(len(self.node_ids),len(self.node_ids)))
        self.graph=csr_matrix(([v[0] for v in edges.values()],([k[0] for k in edges],[k[1] for k in edges])),shape=(len(self.node_ids),len(self.node_ids)))

    @lru_cache(maxsize=int(os.environ.get('EVCN_ROUTE_TREE_LRU','2048')))
    def _route_tree(self,origin):
        self._load_graph()
        times,previous=dijkstra(self.graph,directed=True,indices=origin,return_predecessors=True)
        lengths=np.full(len(times),np.inf);lengths[origin]=0.
        return times,lengths,previous

    def _length_to_target(self,origin,target):
        """Fill only the queried predecessor chain; preserve the same path sums."""
        times,lengths,previous=self._route_tree(int(origin))
        if not math.isfinite(float(times[target])):return float('inf')
        trail=[];cursor=int(target)
        while not math.isfinite(float(lengths[cursor])):
            parent=int(previous[cursor])
            if parent<0:raise ValueError('Reachable node lacks a directed predecessor')
            trail.append((parent,cursor));cursor=parent
        for parent,child in reversed(trail):lengths[child]=lengths[parent]+self.edge_length[(parent,child)]
        return float(lengths[target])

    @lru_cache(maxsize=8)
    def _routes_from_node(self,origin):
        # Compatibility for consumers that actually request a full vector.
        times,lengths,_=self._route_tree(origin)
        for target in np.flatnonzero(np.isfinite(times)):self._length_to_target(origin,int(target))
        return times,lengths

    def geometry_between_points(self,origin_x,origin_y,destination_x,destination_y):
        """Directed graph path plus explicit straight access connectors.

        Coordinates are WGS84 [longitude, latitude]. Connectors represent the
        model's nearest-road-node access assumption, not an observed road edge.
        """
        origin,origin_snap=self.nearest_road_node(origin_x,origin_y)
        target,target_snap=self.nearest_road_node(destination_x,destination_y)
        previous=self._predecessors(origin)
        if int(previous[target])<0 and int(target)!=int(origin):
            raise ValueError('No directed road route between the supplied coordinates')
        nodes=[target]
        while nodes[-1]!=origin:
            parent=int(previous[nodes[-1]])
            if parent<0:raise ValueError('Directed route predecessor is missing')
            nodes.append(parent)
        nodes.reverse()
        xy=[(float(origin_x),float(origin_y))]+[tuple(self.node_xy[n])for n in nodes]+[(float(destination_x),float(destination_y))]
        road_times=[float(self.edge_time[(a,b)])for a,b in zip(nodes[:-1],nodes[1:])]
        road_lengths=[self.edge_length[a,b]for a,b in zip(nodes[:-1],nodes[1:])]
        segment_lengths=[origin_snap/1000.]+road_lengths+[target_snap/1000.]
        segment_times=[origin_snap/1000./self.snap_speed_kmh]+road_times+[target_snap/1000./self.snap_speed_kmh]
        coordinates=[list(self.output_transformer.transform(x,y))for x,y in xy]
        return {'node_ids':[None]+[int(n)for n in nodes]+[None],
                'coordinates':coordinates,'coordinate_reference_system':'EPSG:4326',
                'segment_travel_time_h':segment_times,'segment_distance_km':segment_lengths,
                'connector_segments':[True]+[False]*len(road_times)+[True],
                'distance_km':sum(segment_lengths),'travel_time_h':sum(segment_times),
                'method':'directed_road_shortest_time_with_explicit_access_connectors'}
