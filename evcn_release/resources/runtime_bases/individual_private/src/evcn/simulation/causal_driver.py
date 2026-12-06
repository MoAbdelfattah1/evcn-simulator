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
from evcn.simulation import outage_response

class DayReservations(MutableMapping):
    """A driver's relative-day view over one absolute-time station ledger."""
    def __init__(self,source,day):self.source=source;self.offset=(day-1)*24.
    def __getitem__(self,key):return [(a-self.offset,b-self.offset)for a,b in self.source[key]]
    def __setitem__(self,key,value):self.source[key]=[(a+self.offset,b+self.offset)for a,b in value]
    def __delitem__(self,key):del self.source[key]
    def __iter__(self):return iter(self.source)
    def __len__(self):return len(self.source)

class AgentDayStore:
    """LAB-C: finished agent-day results on disk, per generation day (replaces the in-memory by_day lists). The movement export
    rows are built here exactly as the former export loop built them, with their by-day position as the sort tie-breaker."""
    def __init__(self,root,runtime,num_days):
        from evcn.simulation.spill import SpillLog
        import os,math
        self.root=Path(root);os.makedirs(self.root,exist_ok=True);self.runtime=runtime;self.counts={};self.results={};self.move_export={}
        self._SpillLog=SpillLog;self._floor=math.floor
    def add(self,day,result):
        k=self.counts.get(day,0);self.counts[day]=k+1
        events=result.pop('movement_events')
        self.runtime.spill_agent_day_movements(events)
        for j,event in enumerate(events):
            row=dict(event);row['absolute_start_h']=(day-1)*24.+float(row['start_time_h']);row['absolute_end_h']=(day-1)*24.+float(row['end_time_h'])
            b=int(self._floor(row['absolute_start_h']/24.))
            if b not in self.move_export:self.move_export[b]=self._SpillLog(self.root/f'moves_export_b{b:04d}.pkl')
            self.move_export[b].append(((row['absolute_start_h'],int(row['agent_id']),row['absolute_end_h'],day,k,j),row))
        if day not in self.results:self.results[day]=self._SpillLog(self.root/f'results_day{day:03d}.pkl',chunk=128)
        self.results[day].append(result)
    def pop(self,day,default=None):
        log=self.results.pop(day,None)
        return list(log) if log is not None else ([] if default is None else default)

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
    if (config.get('observability') or {}).get('emit_agent_timestep_states',False):raise ValueError('LAB-C spill mode does not support emit_agent_timestep_states')
    store=AgentDayStore(Path(results_root)/'_lab_spill',runtime,num_days)  # LAB-C: finished agent-days go to disk
    runtime.enable_spill(str(Path(results_root)/'_lab_spill'),agents,num_days)
    _stream_routes=bool((config.get('observability') or {}).get('stream_routes',False))  
    registry=RouteRegistry(graph,get_access(config['charging_parameters']),stream_path=(Path(results_root)/'routes.jsonl.partial') if _stream_routes else None)
    config['_route_registry']=registry
    config['_causal_enabled']=True;config['_causal_runtime']=runtime
    def sequence(agent):
        physical_position=None;immobilised=False
        response_gate=outage_response.agent_gate(config,agent,seed)  # None under the published uniform model
        for day,day_type in enumerate(day_types,1):
            yield WaitUntil((day-1)*24.)
            local=dict(config);local['_current_day']=day;local['_causal_day_start_h']=max(0.,runtime.now-(day-1)*24.);local['_causal_horizon_h']=until_h
            if response_gate is not None:local['_outage_response']=response_gate
            if runtime.now>=until_h-1e-9:break
            if physical_position is not None:local['_causal_position']=dict(physical_position)
            local['_causal_immobilised']=immobilised
            rng=np.random.default_rng(seed+day*1_000_003+int(agent.agent_id))
            result=yield from process_agent_day_steps(agent=agent,day=day,day_type=day_type,graph=graph,distance_lookup=distance_lookup,travel_time_lookup=graph.graph['travel_time_lookup'],station_inventory_by_node=station_inventory_by_node,node_queue_view=node_queue_view,station_queues=station_queues,station_end_times=DayReservations(station_end_times,day),scenario_config=local,rng=rng)
            _k=(int(agent.agent_id),day)  # LAB-A: references, not copies; finished keys and dead lists released
            result['movement_events']=runtime.movements_by_agent_day.pop(_k,[]);runtime.service_segments_by_agent_day.pop(_k,None)
            result.pop('state_segments',None);result.pop('parking_events',None)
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
            store.add(day,result);runtime.completed_agent_days+=1  # LAB-C
        return int(agent.agent_id)
    for agent in agents:runtime.add(sequence(agent))
    kernel_start=time.monotonic()
    from evcn.charging.station_selection import static_station_path_graph
    with static_station_path_graph(graph):
        runtime.run()
    kernel_wall_seconds=time.monotonic()-kernel_start
    runtime.progress_path.write_text(json.dumps({'phase':'observation_export','integrated_until_absolute_h':until_h,'kernel_wall_seconds':kernel_wall_seconds,'completed_agent_days':runtime.completed_agent_days},indent=2)+'\n')
    root=Path(results_root)
    from evcn.simulation.spill import write_csv_like_pandas,DayBuckets,SpillLog  # LAB-C: streamed exports, byte-identical
    import math as _m
    for _key,_events in list(runtime.movements_by_agent_day.items()):  # movements of agent-days that never returned
        if _events:runtime.spill_agent_day_movements(_events)
    runtime.movements_by_agent_day.clear()
    write_csv_like_pandas(runtime.iter_requests,root/'charging_requests.csv')
    pd.DataFrame(grid.records).to_csv(root/'grid_control_timeline.csv',index=False,float_format='%.9f')
    if hasattr(grid,'interval_observations'):
        (root/'grid_interval_observations.jsonl').write_text(''.join(json.dumps(row,separators=(',',':'))+'\n'for row in grid.interval_observations))
    write_csv_like_pandas(lambda:iter(runtime.decisions),root/'driver_decision_timeline.csv')
    def sorted_moves():  # = movements.sort(key=(absolute_start_h, agent_id, absolute_end_h)) over the by-day order (stable)
        for b in sorted(store.move_export):
            for _,row in sorted(store.move_export[b],key=lambda x:x[0]):yield row
    if getattr(registry,'stream_path',None):registry.finish_stream(root/'routes.jsonl')  # already written in export order
    else:(root/'routes.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in registry.routes.values()))
    write_csv_like_pandas(sorted_moves,root/'movement_events.csv')
    sp=store.root;gsize=1000;ngroups=len(runtime._seg_group);grp=runtime._agent_group
    move_group=[SpillLog(sp/f'moves_g{g:03d}.pkl')for g in range(ngroups)];req_group=[SpillLog(sp/f'requests_g{g:03d}.pkl')for g in range(ngroups)]
    for row in sorted_moves():
        g=grp.get(int(row['agent_id']))
        if g is not None:move_group[g].append(row)
    for r in runtime.iter_requests():
        g=grp.get(int(r['agent_id']))
        if g is not None:req_group[g].append(r)
    nseg=len(runtime.service_segments);xs=np.full(nseg,np.nan);ys=np.full(nseg,np.nan);crs_code=np.full(nseg,-1,dtype=np.int16);crs_names=[]
    act_log=SpillLog(sp/'stationary.pkl');act_days=DayBuckets(sp,'stationary',num_days)
    for g in range(ngroups):  # export_position_intervals is per agent; groups are contiguous slices of the agent order
        agents_g=agents[g*gsize:(g+1)*gsize];pairs=list(runtime._seg_group[g]);svcs_g=[r for _,r in pairs]
        st=export_position_intervals(agents_g,list(move_group[g]),svcs_g,list(req_group[g]),registry,until_h,initial_positions=runtime.initial_positions)
        for (seq,_),r in zip(pairs,svcs_g):
            if 'coordinate_reference_system' in r:
                xs[seq]=r['x'];ys[seq]=r['y'];c=r['coordinate_reference_system']
                if c not in crs_names:crs_names.append(c)
                crs_code[seq]=crs_names.index(c)
        for row in st:act_log.append(row);act_days.add(row,row['absolute_start_h'],row['absolute_end_h'])
        del pairs,svcs_g,st
    runtime.day_stationary=act_days.day
    write_csv_like_pandas(lambda:iter(runtime.battery_adjustments),root/'battery_adjustments.csv')
    pd.DataFrame(runtime.recovery_events,columns=['agent_id','day_ended','absolute_time_h','from_label','from_node','from_district','from_x','from_y','to_label','to_node','to_district','to_x','to_y','soc_percent','reason','energy_credited_kwh']).to_csv(root/'vehicle_recoveries.csv',index=False,float_format='%.9f')
    write_csv_like_pandas(lambda:iter(act_log),root/'activity_intervals.csv')
    def segs_xy():  # the service rows as export_position_intervals left them (x, y, coordinate_reference_system added)
        for seq,row in enumerate(runtime.service_segments):
            if crs_code[seq]>=0:row.update(x=float(xs[seq]),y=float(ys[seq]),coordinate_reference_system=crs_names[crs_code[seq]])
            yield row
    seg_days=DayBuckets(sp,'segments_xy',num_days)
    for row in segs_xy():seg_days.add(row,row['absolute_start_h'],row['absolute_end_h'])
    runtime.day_services=seg_days.day
    write_csv_like_pandas(segs_xy,root/'charging_service_segments.csv')
    manifest={'runtime':'chronological_events_v1','grid_coupling':coupling,'kernel_wall_seconds':kernel_wall_seconds,'requested_days':num_days,'agents':len(agents),'recorded_agent_count':len(agents),'recording_sampling':'all modelled agents; no additional export sampling','completed_agent_days':{str(d):n for d,n in store.counts.items()},'energy_credited_kwh':runtime.energy_credited_kwh,'vehicle_recoveries':len(runtime.recovery_events),'recovery_process':'dev9: battery-depleted vehicles towed to their destination or chosen charger when they run empty (movement reason recovery_tow); dev7 day-boundary recovery to home kept as backstop; no energy credited','service_segments':len(runtime.service_segments),'grid_solves':grid.solver_calls,'scenario_grid_solves':sum('solve'in r['event']for r in grid.records),'cross_midnight':'one absolute-time active-session ledger; no future pre-credit','random_stream':'seed + day*1000003 + agent_id','idle_depletion_timing':'configured rate times actual non-driving, non-charging chain time; energy debit lumped at generation-chain end','production_status':'completed kernel; final output and independent validation status are separate gates'}
    (root/'causal_execution_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return store,grid,runtime
