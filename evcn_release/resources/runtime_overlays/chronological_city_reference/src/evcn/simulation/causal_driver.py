"""Connect unchanged driver policy continuations to the chronological kernel."""
from collections import defaultdict
from collections.abc import MutableMapping
from copy import copy
import json,time
from pathlib import Path
import numpy as np
import pandas as pd
from evcn.simulation.agent_day import process_agent_day_steps
from evcn.simulation.causal_events import WaitUntil
from evcn.simulation.causal_grid import CausalGrid
from evcn.simulation.interval_causal_grid import IntervalCausalGrid
from evcn.simulation.causal_runtime import CausalRuntime
from evcn.simulation.movement_routes import RouteRegistry
from evcn.case_studies.road_context import get_access
from evcn.simulation.causal_observation import export_position_intervals
from evcn.simulation.causal_positions import carry_position

class DayReservations(MutableMapping):
    """A driver's relative-day view over one absolute-time station ledger."""
    def __init__(self,source,day):self.source=source;self.offset=(day-1)*24.
    def __getitem__(self,key):return [(a-self.offset,b-self.offset)for a,b in self.source[key]]
    def __setitem__(self,key,value):self.source[key]=[(a+self.offset,b+self.offset)for a,b in value]
    def __delitem__(self,key):del self.source[key]
    def __iter__(self):return iter(self.source)
    def __len__(self):return len(self.source)

