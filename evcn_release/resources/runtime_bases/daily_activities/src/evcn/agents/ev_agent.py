from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

@dataclass
class EVAgentState:
    agent_id: int
    occupation: str
    vehicle_class: str
    vehicle_model: str
    soc_floor_percent: float
    battery_capacity_kwh: float
    energy_consumption_kwh_100km: float
    max_charge_power_dc_kw: float
    max_charge_power_ac_kw: float
    home_node: int
    home_district: int
    work_node: int | None
    work_district: int | None
    shop_node: int
    shop_district: int
    has_home_charging: bool
    has_work_charging: bool
    current_soc_percent: float
    home_charging_trigger_soc_percent: float = 70.0

    @classmethod
    def from_record(
        cls,
        row: pd.Series,
        legacy_uniform_battery_kwh: float | None = None,
        legacy_uniform_dc_power_kw: float | None = None,
    ) -> "EVAgentState":
        work_node = None if pd.isna(row["work_node"]) else int(row["work_node"])
        work_district = None if pd.isna(row["work_district"]) else int(row["work_district"])
        battery_capacity_kwh = (
            float(legacy_uniform_battery_kwh)
            if legacy_uniform_battery_kwh is not None
            else float(row["battery_capacity_kwh"])
        )
        max_charge_power_dc_kw = (
            float(legacy_uniform_dc_power_kw)
            if legacy_uniform_dc_power_kw is not None
            else float(row["max_charge_power_dc_kw"])
        )
        trigger = 70.0
        if "home_charging_trigger_soc_percent" in row and not pd.isna(row["home_charging_trigger_soc_percent"]):
            trigger = float(row["home_charging_trigger_soc_percent"])
        return cls(
            agent_id=int(row["agent_id"]),
            occupation=str(row["occupation"]),
            vehicle_class=str(row["vehicle_class"]),
            vehicle_model=str(row["vehicle_model"]),
            soc_floor_percent=float(row["soc_floor_percent"]),
            battery_capacity_kwh=battery_capacity_kwh,
            energy_consumption_kwh_100km=float(row["energy_consumption_kwh_100km"]),
            max_charge_power_dc_kw=max_charge_power_dc_kw,
            max_charge_power_ac_kw=float(row["max_charge_power_ac_kw"]),
            home_node=int(row["home_node"]),
            home_district=int(row["home_district"]),
            work_node=work_node,
            work_district=work_district,
            shop_node=int(row["shop_node"]),
            shop_district=int(row["shop_district"]),
            has_home_charging=bool(row["has_home_charging"]),
            has_work_charging=bool(row["has_work_charging"]),
            current_soc_percent=float(row["initial_soc"]),
            home_charging_trigger_soc_percent=float(trigger),
        )

    def node_for_label(self, label: str) -> int:
        if label == "H":
            return self.home_node
        if label == "W":
            if self.work_node is None:
                raise ValueError(f"Agent {self.agent_id} has no work node for a work-labelled trip.")
            return int(self.work_node)
        if label == "O":
            return self.shop_node
        raise ValueError(f"Unknown location label: {label}")

    def district_for_label(self, label: str) -> int:
        if label == "H":
            return self.home_district
        if label == "W":
            if self.work_district is None:
                raise ValueError(f"Agent {self.agent_id} has no work district for a work-labelled trip.")
            return int(self.work_district)
        if label == "O":
            return self.shop_district
        raise ValueError(f"Unknown location label: {label}")
