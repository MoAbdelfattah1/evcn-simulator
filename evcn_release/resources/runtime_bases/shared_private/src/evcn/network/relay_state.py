"""Line-overcurrent protective-relay trip model.

After each power-flow solve, any line whose ``loading_percent`` stays above the
configured trip fraction for ``relay_trip_persistence_min`` hours (tracked as
consecutive time bins at the configured step) is taken out of service. Without
``relay_reset_after_h`` it stays out for the remainder of the scenario (a static
latch: the breaker requires a manual reclose). With ``relay_reset_after_h`` the
line is put back into service unconditionally after that time (gridfix3: see
``reset_after_h``).
Tripped lines are appended to ``relay_trips.csv`` under the scenario output
directory.

Typical use:

    from evcn.network.relay_state import RelayState
    state = RelayState(config=scenario_cfg.get("grid_reactive", {}),
                       time_step_minutes=30)
    # after pp.runpp(net):
    state.update_and_trip(net, day=d, hour=h, scenario_output_dir=results_root)
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
import pandas as pd

@dataclass
class RelayState:
    """Track protective-relay persistence, trips and configured resets for network equipment."""
    config: dict
    time_step_minutes: int = 30
    _persistence_bins: dict[int, int] = field(default_factory=dict)
    _tripped: set[int] = field(default_factory=set)
    _trip_log: list[dict] = field(default_factory=list)
    _trip_time_h: dict[int, float] = field(default_factory=dict)
    _reset_log: list[dict] = field(default_factory=list)
    # transformer relays (chronological grid only), same trip and reset rule as lines.
    _tripped_trafos: set[int] = field(default_factory=set)
    _trafo_trip_time_h: dict[int, float] = field(default_factory=dict)

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("relay_trip_enabled", False))

    @property
    def trip_fraction(self) -> float:
        # 1.20 = trip at 120 % of max_i_ka
        return float(self.config.get("relay_current_trip_fraction", 1.20))

    @property
    def persistence_bins_required(self) -> int:
        persistence_min = float(self.config.get("relay_trip_persistence_min", 0.5))
        return max(1, int(round(persistence_min / float(self.time_step_minutes / 60.0))))

    @property
    def reset_after_h(self) -> float:
        """Return the delay in hours before an automatic relay reset is attempted.

        None, a negative value or an omitted setting means no reset: the relay stays
        latched, providing the worst-case bound. Configured reset times are sensitivity
        assumptions; they are not established German DSO values.

        The reset is unconditional in both this method and
        causal_grid.CausalGrid.advance_clock: the line is re-energised without a
        projected-load test. If overload persists, trip persistence starts again and
        the relay can trip again. This represents automatic reclosing after a dead
        time, followed by protection if the condition persists (IEEE C37.104-2022,
        Guide for Automatic Reclosing on AC Distribution and Transmission Lines).
        """
        v = self.config.get("relay_reset_after_h")
        if v is None:
            return float("inf")
        try:
            f = float(v)
        except (TypeError, ValueError):
            return float("inf")
        if f <= 0:
            return float("inf")
        return f

    def update_and_trip(self, net, day: int, hour_in_day: float, results_root: Path | None = None) -> set[int]:
        """Inspect line loadings, update persistence, trip offenders, and
        attempt automatic reset of any latched relay that has been tripped
        for at least ``reset_after_h`` hours.

        Returns the set of newly-tripped line indices this step (possibly empty).
        """
        if not self.enabled:
            return set()
        if not hasattr(net, "res_line") or net.res_line.empty:
            return set()

        now_t_h = float((day - 1) * 24 + hour_in_day)

        # Step A: try to reset any line that was tripped >= reset_after_h ago,
        # provided the projected loading is below the trip threshold. We use
        # the *most recent* observed loading from net.res_line if the line is
        # still energised in the trip log (it's already out_of_service so its
        # res_line entry is zero). Conservative approach: bring the line back
        # in_service for the next bin and let the relay logic re-trip on the
        # next overload.
        if self.reset_after_h != float("inf") and self._tripped:
            to_clear = []
            for idx in list(self._tripped):
                t_trip = self._trip_time_h.get(idx)
                if t_trip is None:
                    continue
                age_h = now_t_h - t_trip
                if age_h >= self.reset_after_h:
                    # Restore the line; the protection logic will re-trip on
                    # the next bin if the underlying overload is still present.
                    net.line.loc[idx, "in_service"] = True
                    self._reset_log.append({
                        "line_id": int(idx),
                        "line_name": str(net.line.loc[idx, "name"]) if "name" in net.line.columns else "",
                        "day": int(day),
                        "hour_in_day": float(hour_in_day),
                        "trip_age_h": float(age_h),
                    })
                    to_clear.append(idx)
            for idx in to_clear:
                self._tripped.discard(idx)
                self._trip_time_h.pop(idx, None)
                self._persistence_bins.pop(idx, None)

        newly_tripped: set[int] = set()
        trip_threshold_pct = 100.0 * self.trip_fraction  # loading_percent is already %
        for idx, row in net.res_line.iterrows():
            if idx in self._tripped:
                continue
            loading = float(row.get("loading_percent", 0.0))
            if loading > trip_threshold_pct:
                self._persistence_bins[idx] = self._persistence_bins.get(idx, 0) + 1
                if self._persistence_bins[idx] >= self.persistence_bins_required:
                    self._tripped.add(idx)
                    self._trip_time_h[idx] = now_t_h
                    net.line.loc[idx, "in_service"] = False
                    newly_tripped.add(idx)
                    self._trip_log.append({
                        "line_id": int(idx),
                        "line_name": str(net.line.loc[idx, "name"]) if "name" in net.line.columns else "",
                        "day": int(day),
                        "hour_in_day": float(hour_in_day),
                        "loading_percent_at_trip": loading,
                        "persistence_bins_elapsed": self._persistence_bins[idx],
                    })
            else:
                # Loading dropped — reset persistence counter
                self._persistence_bins.pop(idx, None)
        return newly_tripped

    def flush(self, results_root: Path) -> None:
        """Write relay event logs, including empty files to avoid stale rerun logs."""
        trip_columns = [
            "line_id",
            "line_name",
            "day",
            "hour_in_day",
            "loading_percent_at_trip",
            "persistence_bins_elapsed",
        ]
        reset_columns = ["line_id", "line_name", "day", "hour_in_day", "trip_age_h"]
        if any("element" in row for row in self._trip_log + self._reset_log):
            # transformer trips present; the extra columns appear only then, so runs without
            # transformer trips keep the dev44 file layout byte for byte.
            trip_columns = trip_columns + ["element", "trafo_id"]
            reset_columns = reset_columns + ["element", "trafo_id"]
        trips = pd.DataFrame(self._trip_log, columns=trip_columns)
        resets = pd.DataFrame(self._reset_log, columns=reset_columns)
        if "element" in trip_columns:
            trips["element"] = trips["element"].fillna("line")
            resets["element"] = resets["element"].fillna("line")
        trips.to_csv(
            Path(results_root) / "relay_trips.csv",
            index=False,
        )
        resets.to_csv(
            Path(results_root) / "relay_resets.csv",
            index=False,
        )

    @property
    def tripped_line_ids(self) -> set[int]:
        return set(self._tripped)
