"""Physical position continuity between generated daily activity chains."""
from pyproj import Transformer


def route_point(route,fraction):
    remaining=sum(route['segment_travel_time_h'])*float(fraction)
    for idx,duration in enumerate(route['segment_travel_time_h']):
        if remaining<=duration+1e-12:
            part=0. if duration<=0. else max(0.,min(1.,remaining/duration))
            return [route['coordinates'][idx][j]+part*(route['coordinates'][idx+1][j]-route['coordinates'][idx][j])for j in [0,1]]
        remaining-=duration
    return list(route['coordinates'][-1])


def carry_position(local_position,movements,registry):
    """A depleted partial drive is an immobilised roadside position, not home."""
    position=None if local_position is None else dict(local_position)
    if not movements:return position,False
    last=movements[-1]
    if float(last.get('route_fraction_end',1.))>=1.-1e-9:return position,False
    route=registry.routes[str(last['route_id'])]
    x,y=route_point(route,last['route_fraction_end'])
    if registry.access is not None:
        x,y=Transformer.from_crs('EPSG:4326','EPSG:25832',always_xy=True).transform(x,y)
    return {'node':int(last['origin_node']),'district':int(last['origin_district']),
        'label':'immobilised_roadside','x':x,'y':y,'position_basis':'executed_partial_route',
        'routing_node_role':'last departure node reference; coordinates specify actual roadside position',
        'partial_route_id':last['route_id'],'partial_route_fraction':last['route_fraction_end']},True


def is_physically_home(position,agent):
    if position is None or position.get('label')!='H' or int(position['node'])!=int(agent.home_node):return False
    hx,hy=getattr(agent,'home_x',None),getattr(agent,'home_y',None)
    if hx is not None and hy is not None:
        return position.get('x') is not None and position.get('y') is not None and abs(float(position['x'])-float(hx))<1e-5 and abs(float(position['y'])-float(hy))<1e-5
    return True
