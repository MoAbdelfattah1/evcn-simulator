"""Export the route actually used by a new simulation, with model-time weights."""
import hashlib,json,math
import networkx as nx
from pyproj import Transformer

class RouteRegistry:
    def __init__(self,graph,access=None):self.graph=graph;self.access=access;self.routes={};self.requests={}
    def register(self,route):
        payload=json.dumps(route,sort_keys=True,separators=(',',':'));key=hashlib.sha256(payload.encode()).hexdigest()[:24]
        self.routes.setdefault(key,{'route_id':key,**route});return key
    def between(self,origin_node,destination_node,origin_xy=None,destination_xy=None):
        key=(int(origin_node),int(destination_node),None if origin_xy is None else tuple(origin_xy),None if destination_xy is None else tuple(destination_xy))
        if key in self.requests:return self.requests[key]
        if self.access is not None:
            if origin_xy is None or destination_xy is None:raise ValueError('Berlin road movement requires actual activity/site coordinates')
            route=self.access.geometry_between_points(*origin_xy,*destination_xy)
        else:
            path=nx.shortest_path(self.graph,int(origin_node),int(destination_node),weight='free_flow_time_h')
            coords=[[float(self.graph.nodes[n]['x']),float(self.graph.nodes[n]['y'])]for n in path]
            times=[float(self.graph.edges[a,b]['free_flow_time_h'])for a,b in zip(path[:-1],path[1:])]
            lengths=[float(self.graph.edges[a,b]['length_km'])for a,b in zip(path[:-1],path[1:])]
            route={'node_ids':list(path),'coordinates':coords,'coordinate_reference_system':'RBTS_model_layout','segment_travel_time_h':times,'segment_distance_km':lengths,'connector_segments':[False]*len(times),'distance_km':sum(lengths),'travel_time_h':sum(times),'method':'directed_free_flow_shortest_time'}
        result=(self.register(route),route);self.requests[key]=result;return result