def run_causal_drivers(*,agents,day_types,config,graph,distance_lookup,station_inventory,station_inventory_by_node,station_queues,station_end_times,node_queue_view,base_profile,solve,seed,power_load_weight,results_root):
    """Execute driver activity and charging events on the shared chronological clock.

    Couple charging demand to the selected event-based or interval-average grid
    process, carrying vehicle SoC and runtime resource states across simulation
    days. Export the resulting driver, station and grid records to results_root.
    """
    if config.get('mcs',{}).get('reset_soc_each_day',False):
        raise ValueError('Chronological execution does not permit unaccounted daily SoC reset; use an explicit physical charging or battery-adjustment process')
    num_days=len(day_types);until_h=num_days*24.
    coupling=config['simulation'].get('grid_coupling','event')
    if coupling not in {'event','interval_average'}:raise ValueError('grid_coupling must be event or interval_average')
    grid_class=IntervalCausalGrid if coupling=='interval_average' else CausalGrid
    grid=grid_class(config,base_profile,solve,power_load_weight=power_load_weight)
    config['execution_semantics']['grid_coupling']=coupling
    runtime=CausalRuntime(station_ports={int(r.station_id):int(r.num_chargers)for r in station_inventory.itertuples()},grid=grid,until_h=until_h,station_end_times=station_end_times,station_queues=station_queues,node_queue_view=node_queue_view,station_inventory_by_node=station_inventory_by_node)
    runtime.progress_path=Path(results_root)/'run_progress.json'
    runtime.initial_soc={int(a.agent_id):float(a.current_soc_percent)for a in agents}
    by_day=defaultdict(list)
    registry=RouteRegistry(graph,get_access(config['charging_parameters']))
    config['_route_registry']=registry
    config['_causal_enabled']=True;config['_causal_runtime']=runtime
    def sequence(agent):
        physical_position=None;immobilised=False
        for day,day_type in enumerate(day_types,1):
            yield WaitUntil((day-1)*24.)
            local=dict(config);local['_current_day']=day;local['_causal_day_start_h']=max(0.,runtime.now-(day-1)*24.);local['_causal_horizon_h']=until_h
            if runtime.now>=until_h-1e-9:break
            if physical_position is not None:local['_causal_position']=dict(physical_position)
            local['_causal_immobilised']=immobilised
            rng=np.random.default_rng(seed+day*1_000_003+int(agent.agent_id))
            result=yield from process_agent_day_steps(agent=agent,day=day,day_type=day_type,graph=graph,distance_lookup=distance_lookup,travel_time_lookup=graph.graph['travel_time_lookup'],station_inventory_by_node=station_inventory_by_node,node_queue_view=node_queue_view,station_queues=station_queues,station_end_times=DayReservations(station_end_times,day),scenario_config=local,rng=rng)
            result['movement_events']=[dict(m)for m in runtime.movements_by_agent_day[(int(agent.agent_id),day)]]
            physical_position,newly_immobilised=carry_position(local.get('_causal_position'),result['movement_events'],registry)
            immobilised=immobilised or newly_immobilised
            # dev7 recovery process (fixes the permanent-immobilisation defect): a vehicle that ended
            # its generation day battery-depleted at the roadside is recovered to its home position
            # at the day boundary (an explicit, recorded tow; no battery energy is credited). The
            # next day then applies the ordinary overnight-home-charging rule, exactly as the
            # legacy daily engine did implicitly by starting every day at home.
            if immobilised and day<len(day_types):
                home={'label':'H','node':int(agent.home_node),'district':int(agent.home_district),'x':getattr(agent,'home_x',None),'y':getattr(agent,'home_y',None),'departure_time_h':None,'arrival_time_h':None,'source':'recovery_to_home_at_day_boundary'}
                runtime.recovery_events.append({'agent_id':int(agent.agent_id),'day_ended':int(day),'absolute_time_h':float(day*24.),'from_label':(physical_position or {}).get('label'),'from_node':(physical_position or {}).get('node'),'from_district':(physical_position or {}).get('district'),'from_x':(physical_position or {}).get('x'),'from_y':(physical_position or {}).get('y'),'to_label':'H','to_node':home['node'],'to_district':home['district'],'to_x':home['x'],'to_y':home['y'],'soc_percent':float(agent.current_soc_percent),'reason':'battery_depleted_roadside_recovered_to_home','energy_credited_kwh':0.0})
                physical_position=home;immobilised=False
                result['trace']['recovered_to_home_at_day_end']=1
            result['trace']['end_position_json']=json.dumps(physical_position,separators=(',',':'))
            result['trace']['immobilised_at_end']=immobilised
            result['trace']['state_end_absolute_h']=float(runtime.now)
            result['trace']['state_start_absolute_h']=(day-1)*24.+local['_causal_day_start_h']
            result['trace']['distance_km']=sum(float(m['distance_km'])for m in result['movement_events'] if m.get('reason')!='recovery_tow')  # tows are not driving
            result['trace']['driving_energy_kwh']=sum(float(m['energy_kwh'])for m in result['movement_events'])
            by_day[day].append(result);runtime.completed_agent_days+=1
        return int(agent.agent_id)
    for agent in agents:runtime.add(sequence(agent))
    kernel_start=time.monotonic()
    from evcn.charging.station_selection import static_station_path_graph
    with static_station_path_graph(graph):
        runtime.run()
    kernel_wall_seconds=time.monotonic()-kernel_start
    runtime.progress_path.write_text(json.dumps({'phase':'observation_export','integrated_until_absolute_h':until_h,'kernel_wall_seconds':kernel_wall_seconds,'completed_agent_days':runtime.completed_agent_days},indent=2)+'\n')
    root=Path(results_root)
    pd.DataFrame(list(runtime.requests.values())).to_csv(root/'charging_requests.csv',index=False,float_format='%.9f')
    pd.DataFrame(grid.records).to_csv(root/'grid_control_timeline.csv',index=False,float_format='%.9f')
    if hasattr(grid,'interval_observations'):
        (root/'grid_interval_observations.jsonl').write_text(''.join(json.dumps(row,separators=(',',':'))+'\n'for row in grid.interval_observations))
    pd.DataFrame(runtime.decisions).to_csv(root/'driver_decision_timeline.csv',index=False,float_format='%.9f')
    movements=[];stationary=[]
    for day,results in sorted(by_day.items()):
        for result in results:
            for event in result['movement_events']:
                row=dict(event);row['absolute_start_h']=(day-1)*24.+float(row['start_time_h']);row['absolute_end_h']=(day-1)*24.+float(row['end_time_h']);movements.append(row)
            for event in result.get('state_segments',[]):
                if event['state']=='driving':continue
                stationary.append({'agent_id':result['trace']['agent_id'],'day':day,**event,'absolute_start_h':(day-1)*24.+event['start_time_h'],'absolute_end_h':(day-1)*24.+event['end_time_h']})
    movements.sort(key=lambda m:(m['absolute_start_h'],int(m['agent_id']),m['absolute_end_h']))
    (root/'routes.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in registry.routes.values()))
    pd.DataFrame(movements).to_csv(root/'movement_events.csv',index=False,float_format='%.9f')
    stationary=export_position_intervals(agents,movements,runtime.service_segments,list(runtime.requests.values()),registry,until_h,initial_positions=runtime.initial_positions)
    runtime.stationary_intervals=stationary
    pd.DataFrame(runtime.battery_adjustments).to_csv(root/'battery_adjustments.csv',index=False,float_format='%.9f')
    pd.DataFrame(runtime.recovery_events,columns=['agent_id','day_ended','absolute_time_h','from_label','from_node','from_district','from_x','from_y','to_label','to_node','to_district','to_x','to_y','soc_percent','reason','energy_credited_kwh']).to_csv(root/'vehicle_recoveries.csv',index=False,float_format='%.9f')
    pd.DataFrame(stationary).to_csv(root/'activity_intervals.csv',index=False,float_format='%.9f')
    pd.DataFrame(runtime.service_segments).to_csv(root/'charging_service_segments.csv',index=False,float_format='%.9f')
    manifest={'runtime':'chronological_events_v1','grid_coupling':coupling,'kernel_wall_seconds':kernel_wall_seconds,'requested_days':num_days,'agents':len(agents),'recorded_agent_count':len(agents),'recording_sampling':'all modelled agents; no additional export sampling','completed_agent_days':{str(d):len(v)for d,v in by_day.items()},'energy_credited_kwh':runtime.energy_credited_kwh,'vehicle_recoveries':len(runtime.recovery_events),'recovery_process':'dev9: battery-depleted vehicles towed to their destination or chosen charger when they run empty (movement reason recovery_tow); dev7 day-boundary recovery to home kept as backstop; no energy credited','service_segments':len(runtime.service_segments),'grid_solves':grid.solver_calls,'scenario_grid_solves':sum('solve'in r['event']for r in grid.records),'cross_midnight':'one absolute-time active-session ledger; no future pre-credit','random_stream':'seed + day*1000003 + agent_id','idle_depletion_timing':'configured rate times actual non-driving, non-charging chain time; energy debit lumped at generation-chain end','production_status':'completed kernel; final output and independent validation status are separate gates'}
    (root/'causal_execution_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return by_day,grid,runtime
