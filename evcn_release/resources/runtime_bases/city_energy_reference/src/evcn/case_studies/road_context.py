"""Berlin-only road-access context; shared simulation rules stay in their modules."""
from functools import lru_cache
from evcn.config import resolve_path, project_root
from evcn.case_studies.exact_road import ExactRoadAccess

@lru_cache(maxsize=4)
def _access(sqlite,stations,links,policy):
    return ExactRoadAccess(resolve_path(sqlite,project_root()),resolve_path(stations,project_root()),resolve_path(links,project_root()),inventory_policy=policy)

def get_access(charging_cfg):
    c=charging_cfg.get("exact_road_access")
    return None if not c else _access(c["sqlite"],c["stations"],c["links"],c.get("inventory_policy","require_match"))

_STATIONS_CACHE={}

def select_site(charging_cfg, stop, agent, inventory_by_node, blocked=(),allowed=None,excluded_nodes=(), excluded_station_ids=()):
    access=get_access(charging_cfg)
    if access is None:return None
    x,y=stop.get("x"),stop.get("y")
    if x is None or y is None:raise ValueError("Exact Berlin charging search requires activity coordinates")
    # dev5: the inventory is built once per run (master._group_station_inventory_by_node) and only
    # read afterwards; the id->row mapping is cached per inventory object (row-count guarded).
    _c=_STATIONS_CACHE.get(id(inventory_by_node));_n=sum(len(r) for r in inventory_by_node.values())
    if _c is None or _c[0] is not inventory_by_node or _c[1]!=_n:
        _st={int(s["station_id"]):s for rows in inventory_by_node.values()for s in rows}
        _by_node={}
        for _sid,_s in _st.items():_by_node.setdefault(int(_s["node"]),set()).add(_sid)
        _c=(inventory_by_node,_n,_st,_by_node);_STATIONS_CACHE[id(inventory_by_node)]=_c
    stations=_c[2];_by_node=_c[3]
    radius=max(0.,(float(agent.current_soc_percent)/100.-.05)*float(agent.battery_capacity_kwh))/(float(agent.energy_consumption_kwh_100km)/100.)
    _excluded=set(excluded_station_ids)|set().union(*(_by_node.get(int(n),set()) for n in (excluded_nodes or())))
    # dev27-P4: a voluntary charging detour is capped (default 20 km); without it an outside-Berlin stop could send a car
    # up to 113 km into Berlin to charge. The empty-car fallback below still applies when the battery range is the limit.
    _cap=float((charging_cfg.get("exact_road_access") or {}).get("physical_access_max_km", 20.0))
    candidates=access.candidates(x,y,blocked_districts=blocked,allowed_districts=allowed,maximum_distance_km=min(radius,_cap),excluded_station_ids=_excluded)
    _tow=False
    # dev22-L4: the fallback applies whenever no charger is reachable on the battery (not only at radius 0): a car just
    # above the 5% margin (e.g. 5.5% -> 0.7 km radius) with no charger that close was still locked out and left empty.
    # Inside Berlin a car above ~10% always has a charger in range, so this only reaches near-empty cars.
    if (not candidates and radius<_cap and not stop.get("outside_berlin")
            and bool((charging_cfg.get("exact_road_access") or {}).get("depleted_tow_to_nearest_charger",True))):
        # dev16-L1: at or below the 5% search margin the reachable radius is 0, so the search above can never find a charger
        # again and the car was locked out of charging for the rest of the run. Inside the network the car is now towed to the
        # nearest available charger (same district filters); the access drive runs empty at once and the existing dev9
        # tow-to-charger path records the tow. Stops outside the network have no chargers and stay excluded.
        candidates=access.candidates(x,y,blocked_districts=blocked,allowed_districts=allowed,excluded_station_ids=_excluded,limit=1)
        _tow=bool(candidates)
    if not candidates:return None
    route=candidates[0];s=dict(stations[route.station_id]);s["_access_origin"]=[float(x),float(y)];s["_access_distance_km"]=route.distance_km;s["_access_time_h"]=route.travel_time_h
    if _tow:s["_depleted_tow_to_charger"]=True
    return s
