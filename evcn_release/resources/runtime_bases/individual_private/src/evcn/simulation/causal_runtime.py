"""Chronological driver/queue/charging kernel; no pre-credit of future energy.

Generators retain each driver's existing policy state. All actors at one time
are advanced before solving the common electrical state. The integrator then
credits only the interval that actually elapses under that solved state.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field
import heapq
import math
import json,time,os
from evcn.simulation.causal_events import WaitUntil, ChargeRequest, DriveRequest

EPS=1e-9

@dataclass
class Session:
    token: int
    program: object
    request: ChargeRequest
    energy: float = 0.
    start_h: float | None = None
    last_credit_h: float | None = None
    segments: list = field(default_factory=list)

class _MovementOrder:
    """LAB-C: stands in for the former runtime.movements list. append(event) records the event's position in that list;
    the event itself is written to disk when its agent-day ends (spill_agent_day_movements)."""
    def __init__(self,runtime):self.runtime=runtime
    def append(self,event):
        rt=self.runtime;rt._move_seq[id(event)]=rt._n_moves;rt._n_moves+=1
    def __len__(self):return self.runtime._n_moves

class CausalRuntime:
    def enable_spill(self,root,agents,num_days,group_size=1000):  # LAB-C: finished records go to disk (see spill.py)
        from evcn.simulation.spill import SpillLog,DayBuckets
        import os
        self._spill_root=root;os.makedirs(root,exist_ok=True)
        self._agent_order=[int(a.agent_id)for a in agents]
        self._agent_group={aid:i//group_size for i,aid in enumerate(self._agent_order)}
        ngroups=max(self._agent_group.values(),default=0)+1
        self.service_segments=SpillLog(os.path.join(root,'segments.pkl'))
        self._seg_group=[SpillLog(os.path.join(root,f'segments_g{g:03d}.pkl'))for g in range(ngroups)]
        self.decisions=SpillLog(os.path.join(root,'decisions.pkl'))
        self.battery_adjustments=SpillLog(os.path.join(root,'battery_adjustments.pkl'))
        self._req_logs={};self._req_range=20000
        self.movement_days=DayBuckets(root,'movements_runtime',num_days)
        self.movements=_MovementOrder(self)  # the former in-memory list; append() now only records the event's position
        self._move_seq={}
        self._num_days=num_days
    def _spill_request(self,token):
        from evcn.simulation.spill import SpillLog
        import os
        b=token//self._req_range
        if b not in self._req_logs:self._req_logs[b]=SpillLog(os.path.join(self._spill_root,f'requests_r{b:05d}.pkl'))
        self._req_logs[b].append((token,self.requests.pop(token)))
    def iter_requests(self):
        """All requests in token order (= the insertion order of the former runtime.requests dict)."""
        for token in list(self.requests):self._spill_request(token)
        for b in sorted(self._req_logs):
            for _,r in sorted(self._req_logs[b],key=lambda x:x[0]):yield r
    def spill_agent_day_movements(self,events):
        for e in events:
            seq=self._move_seq.pop(id(e))
            self.movement_days.add(e,e['absolute_start_h'],e['absolute_end_h'],payload=(seq,e))
    def day_movements(self,day):
        return [e for _,e in sorted(self.movement_days.day(day),key=lambda x:x[0])]

    def __init__(self, *, station_ports, grid, until_h, station_end_times=None, station_queues=None, node_queue_view=None, station_inventory_by_node=None):
        self.station_ports={int(k):int(v) for k,v in station_ports.items()}
        self.grid=grid;self.until_h=float(until_h);self.now=0.
        self.heap=[];self.sequence=0;self.active={};self.waiting=[];self.driving={};self.requests={}
        # These auxiliary indexes never allocate driver/request sequence IDs.
        # Ready events are restored to the original dictionary insertion order.
        self._drive_ends=[];self._service_ends=[];self._parking_ends=[]
        self._active_order={};self._admission_sequence=0;self._deferred_due=set();self._deferred_drives=set()
        self._active_by_district=defaultdict(dict);self._charging_by_agent=defaultdict(int)
        self._waiting_changed=True;self._waiting_order=[]
        self._n_moves=0;self._n_requests=0;self._spill_root=None  # LAB-C: disk mode is off unless enable_spill() is called
        self.results=[];self.control_events=[];self.service_segments=[];self.decisions=[];self.movements=[]
        self.movements_by_agent_day=defaultdict(list);self.service_segments_by_agent_day=defaultdict(list)
        self.station_end_times=station_end_times if station_end_times is not None else {}
        self.station_queues=station_queues or {};self.node_queue_view=node_queue_view or {}
        self.inventory_by_node=station_inventory_by_node or {}
        self.blocked=set();self.last_grid=None;self.energy_credited_kwh=0.
        self.battery_adjustments=[];self.initial_soc={};self.initial_positions={};self.recovery_events=[]
        self._dirty_stations=set();self._active_by_station=defaultdict(dict);self._waiting_by_station=defaultdict(int)
        self._district_loads=defaultdict(float)
        self._station_nodes={int(s['station_id']):int(node)for node,stations in self.inventory_by_node.items()for s in stations}
        self.progress_path=None;self.wall_start=time.monotonic();self.completed_agent_days=0
        self._policy_day=0;self._policy_day_counts=defaultdict(int);self._policy_node_counts=defaultdict(int)
        self._policy_duration_sums=defaultdict(float);self._policy_duration_counts=defaultdict(int)
        for queue in self.station_queues.values():queue._causal_managed=True


    def add(self, program, start_h=0., value=None):
        self.sequence+=1;heapq.heappush(self.heap,(float(start_h),self.sequence,program,value))

    def _advance(self, program, value):
        try: command=program.send(value)
        except StopIteration as result:
            self.results.append(result.value);return
        if isinstance(command,WaitUntil):
            self.add(program,max(self.now,float(command.time_h)))
        elif isinstance(command,DriveRequest):
            if command.start_h>self.now+EPS:raise ValueError('Driving starts only at the present event time')
            if command.end_h<self.now-EPS:raise ValueError(f'Driving cannot finish in the past: agent={command.agent.agent_id}, now={self.now}, start={command.start_h}, end={command.end_h}, reason={command.event.get("reason")}')
            if self._charging_by_agent.get(id(command.agent),0):raise ValueError('An agent cannot drive while charging')
            self.sequence+=1
            available=max(0.,float(command.agent.current_soc_percent)*command.agent.battery_capacity_kwh/100.)
            fraction=min(1.,available/max(command.energy_kwh,EPS))
            end=command.start_h+(command.end_h-command.start_h)*fraction
            self.driving[self.sequence]={'program':program,'request':command,'energy':0.,'last_credit_h':self.now,'end':end,'reason':'arrival' if fraction>=1.-EPS else 'battery_depleted'}
            heapq.heappush(self._drive_ends,(end,self.sequence))
            if end<=self.now+EPS or self.now>=self.until_h-EPS:self._finish_drive(self.sequence,'simulation_horizon' if self.now>=self.until_h-EPS else ('arrival' if fraction>=1.-EPS else 'battery_depleted'))  
        elif isinstance(command,ChargeRequest):
            if command.arrival_h>self.now+EPS:
                raise ValueError('Driver must reach the charging site before requesting service')
            if command.power_kw<=0 or not 0<command.efficiency<=1:
                raise ValueError('Charging power/efficiency must be physically valid')
            if command.energy_needed_kwh<0 or command.deadline_h<self.now-EPS:
                raise ValueError('Invalid charging energy/deadline')
            self.sequence+=1
            self.waiting.append(Session(self.sequence,program,command));self._waiting_changed=True
            if command.station_id is not None:
                self._waiting_by_station[command.station_id]+=1;self._dirty_stations.add(command.station_id)
            self._n_requests+=1  # LAB-C
            self.requests[self.sequence]={'request_id':f'request_{self.sequence:09d}',
                'agent_id':int(command.agent.agent_id),'generation_day':int(command.day),
                'absolute_request_h':self.now,'station_id':command.station_id,'node_id':command.node_id,
                'district_id':command.district_id,'location_kind':command.location_kind,'layer':command.layer,
                'requested_energy_kwh':command.energy_needed_kwh,'grid_power_kw':command.power_kw,
                'efficiency':command.efficiency,'parking_deadline_h':command.deadline_h,
                'queue_wait_max_h':command.queue_wait_max_h,
                'planned_service_duration_h':command.energy_needed_kwh/(command.power_kw*command.efficiency),
                'parking_limited_service_duration_h':min(command.energy_needed_kwh/(command.power_kw*command.efficiency),max(0.,command.deadline_h-self.now)),
                'num_chargers_at_station':self.station_ports.get(command.station_id,1)}
            self._record_policy_request(command,self.requests[self.sequence])
            if self.now>=self.until_h-EPS:self._finish(self.waiting[-1],'simulation_horizon')
            elif command.energy_needed_kwh<=EPS:self._finish(self.waiting[-1],'target_reached')
            self.decisions.append({'time_h':self.now,'agent_id':int(command.agent.agent_id),'kind':'charging_request','district_id':command.district_id,'station_id':command.station_id,'soc_percent':float(command.agent.current_soc_percent),'requested_energy_kwh':command.energy_needed_kwh})
        else: raise TypeError(f'Unknown driver command: {command!r}')

    def _roll_policy_day(self):
        day=int(math.floor((self.now+EPS)/24.))
        if day==self._policy_day:return
        for sid in self._policy_day_counts:
            self.station_queues[sid].arrival_times_h.clear()
            self.station_queues[sid].arrival_rate_per_h=0.
        self._policy_day_counts.clear();self._policy_node_counts.clear();self._policy_day=day
        for queue in self.node_queue_view.values():queue.arrival_rate_per_h=0.

    def _record_policy_request(self,request,record):
        # Arrival and prospective uninterrupted service demand are known now;
        # eventual interruption/delivery never updates these policy estimates.
        sid=request.station_id
        if request.location_kind!='public' or sid not in self.station_queues:return
        self._roll_policy_day();queue=self.station_queues[sid];node=self._station_nodes.get(sid)
        queue.arrival_times_h.append(self.now-24.*self._policy_day)
        self._policy_day_counts[sid]+=1
        if node is not None:self._policy_node_counts[node]+=1
        duration=float(record['parking_limited_service_duration_h'])
        if duration>EPS:
            old_rate=queue.service_rate_per_h
            self._policy_duration_sums[sid]+=duration;self._policy_duration_counts[sid]+=1
            queue.service_durations_h.append(duration)
            queue.service_rate_per_h=self._policy_duration_counts[sid]/self._policy_duration_sums[sid]
            if node in self.node_queue_view:
                node_queue=self.node_queue_view[node]
                node_queue.service_rate_per_h+=(queue.service_rate_per_h-old_rate)*queue.num_chargers/node_queue.num_chargers

    def refresh_policy_queues(self):
        self._roll_policy_day();self._publish_queues()
        elapsed=max(.5,self.now-24.*self._policy_day)
        for sid,count in self._policy_day_counts.items():self.station_queues[sid].arrival_rate_per_h=count/elapsed
        for node,count in self._policy_node_counts.items():
            if node in self.node_queue_view:self.node_queue_view[node].arrival_rate_per_h=count/elapsed

    def _finish_drive(self,token,reason=None):
        d=self.driving.pop(token);self._deferred_drives.discard(token);self._credit_drive(d,self.now);r=d['request'];reason=reason or d['reason']
        fraction=(1. if r.end_h-r.start_h<=EPS else min(1.,max(0.,self.now-r.start_h)/(r.end_h-r.start_h)))
        event=dict(r.event)
        event.update(start_time_h=r.start_h-(r.day-1)*24.,end_time_h=self.now-(r.day-1)*24.,
            absolute_start_h=r.start_h,absolute_end_h=self.now,energy_kwh=d['energy'],
            distance_km=float(event.get('distance_km',0.))*fraction,
            travel_time_h=max(0.,self.now-r.start_h),route_fraction_end=fraction,
            planned_arrival_absolute_h=r.end_h,movement_outcome=reason,
            soc_end_percent=float(r.agent.current_soc_percent))
        if self.now>r.start_h+EPS:
            self.movements.append(event)  # LAB-C: records the position only (see _MovementOrder)
            self.movements_by_agent_day[(int(r.agent.agent_id),int(r.day))].append(event)
        self.add(d['program'],self.now,{'energy_kwh':d['energy'],'fraction':fraction,
            'end_h':self.now,'outcome':reason,'event':event})

    def _finish(self, session, reason):
        if session.start_h is not None:self._credit_session(session,self.now)
        was_active=self.active.pop(session.token,None)
        r=session.request
        if was_active is not None:
            self._active_order.pop(session.token,None)
            self._active_by_district[r.district_id].pop(session.token,None)
            self._charging_by_agent[id(r.agent)]-=1
            if not self._charging_by_agent[id(r.agent)]:self._charging_by_agent.pop(id(r.agent))
            self._district_loads[r.district_id]-=r.power_kw/1000.
            if abs(self._district_loads[r.district_id])<1e-12:self._district_loads.pop(r.district_id,None)
            if r.station_id is not None:self._active_by_station[r.station_id].pop(session.token,None)
        if session in self.waiting:
            self.waiting.remove(session);self._waiting_changed=True
            if r.station_id is not None:self._waiting_by_station[r.station_id]-=1
        if r.station_id is not None:self._dirty_stations.add(r.station_id)
        r=session.request
        start=self.now if session.start_h is None else session.start_h
        result={'energy_kwh':session.energy,'start_h':start,'end_h':self.now,
                'queue_wait_h':max(0.,start-r.arrival_h),'interruption_reason':reason,
                'unserved_energy_kwh':max(0.,r.energy_needed_kwh-session.energy),
                'segments':list(session.segments),'request_id':self.requests.get(session.token,{}).get('request_id'),
                'planned_service_duration_h':r.energy_needed_kwh/(r.power_kw*r.efficiency)}
        self.requests.get(session.token,{}).update(actual_service_start_h=start,actual_end_h=self.now,delivered_energy_kwh=session.energy,unserved_energy_kwh=result['unserved_energy_kwh'],outcome=reason)
        if self._spill_root is not None and session.token in self.requests:self._spill_request(session.token)  # LAB-C
        self.decisions.append({'time_h':self.now,'agent_id':int(r.agent.agent_id),'kind':'charging_finished','district_id':r.district_id,'station_id':r.station_id,'soc_percent':float(r.agent.current_soc_percent),'delivered_energy_kwh':session.energy,'reason':reason})
        self.add(session.program,self.now,result)

    def _admit(self):
        if self._waiting_changed:
            self._waiting_order=sorted(self.waiting,key=lambda s:(s.request.arrival_h,s.token))
            self._waiting_changed=False
        for s in self._waiting_order:
            r=s.request
            if r.district_id in self.blocked:
                self._finish(s,self.grid.block_reason(r.district_id));continue
            if r.deadline_h<=self.now+EPS:
                self._finish(s,'parking_deadline');continue
            if r.queue_wait_max_h is not None and self.now>r.arrival_h+r.queue_wait_max_h+EPS:
                self._finish(s,'queue_timeout');continue
            sid=r.station_id
            if sid is None or len(self._active_by_station.get(sid,{}))<self.station_ports[sid]:
                self.waiting.remove(s);self._waiting_changed=True
                self.active[s.token]=s;s.start_h=self.now;s.last_credit_h=self.now
                self._admission_sequence+=1;self._active_order[s.token]=self._admission_sequence
                self._active_by_district[r.district_id][s.token]=s
                self._charging_by_agent[id(r.agent)]+=1
                completion=float(s.start_h)+r.energy_needed_kwh/(r.power_kw*r.efficiency)
                heapq.heappush(self._service_ends,(completion,s.token))
                heapq.heappush(self._parking_ends,(r.deadline_h,s.token))
                self._district_loads[r.district_id]+=r.power_kw/1000.
                if sid is not None:
                    self._waiting_by_station[sid]-=1
                    self._active_by_station[sid][s.token]=s;self._dirty_stations.add(sid)
        self._publish_queues()

    def predict_service_start(self, sid, at_h):
        """Service start a new arrival can expect at station `sid` at time `at_h` (absolute),
        from the present state only: ports held by active sessions until their planned end (bounded by
        their parking deadline), then the requests already waiting there in FIFO order, each holding a
        port for its planned duration unless it would give up first. No future arrivals are used.
        """
        cap=int(self.station_ports.get(sid,1));active=self._active_by_station.get(sid,{})
        nwait=self._waiting_by_station.get(sid,0)
        if len(active)<cap and nwait<=0:return float(at_h)
        free=[max(float(at_h),min(s.request.deadline_h,float(s.start_h)+s.request.energy_needed_kwh/(s.request.power_kw*s.request.efficiency)))for s in active.values()]
        free+=[float(at_h)]*max(0,cap-len(free));heapq.heapify(free)
        if nwait>0:
            key=(self.now,len(self.waiting),self.sequence)
            if getattr(self,'_pred_key',None)!=key:
                idx=defaultdict(list)
                for s in self.waiting:
                    if s.request.station_id is not None:idx[s.request.station_id].append(s)
                for v in idx.values():v.sort(key=lambda s:(s.request.arrival_h,s.token))
                self._pred_index=idx;self._pred_key=key
            for s in self._pred_index.get(sid,()):
                r=s.request;t=free[0]
                limit=min(r.deadline_h,r.arrival_h+r.queue_wait_max_h if r.queue_wait_max_h is not None else float('inf'))
                if t>limit+EPS:continue
                heapq.heapreplace(free,t+min(r.energy_needed_kwh/(r.power_kw*r.efficiency),max(0.,r.deadline_h-t)))
        return max(float(at_h),free[0])

    def _publish_queues(self):
        for sid in self._dirty_stations:
            ends=[]
            for session in self._active_by_station[sid].values():
                request=session.request
                completion=float(session.start_h)+request.energy_needed_kwh/(request.power_kw*request.efficiency)
                ends.append((float(session.start_h),min(request.deadline_h,completion)))
            self.station_end_times[sid]=ends
            if sid in self.station_queues:
                queue=self.station_queues[sid];before=queue.current_queue_length
                queue.current_queue_length=len(ends)+self._waiting_by_station[sid]
                node=self._station_nodes.get(sid)
                if node in self.node_queue_view:
                    self.node_queue_view[node].current_queue_length+=queue.current_queue_length-before
        self._dirty_stations.clear()

    def _loads(self):
        return dict(self._district_loads)

    def _credit_drive(self,d,end_h):
        r=d['request'];elapsed=max(0.,end_h-d['last_credit_h'])
        rate=r.energy_kwh/max(EPS,r.end_h-r.start_h)
        available=max(0.,float(r.agent.current_soc_percent)*r.agent.battery_capacity_kwh/100.)
        energy=min(available,max(0.,rate*elapsed))
        r.agent.current_soc_percent=max(0.,float(r.agent.current_soc_percent)-100.*energy/r.agent.battery_capacity_kwh)
        d['energy']+=energy;d['last_credit_h']=end_h

    def _credit_session(self,s,end_h):
        r=s.request;start=float(s.last_credit_h);dt=float(getattr(self.grid,'dt',.5))
        while start<end_h-EPS:
            stop=min(end_h,(math.floor((start+EPS)/dt)+1)*dt)
            elapsed=stop-start
            requested=min(r.energy_needed_kwh-s.energy,r.power_kw*r.efficiency*elapsed)
            room=max(0.,(100.-r.agent.current_soc_percent)*r.agent.battery_capacity_kwh/100.)
            delivered=min(max(0.,requested),room)
            before=float(r.agent.current_soc_percent)
            r.agent.current_soc_percent=before+100.*delivered/r.agent.battery_capacity_kwh
            s.energy+=delivered;self.energy_credited_kwh+=delivered
            row={'request_id':self.requests.get(s.token,{}).get('request_id'),'agent_id':int(r.agent.agent_id),'day':int(r.day),'station_id':r.station_id,'node':r.node_id,'district_id':r.district_id,'location_kind':r.location_kind,'layer':r.layer,'absolute_start_h':start,'absolute_end_h':stop,'start_time_h':start-(r.day-1)*24.,'end_time_h':stop-(r.day-1)*24.,'grid_power_kw':delivered/max(elapsed*r.efficiency,EPS),'energy_kwh':delivered,'grid_energy_kwh':delivered/r.efficiency,'soc_before_charge_percent':before,'soc_after_charge_percent':float(r.agent.current_soc_percent)}
            s.segments.append(row)
            if self._spill_root is not None:self._seg_group[self._agent_group[int(r.agent.agent_id)]].append((len(self.service_segments),row))  # LAB-C
            self.service_segments.append(row)
            self.service_segments_by_agent_day[(int(r.agent.agent_id),int(r.day))].append(row);start=stop
        s.last_credit_h=end_h

    def _integrate(self,end_h):
        elapsed=end_h-self.now
        if elapsed<-EPS:raise AssertionError('Causal clock moved backwards')
        if elapsed<=EPS:return
        self.grid.integrate(self.now,end_h,self.last_grid,loads=self._loads())
        # A paused driver's battery is updated at reporting boundaries and
        # immediately before its own completion/interruption. Other agents'
        # unrelated events cannot affect this linear elapsed-time integral.
        dt=float(getattr(self.grid,'dt',.5))
        if abs(end_h/dt-round(end_h/dt))<EPS:
            for d in self.driving.values():self._credit_drive(d,end_h)
            for s in self.active.values():self._credit_session(s,end_h)
        self.now=end_h
        if self.progress_path is not None and abs(end_h/dt-round(end_h/dt))<EPS:
            payload={'phase':'chronological_kernel','pid':os.getpid(),'integrated_until_absolute_h':end_h,
                'horizon_h':self.until_h,'wall_seconds':time.monotonic()-self.wall_start,
                'completed_agent_days':self.completed_agent_days,'total_agents':len(self.initial_soc),
                'active_sessions':len(self.active),'waiting_requests':len(self.waiting),
                'active_drives':len(self.driving),'request_count':self._n_requests,
                'grid_solve_count':self.grid.solver_calls}
            temporary=self.progress_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(payload,indent=2)+'\n');temporary.replace(self.progress_path)

    def run(self):
        while self.now<self.until_h-EPS:
            # Apply exogenous changes first so arrivals observe the current
            # physical state, never yesterday's bin or tomorrow's grid result.
            due_drives=[token for token in self._deferred_drives if token in self.driving and self.now>=self.driving[token]['end']-EPS]
            self._deferred_drives.difference_update(due_drives)
            while self._drive_ends and self.now>=self._drive_ends[0][0]-EPS:
                _,token=heapq.heappop(self._drive_ends)
                if token in self.driving:due_drives.append(token)
            for token in sorted(due_drives):self._finish_drive(token)
            self.grid.advance_clock(self.now)
            self.blocked=set(self.grid.blocked)
            due={token for token in self._deferred_due if token in self.active};self._deferred_due=set()
            while self._service_ends and self.now>=self._service_ends[0][0]-EPS:
                _,token=heapq.heappop(self._service_ends)
                if token in self.active:due.add(token)
            while self._parking_ends and self._parking_ends[0][0]<=self.now+EPS:
                _,token=heapq.heappop(self._parking_ends)
                if token in self.active:due.add(token)
            for district in self.blocked:due.update(self._active_by_district.get(district,{}))
            for token in sorted(due,key=self._active_order.__getitem__):
                s=self.active[token]
                if s.request.district_id in self.blocked:self._finish(s,self.grid.block_reason(s.request.district_id))
                elif self.now>=float(s.start_h)+s.request.energy_needed_kwh/(s.request.power_kw*s.request.efficiency)-EPS:self._finish(s,'target_reached')
                elif s.request.deadline_h<=self.now+EPS:self._finish(s,'parking_deadline')
            while self.heap and self.heap[0][0]<=self.now+EPS:
                _,_,program,value=heapq.heappop(self.heap);self._advance(program,value)
            self._admit()
            # Newly accepted load is solved before any of its energy is
            # delivered. Immediate control actions are followed by a re-solve.
            for _ in range(len(self.station_ports)+len(self.active)+4):
                self.last_grid=self.grid.resolve(self.now,self._loads())
                self.blocked=set(self.grid.blocked)
                interrupted=sorted((s for d in self.blocked for s in self._active_by_district.get(d,{}).values()),key=lambda s:self._active_order[s.token])
                if not interrupted:break
                for s in interrupted:self._finish(s,self.grid.block_reason(s.request.district_id))
                while self.heap and self.heap[0][0]<=self.now+EPS:
                    _,_,program,value=heapq.heappop(self.heap);self._advance(program,value)
                self._admit()
            else:raise RuntimeError('Control/admission state did not stabilise at a single time')
            if self.heap and self.heap[0][0]<=self.now+EPS:continue
            deadlines=[self.until_h,self.grid.next_transition(self.now)]
            if self.heap:deadlines.append(self.heap[0][0])
            # Retain the legacy > now+EPS minimum rule separately from the
            # exact completion predicates above. Lazy stale entries are safe:
            # session/drive tokens are unique and never reused.
            for queue,live in [(self._service_ends,self.active),(self._parking_ends,self.active),(self._drive_ends,self.driving)]:
                while queue and (queue[0][1] not in live or queue[0][0]<=self.now+EPS):
                    _,token=heapq.heappop(queue)
                    if live is self.active and token in live:self._deferred_due.add(token)
                    elif live is self.driving and token in live:self._deferred_drives.add(token)
                if queue:deadlines.append(queue[0][0])
            for s in self.waiting:
                deadlines.append(s.request.deadline_h)
                if s.request.queue_wait_max_h is not None:deadlines.append(s.request.arrival_h+s.request.queue_wait_max_h+2*EPS)
            next_h=min(x for x in deadlines if x>self.now+EPS)
            self._integrate(next_h)
        if hasattr(self.grid,'finalize'):self.grid.finalize(self.now)
        # Commit only the observed horizon; pending demand remains unserved.
        for token in list(self.driving):self._finish_drive(token,'simulation_horizon')
        for s in list(self.active.values())+list(self.waiting):self._finish(s,'simulation_horizon')
        # drain EVERY remaining driver program at the horizon (clock stays at until_h). Before, a
        # program waiting for a time after the horizon never returned, so its whole last agent-day (trace row,
        # movements, charging) was dropped from the export while the runtime still held its movements, which
        # broke state-export uniqueness and removed ~20% of the last day's km. Anything issued now is closed
        # immediately with outcome 'simulation_horizon' by the existing horizon branches.
        for _ in range(50_000_000):
            if not self.heap:break
            _,_,program,value=heapq.heappop(self.heap);self._advance(program,value)
            for token in list(self.driving):self._finish_drive(token,'simulation_horizon')
            for s in list(self.active.values())+list(self.waiting):self._finish(s,'simulation_horizon')
        else:raise RuntimeError('Driver programs did not terminate at the simulation horizon')
        return self.results
