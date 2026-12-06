"""Chronological driver/queue/charging kernel; no pre-credit of future energy.

Generators retain each driver's existing policy state. All actors at one time
are advanced before solving the common electrical state. The integrator then
credits only the interval that actually elapses under that solved state.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field, replace as _dc_replace
import heapq
from bisect import insort as _insort, bisect_left as _bisect_left
import math
import json,time,os
from evcn.simulation.causal_events import WaitUntil, ChargeRequest, DriveRequest
from evcn.simulation import gridfix12 as _gf12

EPS=1e-9

@dataclass(eq=False)  
class Session:
    token: int
    program: object
    request: ChargeRequest
    energy: float = 0.
    start_h: float | None = None
    last_credit_h: float | None = None
    segments: list = field(default_factory=list)
    soc_basis: float | None = None  # battery SOC the driver's energy request was computed from
    allocated_power_kw: float | None = None  # H2 aggregate-site max-min allocation

class GF21Interval:
    """The two fields of a movement or service segment that the per agent-day lists
    (movements_by_agent_day, service_segments_by_agent_day) are read for once the full record is elsewhere: the idle
    ledger (agent_day._gf8_idle_busy_intervals) and the legacy end-of-day idle sum read r['absolute_start_h'] and
    r['absolute_end_h']; causal_driver tells these records from full records by len() (2). The values are the record's
    own float objects. A slotted object instead of a two-key dict (about a third of the memory).
    """
    __slots__=('absolute_start_h','absolute_end_h')
    def __init__(self,start_h,end_h):self.absolute_start_h=start_h;self.absolute_end_h=end_h
    def __getitem__(self,key):
        if key=='absolute_start_h':return self.absolute_start_h
        if key=='absolute_end_h':return self.absolute_end_h
        raise KeyError(key)
    def __len__(self):return 2
    def __repr__(self):return f'GF21Interval({self.absolute_start_h!r}, {self.absolute_end_h!r})'

class _MovementOrder:
    """Records the event's position in that list; the event itself is written to disk when its agent-day is finished
    (spill_agent_day_movements).
    """
    def __init__(self,runtime):self.runtime=runtime
    def append(self,event):
        rt=self.runtime;rt._move_seq[id(event)]=rt._n_moves;rt._n_moves+=1
    def __len__(self):return self.runtime._n_moves

class _MergedSegments:
    """The former runtime.service_segments list in disk mode: the segments are kept per agent group with their
    position in that list (seq); iteration merges the groups back into list order.
    """
    def __init__(self,runtime):self.runtime=runtime
    def __len__(self):return self.runtime._n_segs
    def __bool__(self):return self.runtime._n_segs>0
    def iter_pairs(self):
        import heapq as _hq
        return _hq.merge(*[iter(log) for log in self.runtime._seg_group],key=lambda x:x[0])
    def __iter__(self):
        for _,row in self.iter_pairs():yield row

class _CountingSink:
    """Records nothing reads; only their number is kept. keep(row) selects rows that
    are kept in memory (battery adjustments of the energy balance: roadside / mobile recovery charges).
    """
    def __init__(self,keep=None):self.n=0;self.kept=[];self.keep=keep
    def append(self,row):
        self.n+=1
        if self.keep is not None and self.keep(row):self.kept.append(row)
    def __len__(self):return self.n
    def __bool__(self):return self.n>0
    def __iter__(self):return iter(self.kept)

class CausalRuntime:
    def enable_spill(self,root,agents,num_days,group_size=1000,keep_decisions=True,keep_adjustments=True):
        """Finished records go to disk (spill.py): service segments per agent
        group with their list position and by calendar day, decisions and battery adjustments as append-only logs
        (keep_decisions / keep_adjustments False: not kept, output mode 'results', except the recovery charges the
        energy balance reads), finished requests by token range, movements by calendar day with their position in the
        former list. Off unless called (the in-memory lists are kept otherwise).
        """
        from evcn.simulation.spill import SpillLog,DayBuckets
        self._spill_root=root;os.makedirs(root,exist_ok=True)
        self._agent_order=[int(a.agent_id)for a in agents]
        self._agent_group={aid:i//group_size for i,aid in enumerate(self._agent_order)};self._group_size=int(group_size)
        ngroups=max(self._agent_group.values(),default=0)+1
        self._n_segs=0
        self._seg_group=[SpillLog(os.path.join(root,f'segments_g{g:03d}.pkl'))for g in range(ngroups)]
        self.service_segments=_MergedSegments(self)
        self.segment_days=DayBuckets(root,'segments_runtime',num_days)
        self.decisions=SpillLog(os.path.join(root,'decisions.pkl')) if keep_decisions else _CountingSink()
        self.battery_adjustments=(SpillLog(os.path.join(root,'battery_adjustments.pkl')) if keep_adjustments else
                                  _CountingSink(keep=lambda a:a.get('reason') in ('recovery_roadside_charge','recovery_mobile_charge')))
        self._req_logs={};self._req_range=20000
        self.movement_days=DayBuckets(root,'movements_runtime',num_days)
        self.movements=_MovementOrder(self)
        self._move_seq={}
        self._num_days=num_days
    def _spill_request(self,token):
        from evcn.simulation.spill import SpillLog
        b=token//self._req_range
        if b not in self._req_logs:self._req_logs[b]=SpillLog(os.path.join(self._spill_root,f'requests_r{b:05d}.pkl'))
        self._req_logs[b].append((token,self.requests.pop(token)))
    def iter_requests(self):
        """All requests in token order (= the insertion order of the former runtime.requests dict)."""
        if self._spill_root is None:
            yield from self.requests.values();return
        for token in list(self.requests):self._spill_request(token)
        for b in sorted(self._req_logs):
            for _,r in sorted(self._req_logs[b],key=lambda x:x[0]):yield r
    def spill_agent_day_movements(self,events):
        for e in events:
            seq=self._move_seq.pop(id(e))
            self.movement_days.add(e,e['absolute_start_h'],e['absolute_end_h'],payload=(seq,e))
    def day_segments(self,day):
        """The service segments that may overlap calendar day `day`, in the order of the former list."""
        return [e for _,e in sorted(self.segment_days.day(day),key=lambda x:x[0])]
    def day_movements(self,day):
        """The movements that may overlap calendar day `day`, in the order of the former runtime.movements list."""
        return [e for _,e in sorted(self.movement_days.day(day),key=lambda x:x[0])]

    def __init__(self, *, station_ports, grid, until_h, station_power_caps=None,
                 station_turnover_h=None, station_end_times=None,
                 station_queues=None, node_queue_view=None,
                 station_inventory_by_node=None):
        self.station_ports={int(k):int(v) for k,v in station_ports.items()}
        self.station_power_caps={int(k):float(v) for k,v in (station_power_caps or {}).items()}
        self.station_turnover_h={int(k):float(v) for k,v in (station_turnover_h or {}).items()}
        self.grid=grid;self.until_h=float(until_h);self.now=0.
        self.heap=[];self.sequence=0;self.active={};self.waiting=[];self.driving={};self.requests={}
        # These auxiliary indexes never allocate driver/request sequence IDs.
        # Ready events are restored to the original dictionary insertion order.
        self._drive_ends=[];self._service_ends=[];self._parking_ends=[]
        self._turnover_ends=[];self._turnover_by_station=defaultdict(int);self._turnover_sequence=0
        self._service_due={}
        self._active_order={};self._admission_sequence=0;self._deferred_due=set();self._deferred_drives=set()
        self._active_by_district=defaultdict(dict);self._charging_by_agent=defaultdict(int)
        self._waiting_changed=True;self._waiting_order=[]
        # indexes of self.waiting, kept up to date by _gf21_enter / _gf21_leave. _gf21_wait_live: token ->
        # waiting session; _gf21_wait_heap: lazily cleaned min-heap of every waiting request's parking deadline and queue
        # timeout (the times run() used to collect from the whole list at every event); _gf21_by_station: per station the
        # waiting requests in (arrival_h, token) order (the index predict_service_start rebuilt from self.waiting after every
        # change of the list); _gf21_nostation: waiting requests without a station; _gf21_due_c / _gf21_due_d: heaps of the
        # parking deadlines / queue timeouts as _admit tests them
        self._gf21_wait_heap=[];self._gf21_wait_live={}
        self._gf21_by_station={};self._gf21_nostation={};self._gf21_due_c=[];self._gf21_due_d=[]
        # per station, the planned end (bounded by the parking deadline) of each active session in the
        # order of _active_by_station[sid] (predict_service_start's port list); dropped whenever that dict changes
        self._gf21_ends={}
        self._n_moves=0;self._n_requests=0;self._spill_root=None  # disk mode is off unless enable_spill() is called
        self.results=[];self.control_events=[];self.service_segments=[];self.decisions=[];self.movements=[]
        self.movements_by_agent_day=defaultdict(list);self.service_segments_by_agent_day=defaultdict(list)
        self.station_end_times=station_end_times if station_end_times is not None else {}
        self.station_queues=station_queues or {};self.node_queue_view=node_queue_view or {}
        self.inventory_by_node=station_inventory_by_node or {}
        self.blocked=set();self.last_grid=None;self.energy_credited_kwh=0.
        self.battery_adjustments=[];self.initial_soc={};self.initial_positions={};self.recovery_events=[]
        self._dirty_stations=set();self._active_by_station=defaultdict(dict);self._waiting_by_station=defaultdict(int)
        self._district_loads=defaultdict(float)
        # stepwise emergency shedding sheds feeders, not whole districts. Only then does the runtime
        # track the EV load per (district, feeder) and test each session's own feeder; in 'district' mode (default)
        # every branch below is the gridfix2 code path.
        self._stepwise=bool(getattr(grid,'stepwise',False));self._feeder_loads=defaultdict(float);self._session_feeder={}
        self._station_nodes={int(s['station_id']):int(node)for node,stations in self.inventory_by_node.items()for s in stations}
        self.progress_path=None;self.wall_start=time.monotonic();self.completed_agent_days=0
        self.skipped_agent_days_at_horizon=[]  # (agent_id, day) not run because an earlier day reached the horizon
        self._policy_day=0;self._policy_day_counts=defaultdict(int);self._policy_node_counts=defaultdict(int)
        self._policy_duration_sums=defaultdict(float);self._policy_duration_counts=defaultdict(int)
        self._policy_version=0;self._policy_refreshed=None  # refresh_policy_queues skips identical rewrites
        for queue in self.station_queues.values():queue._causal_managed=True
        # callable(agent) that brings the agent's idle-loss ledger up to self.now. Installed
        # by the driver layer when per-interval idle accrual is on (gridfix8 S40; not under the legacy switch
        # idle_loss_lumped_at_day_end). None keeps the gridfix10 kernel unchanged.
        self.idle_sync=None

    @staticmethod
    def _capacity_key(request):
        """Port-capacity resource; public stations retain their station id."""
        return request.capacity_id if request.capacity_id is not None else request.station_id

    @staticmethod
    def _session_power(session):
        return (float(session.allocated_power_kw) if session.allocated_power_kw is not None
                else float(session.request.power_kw))

    def _schedule_completion(self, session):
        power=self._session_power(session)
        remaining=max(0.,float(session.request.energy_needed_kwh)-float(session.energy))
        due=(self.now if remaining<=EPS else self.now+remaining/(power*session.request.efficiency))
        self._service_due[session.token]=due
        heapq.heappush(self._service_ends,(due,session.token))

    def _rebalance_power(self, capacity_id):
        """H2: max-min fair AC allocation under one site's aggregate kW cap.

        Every admitted car is physically connected.  Rebalancing occurs only at
        causal events (arrival, completion, interruption); no future slot is
        reserved and no car receives more than its own AC/session limit.
        """
        if capacity_id not in self.station_power_caps:return
        sessions=list(self._active_by_station.get(capacity_id,{}).values())
        if not sessions:return
        remaining=float(self.station_power_caps[capacity_id]);pending=sorted(sessions,key=lambda s:s.token);alloc={}
        while pending:
            share=remaining/len(pending)
            limited=[s for s in pending if float(s.request.power_kw)<=share+EPS]
            if not limited:
                for s in pending:alloc[s.token]=share
                break
            for s in limited:
                p=float(s.request.power_kw);alloc[s.token]=p;remaining-=p;pending.remove(s)
        for s in sessions:
            old=self._session_power(s);new=max(EPS,float(alloc[s.token]));delta=new-old;r=s.request
            if abs(delta)>EPS:
                self._district_loads[r.district_id]+=delta/1000.
                if self._stepwise:
                    key=(int(r.district_id),self._session_feeder[s.token]);self._feeder_loads[key]+=delta/1000.
            s.allocated_power_kw=new
            self._schedule_completion(s)
            self.requests.get(s.token,{}).update(shared_power_kw_at_last_rebalance=new,
                                                  shared_site_power_cap_kw=self.station_power_caps[capacity_id])
        self._gf21_ends.pop(capacity_id,None);self._dirty_stations.add(capacity_id)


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
            _basis=float(command.agent.current_soc_percent)
            if self.idle_sync is not None:self.idle_sync(command.agent)  # idle ledger up to the submission
            self.waiting.append(Session(self.sequence,program,command,soc_basis=_basis));self._waiting_changed=True
            self._gf21_enter(self.waiting[-1])  
            _capacity_id=self._capacity_key(command)
            if _capacity_id is not None:
                self._waiting_by_station[_capacity_id]+=1;self._dirty_stations.add(_capacity_id)
            self._n_requests+=1  # the progress record's request count (finished requests leave memory in disk mode)
            self.requests[self.sequence]={'request_id':f'request_{self.sequence:09d}',
                'agent_id':int(command.agent.agent_id),'generation_day':int(command.day),
                'absolute_request_h':self.now,'station_id':command.station_id,'capacity_id':command.capacity_id,'node_id':command.node_id,
                'district_id':command.district_id,'location_kind':command.location_kind,'layer':command.layer,
                'requested_energy_kwh':command.energy_needed_kwh,'grid_power_kw':command.power_kw,
                'efficiency':command.efficiency,'parking_deadline_h':command.deadline_h,
                'queue_wait_max_h':command.queue_wait_max_h,
                'planned_service_duration_h':command.energy_needed_kwh/(command.power_kw*command.efficiency),
                'parking_limited_service_duration_h':min(command.energy_needed_kwh/(command.power_kw*command.efficiency),max(0.,command.deadline_h-self.now)),
                'num_chargers_at_station':self.station_ports.get(_capacity_id,1)}
            if self.idle_sync is not None:
                # the request's battery basis and the target it implies; the service-start fields are filled
                # at admission (_gf11_revise), when the energy to that target is recomputed from the SOC of that moment
                self.requests[self.sequence].update(self._gf11_request_fields(command,_basis))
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
        self._policy_version+=1

    def _record_policy_request(self,request,record):
        # Arrival and prospective uninterrupted service demand are known now;
        # eventual interruption/delivery never updates these policy estimates.
        sid=request.station_id
        if request.location_kind!='public' or sid not in self.station_queues:return
        self._roll_policy_day();queue=self.station_queues[sid];node=self._station_nodes.get(sid)
        queue.arrival_times_h.append(self.now-24.*self._policy_day)
        self._policy_day_counts[sid]+=1;self._policy_version+=1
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
        # the rates below depend only on the counts (changed only through _record_policy_request and
        # _roll_policy_day, which advance _policy_version) and on elapsed; with both unchanged since the last refresh
        # every assignment would write the value the attribute already holds
        _key=(elapsed,self._policy_version)
        if _key==self._policy_refreshed:return
        self._policy_refreshed=_key
        for sid,count in self._policy_day_counts.items():self.station_queues[sid].arrival_rate_per_h=count/elapsed
        for node,count in self._policy_node_counts.items():
            if node in self.node_queue_view:self.node_queue_view[node].arrival_rate_per_h=count/elapsed

    def _finish_drive(self,token,reason=None):
        d=self.driving.pop(token);self._deferred_drives.discard(token);r=d['request'];reason=reason or d['reason']
        # the event loop intentionally treats timestamps within EPS
        # as simultaneous.  When an ordinary arrival is processed an epsilon
        # before its mathematical end, complete it at the planned endpoint
        # instead of returning 0.99999999 and letting the caller invent a
        # battery-depletion recovery for a vehicle with substantial SOC.
        finish_h=(r.end_h if reason=='arrival' and self.now<r.end_h and r.end_h-self.now<=EPS else self.now)
        self._credit_drive(d,finish_h)
        fraction=(1. if reason=='arrival' or r.end_h-r.start_h<=EPS else min(1.,max(0.,finish_h-r.start_h)/(r.end_h-r.start_h)))
        event=dict(r.event)
        event.update(start_time_h=r.start_h-(r.day-1)*24.,end_time_h=finish_h-(r.day-1)*24.,
            absolute_start_h=r.start_h,absolute_end_h=finish_h,energy_kwh=d['energy'],
            distance_km=float(event.get('distance_km',0.))*fraction,
            travel_time_h=max(0.,finish_h-r.start_h),route_fraction_end=fraction,
            planned_arrival_absolute_h=r.end_h,movement_outcome=reason,
            soc_end_percent=float(r.agent.current_soc_percent))
        if self.now>r.start_h+EPS:
            self.movements.append(event)
            self.movements_by_agent_day[(int(r.agent.agent_id),int(r.day))].append(event)
        self.add(d['program'],finish_h,{'energy_kwh':d['energy'],'fraction':fraction,
            'end_h':finish_h,'outcome':reason,'event':event})

    def _finish(self, session, reason):
        if session.start_h is not None:self._credit_session(session,self.now)
        elif self.idle_sync is not None:self.idle_sync(session.request.agent)  # a waiting car's idle loss up to its exit
        was_active=self.active.pop(session.token,None)
        r=session.request
        _capacity_id=self._capacity_key(r)
        if was_active is not None:
            self._active_order.pop(session.token,None)
            self._active_by_district[r.district_id].pop(session.token,None)
            self._charging_by_agent[id(r.agent)]-=1
            if not self._charging_by_agent[id(r.agent)]:self._charging_by_agent.pop(id(r.agent))
            _active_power=self._session_power(session)
            self._district_loads[r.district_id]-=_active_power/1000.
            if abs(self._district_loads[r.district_id])<1e-12:self._district_loads.pop(r.district_id,None)
            if self._stepwise:
                _k=(int(r.district_id),self._session_feeder.pop(session.token));self._feeder_loads[_k]-=_active_power/1000.
                if abs(self._feeder_loads[_k])<1e-12:self._feeder_loads.pop(_k,None)
            if _capacity_id is not None:self._active_by_station[_capacity_id].pop(session.token,None);self._gf21_ends.pop(_capacity_id,None)
            self._service_due.pop(session.token,None)
            if _capacity_id is not None:self._rebalance_power(_capacity_id)
            _grace=float(self.station_turnover_h.get(_capacity_id,0.0))
            if _grace>0.0 and reason!='simulation_horizon':
                self._turnover_sequence+=1;self._turnover_by_station[_capacity_id]+=1
                heapq.heappush(self._turnover_ends,(self.now+_grace,self._turnover_sequence,_capacity_id))
                self.requests.get(session.token,{}).update(
                    turnover_notification_h=self.now,
                    turnover_release_h=self.now+_grace,
                    turnover_grace_h=_grace)
        if session in self.waiting:
            self.waiting.remove(session);self._waiting_changed=True;self._gf21_leave(session)
            if _capacity_id is not None:self._waiting_by_station[_capacity_id]-=1
        if _capacity_id is not None:self._dirty_stations.add(_capacity_id)
        r=session.request
        start=self.now if session.start_h is None else session.start_h
        result={'energy_kwh':session.energy,'start_h':start,'end_h':self.now,
                'queue_wait_h':max(0.,start-r.arrival_h),'interruption_reason':reason,
                'unserved_energy_kwh':max(0.,r.energy_needed_kwh-session.energy),
                'segments':list(session.segments),'request_id':self.requests.get(session.token,{}).get('request_id'),
                'planned_service_duration_h':r.energy_needed_kwh/(r.power_kw*r.efficiency)}
        if self.idle_sync is not None:
            rec=self.requests.get(session.token,{})
            result.update(soc_at_request_percent=session.soc_basis,soc_at_service_start_percent=rec.get('soc_at_service_start_percent'),
                service_energy_needed_kwh=rec.get('service_energy_needed_kwh'),idle_loss_before_service_pp=rec.get('idle_loss_before_service_pp'),
                request_revised=rec.get('request_revised') is True,service_power_kw=rec.get('service_power_kw'))
        if _capacity_id in self.station_power_caps:
            _elapsed=max(0.,self.now-start)
            result.update(shared_site_power_cap_kw=self.station_power_caps[_capacity_id],
                          service_power_kw=(0.0 if _elapsed<=EPS else session.energy/(_elapsed*r.efficiency)))
        self.requests.get(session.token,{}).update(actual_service_start_h=start,actual_end_h=self.now,delivered_energy_kwh=session.energy,unserved_energy_kwh=result['unserved_energy_kwh'],outcome=reason)
        if self._spill_root is not None and session.token in self.requests:self._spill_request(session.token)  # finished
        self.decisions.append({'time_h':self.now,'agent_id':int(r.agent.agent_id),'kind':'charging_finished','district_id':r.district_id,'station_id':r.station_id,'soc_percent':float(r.agent.current_soc_percent),'delivered_energy_kwh':session.energy,'reason':reason})
        self.add(session.program,self.now,result)

    def _gf21_enter(self,s):
        """A request joins self.waiting: register it in the waiting indexes."""
        r=s.request;self._gf21_wait_live[s.token]=s
        heapq.heappush(self._gf21_wait_heap,(r.deadline_h,s.token))
        if r.queue_wait_max_h is not None:heapq.heappush(self._gf21_wait_heap,(r.arrival_h+r.queue_wait_max_h+2*EPS,s.token))
        _capacity_id=self._capacity_key(r)
        if _capacity_id is not None:_insort(self._gf21_by_station.setdefault(_capacity_id,[]),(r.arrival_h,s.token,s))
        else:self._gf21_nostation[s.token]=s
        heapq.heappush(self._gf21_due_c,(r.deadline_h,s.token))
        if r.queue_wait_max_h is not None:heapq.heappush(self._gf21_due_d,(r.arrival_h+r.queue_wait_max_h+EPS,s.token))

    def _gf21_leave(self,s):
        """A request leaves self.waiting (admitted or finished): remove it from the waiting indexes (the
        heaps are cleaned lazily: their entries of requests no longer live are skipped).
        """
        self._gf21_wait_live.pop(s.token,None);r=s.request
        _capacity_id=self._capacity_key(r)
        if _capacity_id is not None:
            lst=self._gf21_by_station[_capacity_id];i=_bisect_left(lst,(r.arrival_h,s.token))
            if lst[i][2] is not s:raise AssertionError('gridfix21 (F2): station waiting index out of step')
            del lst[i]
            if not lst:del self._gf21_by_station[_capacity_id]
        else:del self._gf21_nostation[s.token]

    def _admit(self):
        if self.blocked or self._stepwise:
            if self._waiting_changed:
                self._waiting_order=sorted(self.waiting,key=lambda s:(s.request.arrival_h,s.token))
                self._waiting_changed=False
            order=self._waiting_order
        else:
            # only the waiting requests the scan below can act on, in the same (arrival_h, token) order: those
            # past their parking deadline or queue timeout, those without a station and those at a station with a free port
            # now (ports are only taken during this scan, never freed); every other request is left untouched by the scan
            live=self._gf21_wait_live;cand={};now=self.now
            h=self._gf21_due_c;lim=now+EPS
            while h and h[0][0]<=lim:
                _,tok=heapq.heappop(h);s=live.get(tok)
                if s is not None:cand[tok]=s
            h=self._gf21_due_d
            while h and now>h[0][0]:
                _,tok=heapq.heappop(h);s=live.get(tok)
                if s is not None:cand[tok]=s
            cand.update(self._gf21_nostation)
            for sid,lst in self._gf21_by_station.items():
                ports=self.station_ports.get(sid)
                if ports is None or (len(self._active_by_station.get(sid,{}))
                                     +self._turnover_by_station.get(sid,0)<ports):
                    for _a,tok,s in lst:cand[tok]=s
            order=sorted(cand.values(),key=lambda s:(s.request.arrival_h,s.token))
        for s in order:
            r=s.request
            if r.district_id in self.blocked:
                self._finish(s,self.grid.block_reason(r.district_id));continue
            if self._stepwise:
                _dark=self.grid.feeder_dark_reason(r)  # the charger's own feeder is shed
                if _dark is not None:self._finish(s,_dark);continue
            if r.deadline_h<=self.now+EPS:
                self._finish(s,'parking_deadline');continue
            if r.queue_wait_max_h is not None and self.now>r.arrival_h+r.queue_wait_max_h+EPS:
                self._finish(s,'queue_timeout');continue
            sid=self._capacity_key(r)
            if sid is None or (len(self._active_by_station.get(sid,{}))
                               +self._turnover_by_station.get(sid,0)<self.station_ports[sid]):
                # idle loss first, then the energy to the target; gridfix24: a DC curve request is always
                # revised at admission (its power depends on the SOC and on the remaining window of this moment)
                if self.idle_sync is not None or r.service_power_rule is not None:r=self._gf11_revise(s)
                self.waiting.remove(s);self._waiting_changed=True;self._gf21_leave(s)
                self.active[s.token]=s;s.start_h=self.now;s.last_credit_h=self.now
                self._admission_sequence+=1;self._active_order[s.token]=self._admission_sequence
                self._active_by_district[r.district_id][s.token]=s
                self._charging_by_agent[id(r.agent)]+=1
                heapq.heappush(self._parking_ends,(r.deadline_h,s.token))
                _managed_power=sid in self.station_power_caps
                s.allocated_power_kw=(0.0 if _managed_power else None)
                self._district_loads[r.district_id]+=(0.0 if _managed_power else r.power_kw)/1000.
                if self._stepwise:
                    _f=self.grid.feeder_of(r);self._session_feeder[s.token]=_f;self._feeder_loads[(int(r.district_id),_f)]+=(0.0 if _managed_power else r.power_kw)/1000.
                if sid is not None:
                    self._waiting_by_station[sid]-=1
                    self._active_by_station[sid][s.token]=s;self._dirty_stations.add(sid);self._gf21_ends.pop(sid,None)
                if _managed_power:self._rebalance_power(sid)
                else:
                    completion=float(s.start_h)+r.energy_needed_kwh/(r.power_kw*r.efficiency)
                    self._service_due[s.token]=completion
                    heapq.heappush(self._service_ends,(completion,s.token))
        self._publish_queues()

    @staticmethod
    def _gf11_request_fields(command,basis):
        """Gridfix11 / gridfix12: the request record's revision fields at submission (SOC basis, chosen target, battery,
        power-rule inputs); the service-start fields are filled at admission. gridfix24 (vehicles): the DC curve inputs
        (vehicle_model, charger nameplate, usable charger power, power cap) replace the CV-tail inputs.
        """
        rule=command.service_power_rule if command.service_power_rule is not None else {}
        return dict(soc_at_request_percent=basis,
            target_soc_percent=(float(command.target_soc_percent) if command.target_soc_percent is not None
                                else basis+100.*command.energy_needed_kwh/command.agent.battery_capacity_kwh),
            soc_at_service_start_percent=None,service_energy_needed_kwh=None,idle_loss_before_service_pp=None,request_revised=False,
            # battery and power-rule inputs, and the power / duration the session is scheduled with
            battery_capacity_kwh=float(command.agent.battery_capacity_kwh),
            vehicle_model=rule.get('vehicle_model'),charger_power_kw=rule.get('charger_power_kw'),
            usable_power_kw=rule.get('usable_power_kw'),dc_power_cap_kw=rule.get('dc_power_cap_kw'),
            curve_planned_duration_h=None,curve_end_soc_percent=None,
            service_power_kw=None,service_planned_duration_h=None)

    def _gf11_revise(self,s):
        """Admission of a waiting request. The car's idle loss is debited up to now (the
        ledger reaches the admission time before any charge is credited), then the energy still needed to the target the
        driver chose (SOC at the request + requested energy) is recomputed from the SOC of this moment; the revision is
        recorded in charging_requests.csv (soc_at_service_start_percent, service_energy_needed_kwh,
        idle_loss_before_service_pp, request_revised). gridfix8 to gridfix10 admitted the frozen request and debited the
        waiting time's idle loss after the charge, so the car ended below its target.
        Vehicles: a request with the DC curve rule is always revised here: the energy to its target from the
        SOC of this moment, and the curve's equivalent power within the remaining parking window (deadline - now, a cut
        known in advance: the reverse lookup gives the SOC reached at the deadline, the session's power is that energy /
        (window x efficiency) and the session ends at the deadline). Cuts not known in advance (outage, shedding, relay,
        horizon) are credited linearly at that power. Without idle accrual (legacy switch) no idle loss is debited.
        """
        r=s.request
        if self.idle_sync is not None:self.idle_sync(r.agent)
        soc=float(r.agent.current_soc_percent);rec=self.requests.get(s.token,{})
        if 'soc_at_request_percent' not in rec:rec.update(self._gf11_request_fields(r,s.soc_basis))  # submitted before the hook existed
        loss=max(0.,float(s.soc_basis)-soc)
        if loss>1e-12 or r.service_power_rule is not None:
            cap=float(r.agent.battery_capacity_kwh);room=max(0.,(100.-soc)*cap/100.)
            if r.target_soc_percent is not None:
                # the energy to the chosen target from the SOC at service start
                energy=min(max(0.,(float(r.target_soc_percent)-soc)*cap/100.),room)
            else:
                energy=min(r.energy_needed_kwh+loss*cap/100.,room)
            # the DC curve's equivalent power from the same SOC and energy within the remaining window (constant
            # power otherwise)
            plan=_gf12.service_plan(r,soc,energy,max(0.,r.deadline_h-self.now))
            power=float(r.power_kw) if plan is None else float(plan.grid_power_kw)
            if plan is not None:rec.update(curve_planned_duration_h=plan.full_duration_h,curve_end_soc_percent=plan.end_soc_percent)
            r=s.request=_dc_replace(r,energy_needed_kwh=energy,power_kw=power);rec['request_revised']=True
        rec.update(soc_at_service_start_percent=soc,service_energy_needed_kwh=r.energy_needed_kwh,idle_loss_before_service_pp=loss,
                   service_power_kw=r.power_kw,service_planned_duration_h=r.energy_needed_kwh/(r.power_kw*r.efficiency))
        return r

    def predict_service_start(self, sid, at_h):
        """Service start a new arrival can expect at station `sid` at time `at_h` (absolute),
        from the present state only: ports held by active sessions until their planned end (bounded by
        their parking deadline), then the requests already waiting there in FIFO order, each holding a
        port for its planned duration unless it would give up first. No future arrivals are used.
        """
        cap=int(self.station_ports.get(sid,1));active=self._active_by_station.get(sid,{})
        nwait=self._waiting_by_station.get(sid,0)
        if len(active)<cap and nwait<=0:return float(at_h)
        ends=self._gf21_ends.get(sid)  # the same planned ends, computed once per change of the station's sessions
        if ends is None:
            if sid in self.station_power_caps:
                ends=self._gf21_ends[sid]=[min(s.request.deadline_h,self.now+max(0.,s.request.energy_needed_kwh-s.energy)/(self._session_power(s)*s.request.efficiency))for s in active.values()]
            else:
                ends=self._gf21_ends[sid]=[min(s.request.deadline_h,float(s.start_h)+s.request.energy_needed_kwh/(s.request.power_kw*s.request.efficiency))for s in active.values()]
        _at=float(at_h);free=[max(_at,x)for x in ends]
        free+=[float(at_h)]*max(0,cap-len(free));heapq.heapify(free)
        if nwait>0:
            for _a,_t,s in self._gf21_by_station.get(sid,()):  # the same list, kept up to date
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
                completion=(self.now+max(0.,request.energy_needed_kwh-session.energy)/(self._session_power(session)*request.efficiency)
                            if sid in self.station_power_caps else
                            float(session.start_h)+request.energy_needed_kwh/(request.power_kw*request.efficiency))
                ends.append((float(session.start_h),min(request.deadline_h,completion)))
            self.station_end_times[sid]=ends
            if sid in self.station_queues:
                queue=self.station_queues[sid];before=queue.current_queue_length
                before_active=queue.current_active_count
                queue.current_active_count=len(ends)
                queue.current_queue_length=len(ends)+self._waiting_by_station[sid]
                node=self._station_nodes.get(sid)
                if node in self.node_queue_view:
                    node_queue=self.node_queue_view[node]
                    node_queue.current_active_count+=queue.current_active_count-before_active
                    node_queue.current_queue_length+=queue.current_queue_length-before
        self._dirty_stations.clear()

    def _loads(self):
        return dict(self._district_loads)

    def _dark_sessions(self):
        """Active sessions whose charger sits on a shed feeder of a district that is
        not blocked as a whole.
        """
        out=[]
        for d in self.grid.partially_shed_districts():
            if d in self.blocked:continue
            out.extend(s for s in self._active_by_district.get(d,{}).values() if self.grid.feeder_dark_reason(s.request) is not None)
        return out

    def _session_dark_reason(self,s):
        r=s.request
        if r.district_id in self.blocked:return self.grid.block_reason(r.district_id)
        return self.grid.feeder_dark_reason(r) if self._stepwise else None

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
            requested=min(r.energy_needed_kwh-s.energy,self._session_power(s)*r.efficiency*elapsed)
            room=max(0.,(100.-r.agent.current_soc_percent)*r.agent.battery_capacity_kwh/100.)
            delivered=min(max(0.,requested),room)
            before=float(r.agent.current_soc_percent)
            r.agent.current_soc_percent=before+100.*delivered/r.agent.battery_capacity_kwh
            s.energy+=delivered;self.energy_credited_kwh+=delivered
            row={'request_id':self.requests.get(s.token,{}).get('request_id'),'agent_id':int(r.agent.agent_id),'day':int(r.day),'station_id':r.station_id,'capacity_id':r.capacity_id,'node':r.node_id,'district_id':r.district_id,'location_kind':r.location_kind,'layer':r.layer,'absolute_start_h':start,'absolute_end_h':stop,'start_time_h':start-(r.day-1)*24.,'end_time_h':stop-(r.day-1)*24.,'grid_power_kw':delivered/max(elapsed*r.efficiency,EPS),'energy_kwh':delivered,'grid_energy_kwh':delivered/r.efficiency,'soc_before_charge_percent':before,'soc_after_charge_percent':float(r.agent.current_soc_percent)}
            s.segments.append(row)
            if self._spill_root is not None:  # by agent group and by calendar day, with the list position
                _seq=self._n_segs;self._n_segs+=1
                self._seg_group[self._agent_group[int(r.agent.agent_id)]].append((_seq,row))
                self.segment_days.add(row,start,stop,payload=(_seq,row))
            else:self.service_segments.append(row)
            
            self.service_segments_by_agent_day[(int(r.agent.agent_id),int(r.day))].append(GF21Interval(start,stop));start=stop
        s.last_credit_h=end_h

    def _integrate(self,end_h):
        elapsed=end_h-self.now
        if elapsed<-EPS:raise AssertionError('Causal clock moved backwards')
        if elapsed<=EPS:return
        if self._stepwise:self.grid.integrate(self.now,end_h,self.last_grid,loads=self._loads(),feeder_loads=dict(self._feeder_loads))  
        else:self.grid.integrate(self.now,end_h,self.last_grid,loads=self._loads())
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
            while self._turnover_ends and self._turnover_ends[0][0]<=self.now+EPS:
                _,_,sid=heapq.heappop(self._turnover_ends)
                self._turnover_by_station[sid]-=1
                if not self._turnover_by_station[sid]:self._turnover_by_station.pop(sid,None)
                self._dirty_stations.add(sid)
            self.grid.advance_clock(self.now)
            self.blocked=set(self.grid.blocked)
            due={token for token in self._deferred_due if token in self.active};self._deferred_due=set()
            while self._service_ends and self.now>=self._service_ends[0][0]-EPS:
                _when,token=heapq.heappop(self._service_ends)
                if token in self.active:
                    _sid=self._capacity_key(self.active[token].request)
                    if _sid not in self.station_power_caps or abs(float(self._service_due.get(token,float('inf')))-float(_when))<=EPS:
                        due.add(token)
            while self._parking_ends and self._parking_ends[0][0]<=self.now+EPS:
                _,token=heapq.heappop(self._parking_ends)
                if token in self.active:due.add(token)
            for district in self.blocked:due.update(self._active_by_district.get(district,{}))
            if self._stepwise:due.update(s.token for s in self._dark_sessions())  
            for token in sorted(due,key=self._active_order.__getitem__):
                s=self.active[token]
                if s.request.district_id in self.blocked:self._finish(s,self.grid.block_reason(s.request.district_id))
                elif self._stepwise and self.grid.feeder_dark_reason(s.request) is not None:self._finish(s,self.grid.feeder_dark_reason(s.request))  
                elif ((self._capacity_key(s.request) in self.station_power_caps
                       and self.now>=float(self._service_due.get(token,float('inf')))-EPS)
                      or (self._capacity_key(s.request) not in self.station_power_caps
                          and self.now>=float(s.start_h)+s.request.energy_needed_kwh/(s.request.power_kw*s.request.efficiency)-EPS)):
                    self._finish(s,'target_reached')
                elif s.request.deadline_h<=self.now+EPS:self._finish(s,'parking_deadline')
            while self.heap and self.heap[0][0]<=self.now+EPS:
                _,_,program,value=heapq.heappop(self.heap);self._advance(program,value)
            self._admit()
            # Newly accepted load is solved before any of its energy is
            # delivered. Immediate control actions are followed by a re-solve.
            for _ in range(len(self.station_ports)+len(self.active)+4):
                if self._stepwise:self.grid.feeder_loads=dict(self._feeder_loads)  # instantaneous feeder loads
                self.last_grid=self.grid.resolve(self.now,self._loads())
                self.blocked=set(self.grid.blocked)
                interrupted=sorted((s for d in self.blocked for s in self._active_by_district.get(d,{}).values()),key=lambda s:self._active_order[s.token])
                if self._stepwise:interrupted=sorted(interrupted+self._dark_sessions(),key=lambda s:self._active_order[s.token])  
                if not interrupted:break
                for s in interrupted:self._finish(s,self._session_dark_reason(s) if self._stepwise else self.grid.block_reason(s.request.district_id))
                while self.heap and self.heap[0][0]<=self.now+EPS:
                    _,_,program,value=heapq.heappop(self.heap);self._advance(program,value)
                self._admit()
            else:raise RuntimeError('Control/admission state did not stabilise at a single time')
            if self.heap and self.heap[0][0]<=self.now+EPS:continue
            deadlines=[self.until_h,self.grid.next_transition(self.now)]
            if self.heap:deadlines.append(self.heap[0][0])
            if self._turnover_ends:deadlines.append(self._turnover_ends[0][0])
            # Retain the legacy > now+EPS minimum rule separately from the
            # exact completion predicates above. Lazy stale entries are safe:
            # session/drive tokens are unique and never reused.
            for queue,live in [(self._service_ends,self.active),(self._parking_ends,self.active),(self._drive_ends,self.driving)]:
                while queue and (queue[0][1] not in live or queue[0][0]<=self.now+EPS):
                    _,token=heapq.heappop(queue)
                    if live is self.active and token in live:self._deferred_due.add(token)
                    elif live is self.driving and token in live:self._deferred_drives.add(token)
                if queue:deadlines.append(queue[0][0])
            # the smallest waiting deadline above now+EPS from the heap (entries of requests no longer waiting
            # and entries at or below now+EPS are dropped for good: the clock never moves backwards); same minimum
            _wh=self._gf21_wait_heap;_wl=self._gf21_wait_live;_lim=self.now+EPS
            while _wh and (_wh[0][1] not in _wl or _wh[0][0]<=_lim):heapq.heappop(_wh)
            if _wh:deadlines.append(_wh[0][0])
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
