"""PA A5: pandapower net built once per generation (day), deep copied per use.

The unmodified engine rebuilds the RBTS net from scratch TWICE per time bin
(master._run_daily_power_flow: scenario_net + base_net), i.e. 96 builds per day with
30 minute bins, although the topology is static within a day. Only loads, dispatch,
in_service flags and ext_grid.bus change per bin, and the master sets all of those
AFTER the build.

Clone mode (the only mode used here): one true build per generation key (the day
index; the master's per day power_cfg is a fresh deepcopy, so the day index is the
stable key), then every call returns copy.deepcopy(prototype). A deep copy of a
pandapowerNet is element identical to a fresh build (all tables, dtypes, columns and
scalar attributes; verified on this machine, BUILD_LOG step 3), the prototype itself
is never handed out, never solved and never mutated, and every returned net is a
fresh object, so no live net is ever reused.
"""
from __future__ import annotations

import copy

import pandapower as pp


class BuildOnceState:
    def __init__(self) -> None:
        self.proto: pp.pandapowerNet | None = None
        self.gen_key = None
        self.builds = 0
        self.reuses = 0
        self.evictions = 0

    def sizes(self) -> dict:
        return {"entries": 0 if self.proto is None else 1, "builds": self.builds,
                "reuses": self.reuses, "evictions": self.evictions, "gen_key": self.gen_key}


def make_build_once(real_create, state: BuildOnceState):
    def build_once(power_config: dict, gen_key) -> pp.pandapowerNet:
        if state.proto is None or gen_key != state.gen_key:
            if state.proto is not None:
                state.evictions += 1
            state.proto = real_create(power_config)
            state.gen_key = gen_key
            state.builds += 1
        else:
            state.reuses += 1
        return copy.deepcopy(state.proto)

    return build_once
