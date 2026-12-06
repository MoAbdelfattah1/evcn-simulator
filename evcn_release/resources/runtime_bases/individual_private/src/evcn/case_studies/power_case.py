"""Network/input adapters used by the single shared power-flow/control loop."""
from copy import deepcopy
from pathlib import Path
import math
import pandas as pd
import pandapower as pp
from evcn.config import project_root, resolve_path
from evcn.network.power_flow import create_rbts_power_network, apply_bus_outage, set_proportional_dispatch

class PowerCase:
    def __init__(self, config, profile):
        self.config = config
        self.power = config['power']
        self.berlin = config.get('network', {}).get('source') == 'berlin'
        self.profile = profile
        self.district_buses = {}
        self.district_loads = {}
        self.district_lines = {}
        self.district_trafos = {}  
        if self.berlin:
            self.template = pp.from_json(str(resolve_path(self.power['berlin_grid_json'], project_root())))
            nodes = pd.read_csv(resolve_path(config['network']['cache_dir'], project_root()) / 'district_nodes.csv', dtype={'pgr_id':str})
            pgr_to_d = {str(row.pgr_id).removesuffix('.0').zfill(4):int(row.district_id) for row in nodes.itertuples()}
            self.districts = sorted(set(pgr_to_d.values()))
            self.pgr_to_d = pgr_to_d
            self.profile_lookup = {}
            for row in profile.itertuples():
                key = str(row.pgr_id).removesuffix('.0').zfill(4)
                if key in pgr_to_d:self.profile_lookup[(pgr_to_d[key],int(row.bin_idx))] = float(row.base_load_mw)
            for idx,row in self.template.load.iterrows():
                name = str(row.get('name',''))
                if name.startswith('BASE_PGR_'):
                    d=pgr_to_d.get(name.replace('BASE_PGR_','').zfill(4))
                    if d is not None:
                        self.district_loads.setdefault(d,[]).append(int(idx));self.district_buses.setdefault(d,[]).append(int(row['bus']))
            missing=set(self.districts)-set(self.district_buses)
            if missing:raise ValueError(f'Berlin grid has no load-bus mapping for districts {sorted(missing)}')
            parents={int(t.lv_bus):int(t.hv_bus) for t in self.template.trafo.itertuples()}
            # positions of the transformers on each district load bus's chain up to the HV feeder (as the Paper-07
            # producer 2c, master._build_berlin_district_to_branches), so TLR can also be reported over lines + transformers.
            _lv_to_trafo_pos={int(t.lv_bus):pos for pos,t in enumerate(self.template.trafo.itertuples())}
            for d,buses in self.district_buses.items():
                _ts=set()
                for bus in buses:
                    b=int(bus);_seen=set()
                    while b in _lv_to_trafo_pos and b not in _seen:
                        _seen.add(b);_ts.add(_lv_to_trafo_pos[b]);b=parents[b]
                self.district_trafos[d]=sorted(_ts)
            for d,buses in self.district_buses.items():
                ancestors=set(buses)
                for bus in list(buses):
                    while bus in parents:
                        bus=parents[bus]
                        if bus in ancestors:break
                        ancestors.add(bus)
                self.district_lines[d]=[int(idx) for idx,row in self.template.line.iterrows() if int(row['to_bus']) in ancestors or int(row['from_bus']) in set(buses)]
            root_buses=set(int(b) for b in self.template.ext_grid.bus)
            feeder_capacity_mw=sum(math.sqrt(3.0)*float(self.template.bus.loc[int(row.from_bus), 'vn_kv'])*float(row.max_i_ka)*float(self.power['power_factor']) for row in self.template.line.itertuples() if int(row.from_bus) in root_buses)
            if feeder_capacity_mw <= 0:raise ValueError('Berlin grid has no rated supply feeder; set an explicit supply capacity')
            self.capacity_mw=float(self.power.get('supply_capacity_mw',feeder_capacity_mw))
        else:
            self.template=None
            self.districts=[int(d) for d in self.power['buses']]
            self.district_buses={d:[d-1] for d in self.districts}
            self.district_loads={d:[d-1] for d in self.districts}
            self.district_lines={d:[i for i,line in enumerate(self.power['lines'])if d in (int(line['from']),int(line['to']))]for d in self.districts}
            self.capacity_mw=sum(float(g['p_mw'])for g in self.power['generators'])
        self.bus_to_district={b:d for d,buses in self.district_buses.items()for b in buses}
        # Switch, default = reference configuration: how a district is disconnected by a scheduled outage or load shedding.
        #   'remove_bus' (published): the district's grid bus, its lines, load and generators leave service.
        #   'disconnect_load': only the district's load (and with it its chargers) is disconnected; the supply bus
        #   and the lines through it stay energised. On RBTS the bus is a bulk-supply point feeding a distribution
        #   system (Allan et al. 1991, doi:10.1109/59.76730), so losing a district's supply does not remove the
        #   transmission node; removing it leaves D4-D6 on the 250 km lines L2/L7 with no AC operating point.
        self.disconnection_mode=str(self.power.get('district_disconnection_mode','remove_bus'))
        if self.disconnection_mode not in ('remove_bus','disconnect_load'):raise ValueError(f"power.district_disconnection_mode must be 'remove_bus' or 'disconnect_load', got {self.disconnection_mode!r}")
        
        # or on the load still connected ('connected_load'), so the slack does not absorb the dispatched output of a
        # disconnected district (generation balances served load: Wood & Wollenberg 1996, Power Generation, Operation and Control).
        self.dispatch_basis=str(self.power.get('dispatch_basis','total_load'))
        if self.dispatch_basis not in ('total_load','connected_load'):raise ValueError(f"power.dispatch_basis must be 'total_load' or 'connected_load', got {self.dispatch_basis!r}")

    def dispatch_total(self,base,ev,disconnected):
        """Load the proportional dispatch is sized on (dev40-G2); 'total_load' reproduces the published sum."""
        total=sum(base.values())+sum(ev.values())
        if self.dispatch_basis=='connected_load':
            total-=sum(float(base[d])+float(ev[d]) for d in disconnected if d in base)
        return total

    def make_net(self):
        # build the RBTS network once and copy it, as the Berlin case already does; the copy
        # holds exactly the tables create_rbts_power_network builds (it was rebuilt at every solve).
        if not self.berlin and self.template is None:
            self.template=create_rbts_power_network(self.power)
        net=deepcopy(self.template)
        net['_evcn_district_buses']=self.district_buses
        return net

    def base_loads(self,time_bin):
        if self.berlin:
            missing=[d for d in self.districts if (d,int(time_bin)) not in self.profile_lookup]
            if missing:raise ValueError(f'Missing Berlin base-profile values in bin {time_bin}: {missing}')
            return {d:self.profile_lookup[d,int(time_bin)]for d in self.districts}
        row=self.profile.iloc[time_bin]
        return {d:float(row[f'bus_{d}_mw'])for d in self.districts}

    def set_loads(self,net,base,ev,reactive_multiplier):
        for d in self.districts:
            indices=self.district_loads[d]
            if len(indices)!=1:raise ValueError('Case adapter requires one aggregate base-load record per district')
            idx=indices[0];load=float(base[d])+float(ev[d]);net.load.loc[idx,'p_mw']=load;net.load.loc[idx,'q_mvar']=load*reactive_multiplier

    def dispatch(self,net,total):
        if not self.berlin:set_proportional_dispatch(net,float(total),self.power)

    def apply_outage(self,net,district):
        if district not in self.district_buses:raise ValueError(f'Unknown outage district: {district}')
        if self.disconnection_mode=='disconnect_load':  # load (and chargers) off, bus and branches energised
            net.load.loc[net.load.bus.isin(set(self.district_buses[district])),'in_service']=False;return
        if not self.berlin:
            apply_bus_outage(net,self.power,outage_bus_id=district,allow_slack_reassignment=bool(self.power.get('allow_slack_reassignment',False)));return
        buses=set(self.district_buses[district])
        if buses & set(int(b)for b in net.ext_grid.bus):raise ValueError('Outage would disconnect the external supply bus')
        net.bus.loc[list(buses),'in_service']=False
        net.load.loc[net.load.bus.isin(buses),'in_service']=False
        net.line.loc[net.line.from_bus.isin(buses)|net.line.to_bus.isin(buses),'in_service']=False
        net.trafo.loc[net.trafo.hv_bus.isin(buses)|net.trafo.lv_bus.isin(buses),'in_service']=False
