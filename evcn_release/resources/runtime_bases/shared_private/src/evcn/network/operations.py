"""Utility load-shedding scheduler.

When slack-bus absorption exceeds ``slack_utilization_trigger_fraction`` of the
external-grid capacity for ``persistence_min`` minutes, the utility initiates a
rolling blackout in the lowest-priority district from
``shed_district_priority_order`` for ``shed_window_h`` hours. Shedding is
applied by adding that district to the current-time-step outage set, forcing
agents at or en route to that district into the same L1/L2/L3 blackout
behaviour as a primary outage.

Typical use:

    from evcn.network.operations import LoadSheddingState
    op = LoadSheddingState(config=scenario_cfg.get("grid_reactive", {}),
                           slack_capacity_mw=<ext_grid capacity>,
                           time_step_minutes=30)
    # after pp.runpp(net):
    active_shed_districts = op.update(net, day=d, hour_in_day=h)
    # merge active_shed_districts with scenario outage_districts_at(day, h)
    # to get the effective outage set for the next decision cycle.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from collections import deque
import pandas as pd

@dataclass
class LoadSheddingState:
    config: dict
    slack_capacity_mw: float
    time_step_minutes: int = 30

    # internal
    _overload_bins: int = 0
    _active_shed_district: int | None = None
    _shed_end_bin_global: int | None = None
    _next_priority_idx: int = 0
    _shed_log: list[dict] = field(default_factory=list)
    _reverse_flow_log: list[dict] = field(default_factory=list)  # reverse flow exceedances (no shed)
    # simulation.legacy_dev44_compat reproduces dev44 legacy exactly, including the abs() trigger
    dev44_compat: bool = False

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("load_shedding_enabled", False))

    @property
    def trigger_fraction(self) -> float:
        return float(self.config.get("slack_utilization_trigger_fraction", 0.95))

    @property
    def shed_window_bins(self) -> int:
        h = float(self.config.get("shed_window_h", 0.25))
        return max(1, int(round(h / (self.time_step_minutes / 60.0))))

    @property
    def priority_order(self) -> list[int]:
        # lowest priority first (first to shed)
        return list(self.config.get("shed_district_priority_order", [5, 6, 4, 2, 3]))

    @property
    def persistence_bins_required(self) -> int:
        # default: 5 min of overload => ~0 bins at 30-min step; force at least 1
        persistence_min = float(self.config.get("shed_trigger_persistence_min", 0.0))
        return max(0, int(round(persistence_min / float(self.time_step_minutes / 60.0))))

    def update(self, net, day: int, hour_in_day: float) -> set[int]:
        """Called once per bin after pp.runpp(). Returns the set of additionally
        blacked-out districts for this bin (empty when not shedding)."""
        if not self.enabled:
            return set()

        from evcn.simulation.gridfix7 import bins_per_day as _bpd  # one bin count
        global_bin = int(day) * _bpd(self.time_step_minutes) + int(round(hour_in_day * 60 / self.time_step_minutes))

        # If a shed window is currently active, check whether it should end
        if self._shed_end_bin_global is not None and global_bin >= self._shed_end_bin_global:
            self._active_shed_district = None
            self._shed_end_bin_global = None

        # If shedding is in-flight, just return the active district
        if self._active_shed_district is not None:
            return {int(self._active_shed_district)}

        # Otherwise evaluate the slack-overload trigger
        if not hasattr(net, "res_ext_grid") or net.res_ext_grid.empty:
            return set()
        # dev44 took abs() of the slack power, so a
        # reverse flow (slack absorbing surplus generation, p_mw < 0) counted as an overload. Shedding load cannot
        # relieve a reverse flow; it deepens it. Only an import overload (slack supplying more than
        # trigger_fraction x capacity) triggers a shed; a reverse flow exceedance is logged and sheds nothing.
        slack_p_mw = float(net.res_ext_grid["p_mw"].iloc[0])
        if self.dev44_compat:  # before and after comparison only (dev44 operations.py:85)
            slack_p_mw = abs(slack_p_mw)
        utilization = slack_p_mw / max(1e-9, float(self.slack_capacity_mw))
        if -utilization > self.trigger_fraction:
            self._reverse_flow_log.append({
                "day": int(day),
                "hour_in_day": float(hour_in_day),
                "slack_p_mw": slack_p_mw,
                "slack_utilization_signed": utilization,
                "trigger_fraction": self.trigger_fraction,
            })
        if utilization > self.trigger_fraction:
            self._overload_bins += 1
            if self._overload_bins > self.persistence_bins_required:
                # Initiate shed.
                # skip districts that are already
                # physically out-of-service (named outage). Shedding an
                # already-disconnected bus is a no-op — the bus was already
                # contributing zero to slack absorption, so the shed gives
                # no relief and just wastes the shed slot. A real DSO would
                # never re-shed an already-blacked-out feeder. We therefore
                # walk the priority ring forward until we find a district
                # whose bus is still in service. If none is available, we
                # return empty (no shed possible).
                order = self.priority_order
                if not order:
                    return set()
                bus_in_service = {}
                if hasattr(net, "bus") and not net.bus.empty:
                    for bus_idx in net.bus.index:
                        # Bus indices are 0-based; districts are 1-based.
                        district_id = int(bus_idx) + 1
                        bus_in_service[district_id] = bool(net.bus.loc[bus_idx, "in_service"])
                case_buses = net.get("_evcn_district_buses", {}) if hasattr(net, "get") else {}
                if case_buses:
                    bus_in_service = {int(d): any(bool(net.bus.loc[b, "in_service"]) for b in buses) for d, buses in case_buses.items()}
                district = None
                walked = 0
                while walked < len(order):
                    candidate = int(order[self._next_priority_idx % len(order)])
                    self._next_priority_idx += 1
                    walked += 1
                    if bus_in_service.get(candidate, True):
                        district = candidate
                        break
                if district is None:
                    # All priority districts are already outaged — no shed possible.
                    self._overload_bins = 0
                    return set()
                self._active_shed_district = district
                self._shed_end_bin_global = global_bin + self.shed_window_bins
                self._shed_log.append({
                    "day": int(day),
                    "hour_in_day": float(hour_in_day),
                    "shed_district": district,
                    "shed_window_h": float(self.config.get("shed_window_h", 0.25)),
                    "slack_utilization_at_trigger": utilization,
                    "reason": "slack_over_capacity",
                })
                self._overload_bins = 0
                return {district}
        else:
            self._overload_bins = 0
        return set()

    def flush(self, results_root: Path) -> None:
        columns = [
            "day",
            "hour_in_day",
            "shed_district",
            "shed_window_h",
            "slack_utilization_at_trigger",
            "reason",
        ]
        if any("trigger_value" in row for row in self._shed_log):  # voltage (p.u.) or loading at a stress trigger
            columns.append("trigger_value")
        df = pd.DataFrame(self._shed_log, columns=columns)
        out = Path(results_root) / "load_shed_events.csv"
        df.to_csv(out, index=False)
        if self._reverse_flow_log:  # legacy path has no grid control timeline; written only when non-empty
            pd.DataFrame(self._reverse_flow_log).to_csv(Path(results_root) / "reverse_flow_exceedances.csv", index=False)
