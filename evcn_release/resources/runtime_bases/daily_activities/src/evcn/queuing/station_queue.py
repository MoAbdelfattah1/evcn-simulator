from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from evcn.queuing.erlang import erlang_b, erlang_c
from evcn._pa_toggles import A1 as _PA_A1

@dataclass
class StationQueue:
    station_id: int
    node_id: int
    num_chargers: int
    arrival_rate_per_h: float
    service_rate_per_h: float
    current_queue_length: int = 0
    arrival_times_h: list[float] = field(default_factory=list)
    service_durations_h: list[float] = field(default_factory=list)
    # PA A1: a SORTED shadow of arrival_times_h. arrival_times_h is appended in
    # agent id order (not arrival time order), but _refresh_queue_state_for_time
    # only needs the COUNT of arrivals <= current_time_h, which is order
    # independent. Kept in rule step: the only writers of arrival_times_h in this
    # engine are record_arrival (append) and reset_daily_statistics (clear).
    _sorted_arrivals_h: list[float] = field(default_factory=list)

    def offered_load_erlangs(self) -> float:
        if self.service_rate_per_h <= 0.0:
            raise ValueError("service_rate_per_h must be positive.")
        return float(self.arrival_rate_per_h / self.service_rate_per_h)

    def blocking_probability(self) -> float:
        return erlang_b(self.num_chargers, self.offered_load_erlangs())

    def waiting_probability(self) -> float:
        return erlang_c(self.num_chargers, self.offered_load_erlangs())

    def record_arrival(self, time_h: float, service_duration_h: float | None = None) -> None:
        t = float(time_h)
        self.arrival_times_h.append(t)
        if _PA_A1:
            bisect.insort(self._sorted_arrivals_h, t)
        if service_duration_h is not None:
            self.service_durations_h.append(float(service_duration_h))
        self.current_queue_length += 1

    def count_arrivals_le(self, current_time_h: float) -> int:
        """PA A1: exact count of recorded arrivals with t <= current_time_h
        (== sum(1 for t in arrival_times_h if t <= current); order independent)."""
        return bisect.bisect_right(self._sorted_arrivals_h, float(current_time_h))

    def reset_daily_statistics(self) -> None:
        self.arrival_times_h.clear()
        self._sorted_arrivals_h.clear()
        self.service_durations_h.clear()
        self.current_queue_length = 0

    def record_departure(self) -> None:
        if self.current_queue_length <= 0:
            raise ValueError("Cannot record a departure from an empty queue.")
        self.current_queue_length -= 1

    def query_state(self) -> dict:
        return {
            "station_id": self.station_id,
            "node_id": self.node_id,
            "num_chargers": self.num_chargers,
            "arrival_rate_per_h": float(self.arrival_rate_per_h),
            "service_rate_per_h": float(self.service_rate_per_h),
            "current_queue_length": int(self.current_queue_length),
            "blocking_probability": float(self.blocking_probability()),
            "waiting_probability": float(self.waiting_probability()),
        }
