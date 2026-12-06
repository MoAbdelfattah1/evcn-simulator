"""Elapsed-time grid controls for the chronological engine.

Persistence and action windows use explicit hours internally. Legacy ambiguous
``*_min`` input fields are migrated as their former *implemented* hour values;
the resolved minute values are written to the run configuration. New inputs use
``relay_trip_persistence_minutes`` and ``shed_trigger_persistence_minutes``.
"""
from __future__ import annotations
from collections import defaultdict
import math
import numpy as np
import pandas as pd
import pandapower.topology as topology
from evcn.case_studies.power_case import PowerCase
from evcn.simulation.outage import outage_districts_at
from evcn.qos.basic_metrics import calculate_nvd_both

EPS=1e-9

class CausalGrid:
    """Couple chronological charging loads to power-flow and supply-state updates.

    Track scheduled outages, protective relays and configured shedding rules;
    expose the current supply state to charging events on the same clock.
    """
    def __init__(self,config,profile,solve,*,power_load_weight=1.):
        self.config=config;self.case=PowerCase(config,profile);self.solve=solve
        self.dt=float(config['simulation']['time_step_minutes'])/60.
        self.weight=float(power_load_weight);self.cfg=config.get('grid_reactive',{})
        self.relay=config['_relay_state'];self.shed=config['_shed_state']
        self.relay_since={};self.shed_since=None;self.shed_end=None
        self.scheduled=set();self.relay_dead=set();self.blocked=set()
        self.records=[];self.intervals=[];self.sequence=0;self.now=0.
        self.relay_delay=self._duration('relay_trip_persistence_minutes','relay_trip_persistence_min',30.)
        self.shed_delay=self._duration('shed_trigger_persistence_minutes','shed_trigger_persistence_min',0.)
        if float(self.cfg.get('shed_window_h',.25))<=0:raise ValueError('shed_window_h must be positive')
        self.shed_mode=str(self.cfg.get('shed_trigger_mode','slack')).lower()  # 'slack' (published) | 'stress'
        if self.shed_mode not in ('slack','stress'):raise ValueError("grid_reactive.shed_trigger_mode must be 'slack' or 'stress'")
        self.last_signature=None;self.last_snapshot=None;self.baseline_cache={};self.solver_calls=0
        config['execution_semantics']={'engine':'chronological_events_v1','relay_trip_persistence_minutes':60*self.relay_delay,'shed_trigger_persistence_minutes':60*self.shed_delay,'shed_window_h':float(self.cfg.get('shed_window_h',.25)),'control_evaluation':'at actual load, scheduled-outage, expiry and persistence-boundary events; re-solve before delivery','power_bin_reporting':'duration-weighted observed states','legacy_ambiguous_persistence_fields':'migrated from historically implemented hours when explicit minute field absent'}

    def _duration(self,new,old,default_minutes):
        minutes=float(self.cfg[new]) if new in self.cfg else 60.*float(self.cfg[old]) if old in self.cfg else default_minutes
        if minutes<0 or not math.isfinite(minutes):raise ValueError(f'Invalid {new}')
        return minutes/60.

    def _calendar(self,t):
        d=int(math.floor((t+EPS)/24.))+1;return d,t-(d-1)*24.

    def advance_clock(self,t):
        self.now=t;day,hour=self._calendar(t)
        before=(tuple(sorted(self.scheduled)),tuple(sorted(self.relay._tripped)),self.shed._active_shed_district)
        self.scheduled=outage_districts_at(day,hour,self.config.get('outage',{}))
        if self.shed_end is not None and t>=self.shed_end-EPS:
            self._record(t,'shed_end',district_id=self.shed._active_shed_district)
            self.shed._active_shed_district=None;self.shed_end=None;self.shed_since=None
        reset=float(self.cfg.get('relay_reset_after_h',0.) or 0.)
        if reset>0:
            for lid,start in list(self.relay._trip_time_h.items()):
                if t>=start+reset-EPS:
                    self.relay._tripped.discard(lid);self.relay._trip_time_h.pop(lid,None);self.relay_since.pop(lid,None)
                    self.relay._reset_log.append({'line_id':lid,'line_name':'','day':day,'hour_in_day':hour,'trip_age_h':t-start})
                    self._record(t,'relay_reset',line_id=lid)
        after=(tuple(sorted(self.scheduled)),tuple(sorted(self.relay._tripped)),self.shed._active_shed_district)
        if before!=after:
            net,_,_=self._net(t,{})
            self.relay_dead=self._isolation(net)
        self._publish()

    def _record(self,t,kind,**kw):
        self.sequence+=1;self.records.append({'sequence':self.sequence,'absolute_time_h':float(t),'event':kind,**kw})

    def _publish(self):
        self.blocked=set(self.scheduled)|set(self.relay_dead)
        if self.shed._active_shed_district is not None:self.blocked.add(int(self.shed._active_shed_district))
        self.config['_relay_voltage_isolated_districts']=set(self.relay_dead)
        self.config['_relay_isolated_by_bin']={}
        self.config['_causal_live_blocked']=set(self.blocked)

    def block_reason(self,d):
        if d in self.scheduled:return 'scheduled_outage'
        if d==self.shed._active_shed_district:return 'load_shedding'
        return 'relay_isolation'

    def _net(self,t,loads,*,baseline=False):
        day,hour=self._calendar(t);time_bin=min(int(hour/self.dt+EPS),round(24/self.dt)-1)
        net=self.case.make_net();base=self.case.base_loads(time_bin)
        ev={d:0. if baseline else float(loads.get(d,0.))*self.weight for d in self.case.districts}
        rm=math.tan(math.acos(float(self.config['power']['power_factor'])))
        off=set(self.scheduled)
        if self.shed._active_shed_district is not None:off.add(int(self.shed._active_shed_district))
        self.case.set_loads(net,base,ev,rm);self.case.dispatch(net,self.case.dispatch_total(base,ev,off))  # dev40-G2; 'total_load' = published sum
        for d in off:self.case.apply_outage(net,d)
        for lid in self.relay._tripped:
            if lid in net.line.index:net.line.loc[lid,'in_service']=False
        return net,base,ev

    def _stress_pick(self,net):
        """Most stressed connected district as (district, reason, value), or (None, None, None)."""
        v_thr=float(self.cfg.get('shed_voltage_trigger_pu',.90));l_thr=100.*float(self.cfg.get('shed_tlr_trigger_fraction',1.))
        worst_v=None;worst_l=None
        for d in self.case.districts:
            if d in self.blocked:continue
            for b in self.case.district_buses[d]:
                if b not in net.res_bus.index or not bool(net.bus.loc[b,'in_service']):continue
                v=float(net.res_bus.loc[b,'vm_pu'])
                if math.isfinite(v) and v>EPS and v<v_thr and (worst_v is None or v<worst_v[0]):worst_v=(v,d)
            for i in self.case.district_lines.get(d,[]):
                if i not in net.res_line.index or not bool(net.line.loc[i,'in_service']):continue
                l=float(net.res_line.loc[i,'loading_percent'])
                if math.isfinite(l) and l>l_thr and (worst_l is None or l>worst_l[0]):worst_l=(l,d)
        if worst_v is not None:return worst_v[1],'voltage_stress',worst_v[0]
        if worst_l is not None:return worst_l[1],'thermal_stress',worst_l[0]/100.
        return None,None,None

    def _isolation(self,net):
        if not self.relay._tripped:return set()
        slacks=set(int(b) for b in net.ext_grid.bus.tolist())
        if len(net.gen):slacks|=set(int(b) for b in net.gen.bus.tolist())
        off=set(int(b) for b in topology.unsupplied_buses(net,slacks=slacks))
        saved={lid:bool(net.line.loc[lid,'in_service']) for lid in self.relay._tripped if lid in net.line.index}
        for lid in saved:net.line.loc[lid,'in_service']=True
        otherwise=set(int(b) for b in topology.unsupplied_buses(net,slacks=slacks))
        for lid,value in saved.items():net.line.loc[lid,'in_service']=value
        marginal=off-otherwise
        return {d for d,buses in self.case.district_buses.items() if buses and all(int(b) in marginal for b in buses)}

    def resolve(self,t,loads,*,observed_interval=None,allow_controls=True):
        signature=(int(t/self.dt+EPS),tuple(sorted((int(d),round(v,12))for d,v in loads.items())),tuple(sorted(self.scheduled)),tuple(sorted(self.relay._tripped)),self.shed._active_shed_district)
        # A persistence timer can be due even when no load changed.
        timer_due=any(t>=v+self.relay_delay-EPS for v in self.relay_since.values()) or (self.shed_since is not None and t>=self.shed_since+self.shed_delay-EPS)
        if observed_interval is None and signature==self.last_signature and not timer_due:return self.last_snapshot
        day,hour=self._calendar(t)
        source_t=t if observed_interval is None else observed_interval[0]
        observation_start=t if observed_interval is None else observed_interval[0]
        net,base,ev=self._net(source_t,loads);vm,line,mode=self.solve(net);self.solver_calls+=1
        self._record(t,'pre_control_solve',solver=mode,ev_load_mw=sum(ev.values()),tripped_lines=sorted(self.relay._tripped))
        if observed_interval is not None:
            self.observed_snapshot=self._snapshot(net,base,ev,vm,line,mode,source_t)
            self.records[-1].update(observation_start_h=observed_interval[0],observation_end_h=observed_interval[1],load_basis='measured interval mean')
        changed=False
        if self.relay.enabled and allow_controls:
            threshold=100.*float(self.cfg.get('relay_current_trip_fraction',1.2))
            for lid,row in net.res_line.iterrows():
                lid=int(lid)
                if lid in self.relay._tripped:continue
                loading=float(row.get('loading_percent',0.))
                if math.isfinite(loading) and loading>threshold:
                    self.relay_since.setdefault(lid,observation_start)
                    if t>=self.relay_since[lid]+self.relay_delay-EPS:
                        self.relay._tripped.add(lid);self.relay._trip_time_h[lid]=t
                        self.relay._trip_log.append({'line_id':lid,'line_name':str(net.line.loc[lid,'name']),'day':day,'hour_in_day':hour,'loading_percent_at_trip':loading,'persistence_bins_elapsed':(t-self.relay_since[lid])/self.dt,'persistence_elapsed_h':t-self.relay_since[lid]})
                        self._record(t,'relay_trip',line_id=lid,loading_percent=loading,persistence_elapsed_h=t-self.relay_since[lid]);self.relay_since.pop(lid,None);changed=True
                else:self.relay_since.pop(lid,None)
        if changed:
            net,base,ev=self._net(source_t,loads);vm,line,mode=self.solve(net);self.solver_calls+=1
            self._record(t,'post_relay_solve',solver=mode,tripped_lines=sorted(self.relay._tripped))
        self.relay_dead=self._isolation(net);self._publish()
        if self.shed.enabled and self.shed._active_shed_district is None and allow_controls and self.shed_mode=='stress':
            # stress-triggered shedding (the Berlin engine line's shed_trigger_mode 'stress'). The most
            # stressed connected district is shed: lowest bus voltage below shed_voltage_trigger_pu (undervoltage load
            # shedding, Taylor 1992, doi:10.1109/61.127040), else highest line loading above shed_tlr_trigger_fraction.
            pick,reason,value=self._stress_pick(net)
            if pick is not None:
                self.shed_since=observation_start if self.shed_since is None else self.shed_since
                if t>=self.shed_since+self.shed_delay-EPS:
                    d=pick;self.shed._active_shed_district=d;self.shed_end=t+float(self.cfg.get('shed_window_h',.25));self.shed_since=None
                    self.shed._shed_log.append({'day':day,'hour_in_day':hour,'shed_district':d,'shed_window_h':self.shed_end-t,'slack_utilization_at_trigger':float('nan'),'reason':reason,'trigger_value':value})
                    self._record(t,'shed_start',district_id=d,reason=reason,trigger_value=value,end_absolute_h=self.shed_end)
                    self._publish();net,base,ev=self._net(source_t,loads);vm,line,mode=self.solve(net);self.solver_calls+=1
                    self._record(t,'post_shed_solve',solver=mode,district_id=d);changed=True
            else:self.shed_since=None
        if self.shed.enabled and self.shed._active_shed_district is None and allow_controls and self.shed_mode=='slack':
            slack=abs(float(net.res_ext_grid.p_mw.iloc[0])) if len(net.res_ext_grid) else 0.
            util=slack/max(EPS,self.shed.slack_capacity_mw)
            if math.isfinite(util) and util>float(self.cfg.get('slack_utilization_trigger_fraction',.95)):
                self.shed_since=observation_start if self.shed_since is None else self.shed_since
                if t>=self.shed_since+self.shed_delay-EPS:
                    order=self.shed.priority_order
                    for _ in order:
                        d=int(order[self.shed._next_priority_idx%len(order)]);self.shed._next_priority_idx+=1
                        if d in self.case.districts and d not in self.blocked:
                            self.shed._active_shed_district=d;self.shed_end=t+float(self.cfg.get('shed_window_h',.25));self.shed_since=None
                            self.shed._shed_log.append({'day':day,'hour_in_day':hour,'shed_district':d,'shed_window_h':self.shed_end-t,'slack_utilization_at_trigger':util,'reason':'slack_over_capacity'})
                            self._record(t,'shed_start',district_id=d,slack_utilization=util,end_absolute_h=self.shed_end)
                            self._publish();net,base,ev=self._net(source_t,loads);vm,line,mode=self.solve(net);self.solver_calls+=1
                            self._record(t,'post_shed_solve',solver=mode,district_id=d);changed=True;break
            else:self.shed_since=None
        self.relay_dead=self._isolation(net);self._publish()
        snapshot=self._snapshot(net,base,ev,vm,line,mode,source_t)
        self.last_signature=(int(t/self.dt+EPS),signature[1],tuple(sorted(self.scheduled)),tuple(sorted(self.relay._tripped)),self.shed._active_shed_district)
        self.last_snapshot=snapshot
        return snapshot

    def _snapshot(self,net,base,ev,vm,line,mode,source_t):
        baseline_key=(int((source_t%24.)/self.dt+EPS),tuple(sorted(self.scheduled)),tuple(sorted(self.relay._tripped)),self.shed._active_shed_district)
        if baseline_key not in self.baseline_cache:
            base_net,_,_=self._net(source_t,{},baseline=True);base_vm,_,base_mode=self.solve(base_net);self.solver_calls+=1
            self.baseline_cache[baseline_key]=(list(base_vm),base_mode)
        base_vm,base_mode=self.baseline_cache[baseline_key]
        _tr=[]  # transformer loading (percent) of the solved net, positional as net.trafo
        try:
            if getattr(net,'res_trafo',None) is not None and len(net.res_trafo) and 'loading_percent' in net.res_trafo:
                _tr=[float(x) for x in net.res_trafo['loading_percent'].tolist()]
        except Exception:
            _tr=[]
        snapshot={'vm':list(vm),'base_vm':list(base_vm),'line':list(line),'trafo':_tr,'mode':mode,'base_mode':base_mode,'base':{d:0. if d in self.blocked else float(base[d]) for d in self.case.districts},'ev':{d:0. if d in self.blocked else float(ev[d]) for d in self.case.districts},'outage':bool(self.scheduled),'blocked':sorted(self.blocked)}
        return snapshot

    def next_transition(self,t):
        values=[(math.floor((t+EPS)/self.dt)+1)*self.dt]
        cfg=self.config.get('outage',{})
        if cfg.get('enabled'):
            start=(int(cfg['injection_day'])-1)*24.+float(cfg['outage_start_hour']);values.extend([start,start+float(cfg['outage_duration_h'])])
        if self.shed_end is not None:values.append(self.shed_end)
        values.extend(v+self.relay_delay for v in self.relay_since.values())
        if self.shed_since is not None:values.append(self.shed_since+self.shed_delay)
        reset=float(self.cfg.get('relay_reset_after_h',0.) or 0.)
        if reset>0:values.extend(v+reset for v in self.relay._trip_time_h.values())
        return min(v for v in values if v>t+EPS)

    def integrate(self,start,end,snapshot,*,loads=None):
        if snapshot is not None:self.intervals.append((float(start),float(end),snapshot))

    def day_frames(self,day,day_type):
        rows=[];brows=[];lrows=[];n=round(24/self.dt)
        for tb in range(n):
            begin=(day-1)*24.+tb*self.dt;end=begin+self.dt
            pieces=[(max(0.,min(b,end)-max(a,begin)),s)for a,b,s in self.intervals if a<end-EPS and b>begin+EPS]
            if not pieces:continue
            base={d:sum(w*s['base'][d] for w,s in pieces)/self.dt for d in self.case.districts}
            ev={d:sum(w*s['ev'][d] for w,s in pieces)/self.dt for d in self.case.districts}
            modes={s['mode'] for _,s in pieces};mode='ac' if modes=={'ac'} else '+'.join(sorted(modes))
            bmodes={s['base_mode'] for _,s in pieces};bmode='ac' if bmodes=={'ac'} else '+'.join(sorted(bmodes))
            bus_nvd=defaultdict(lambda:defaultdict(float))
            for w,s in pieces:
                for b,d in self.case.bus_to_district.items():
                    sv=float(s['vm'][b]);bv=float(s['base_vm'][b]);sv=sv if math.isfinite(sv) else 0.;bv=bv if math.isfinite(bv) and abs(bv)>EPS else 1.
                    vals=calculate_nvd_both(sv,bv,undervoltage_threshold_pu=float(self.config['power'].get('undervoltage_threshold_pu',.9)))
                    for k,v in vals.items():bus_nvd[b][k]+=w*float(v)/self.dt
            total=sum(base.values())+sum(ev.values())
            for d in self.case.districts:
                energized_fraction=sum(w for w,s in pieces if d not in s['blocked'] and all(math.isfinite(float(s['vm'][b])) and float(s['vm'][b])>EPS for b in self.case.district_buses[d]))/self.dt
                # in disconnect_load mode the dark district's supply node stays energised, so its grid
                # values are valid wherever the AC power flow solved; energized_fraction (customers supplied) is unchanged
                if self.case.disconnection_mode=='disconnect_load':
                    grid_ok=sum(w for w,s in pieces if all(math.isfinite(float(s['vm'][b])) and float(s['vm'][b])>EPS for b in self.case.district_buses[d]))/self.dt
                else:grid_ok=energized_fraction
                validity={'energized_fraction':energized_fraction,'nvd_valid':grid_ok>=1.-EPS,'tlr_valid':grid_ok>=1.-EPS}
                nvd={key:max(bus_nvd[b][key]for b in self.case.district_buses[d])for key in ['nvd_abs','nvd_delta','nvd_below_floor','nvd_paper']}
                tlr=sum(w*max([float(s['line'][i])/100. if math.isfinite(float(s['line'][i]))else 0. for i in self.case.district_lines[d]] or [0.])for w,s in pieces)/self.dt
                _dtr=getattr(self.case,'district_trafos',{}).get(d,[])  # lines + transformers (Paper-07 producer definition); tlr above unchanged
                tlr_incl=sum(w*max([float(s['line'][i])/100. if math.isfinite(float(s['line'][i]))else 0. for i in self.case.district_lines[d]]
                                  +[float(s['trafo'][j])/100. if j<len(s.get('trafo',[])) and math.isfinite(float(s['trafo'][j])) else 0. for j in _dtr] or [0.])for w,s in pieces)/self.dt
                rows.append({'day':day,'day_type':day_type,'district_id':d,'time_bin':tb,'hour_of_day':tb*self.dt,'base_load_mw':base[d],'ev_load_mw':ev[d],'total_load_mw':base[d]+ev[d],'system_base_load_mw':sum(base.values()),'system_ev_load_mw':sum(ev.values()),'system_total_load_mw':total,'generation_capacity_mw':self.case.capacity_mw,'generation_headroom_mw':self.case.capacity_mw-total,'over_generation_limit':total>self.case.capacity_mw+EPS,'outage_active':any(s['outage']for _,s in pieces),**nvd,**validity,'tlr':tlr,'tlr_incl_transformers':tlr_incl,'nvd_delta_censored':(nvd['nvd_delta'] if validity['nvd_valid'] else float('nan')),'nvd_abs_censored':(nvd['nvd_abs'] if validity['nvd_valid'] else float('nan')),'power_flow_mode':mode,'base_power_flow_mode':bmode})
            for idx in range(len(pieces[0][1]['vm'])):
                avg=lambda key:sum(w*(float(s[key][idx])if math.isfinite(float(s[key][idx]))else 0.)for w,s in pieces)/self.dt
                brows.append({'day':day,'time_bin':tb,'bus_id':idx+1,'vm_pu':avg('vm'),'base_vm_pu':avg('base_vm'),'power_flow_mode':mode,'base_power_flow_mode':bmode})
            for idx in range(len(pieces[0][1]['line'])):
                value=sum(w*(float(s['line'][idx])if math.isfinite(float(s['line'][idx]))else 0.)for w,s in pieces)/self.dt
                lrows.append({'day':day,'time_bin':tb,'line_id':str(self.case.template.line.loc[idx,'name'])if self.case.berlin else self.config['power']['lines'][idx]['name'],'loading_percent':value,'tlr':value/100.,'power_flow_mode':mode})
        return pd.DataFrame(rows),pd.DataFrame(brows),pd.DataFrame(lrows)
