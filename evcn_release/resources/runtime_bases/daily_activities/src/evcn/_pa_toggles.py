"""Performance and compatibility settings for daily activity execution.

Every change is pure caching or data structure work and is gated by an environment
flag so a single patched copy can be run with any subset of changes. Set "0", "false",
"off" or "no" to disable one change, "1" to enable one that is off by default.

A1  station_queue / agent_day: sorted shadow of arrival_times_h + bisect count (default ON)
A2  station_selection: memoised graph fingerprint (default ON)
A3  station_selection: cached filtered candidate tuple, cleared daily (default OFF:
    at 35,000 agents the hit rate is 5 to 7 % and the cache holds about 100,000
    entries per day with keys of about 100 station ids each; A6 makes the
    underlying scan cheap enough that the cache no longer pays for its memory)
A4  erlang: exact (c, A) memo (cleared daily and whenever it exceeds PA_A4_CAP
    entries, default 200,000) + incremental Erlang C sum + factorial memo (default ON)
A5  master: pandapower net built once per day, deepcopy per use, clone mode (default ON)
A6  station_selection: per node station grouped path rows, exact regrouping of the
    candidate scan (default ON)
A7  station_selection: node to district map cached on the graph for the per call
    station filters (default ON)
A8  station_selection: memo of nx.shortest_path_length results on the static graph
    for the live search fallback (default ON)

JUNEFIX  agent_day: optional private-charger supply gating: home and work charging legs fail when their district is shed or
    relay isolated (strand reasons home_shed_relay_outage /
    work_shed_relay_outage, hunk 2 in _execute_charge), and the panic redirect
    rescue accepts those reasons and excludes shed and relay isolated districts
    from the redirect candidate set (hunk 1). Not a speed toggle: it changes
    results. PA_JUNEFIX=1 switches it on and reproduces the June corrected
    corpus; the default OFF reproduces the September outputs.
"""
from __future__ import annotations

import os


def _on(name: str, default: bool = True) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() not in ("0", "false", "off", "no")


A1 = _on("PA_A1")
A2 = _on("PA_A2")
A3 = _on("PA_A3", default=False)
A4 = _on("PA_A4")
A5 = _on("PA_A5")
A6 = _on("PA_A6")
A7 = _on("PA_A7")
A8 = _on("PA_A8")

A4_CAP = int(os.environ.get("PA_A4_CAP", "200000"))

JUNEFIX = _on("PA_JUNEFIX", default=True)

LOG = os.environ.get("PA_LOG", "").strip().lower() in ("1", "true", "on", "yes")


def summary() -> str:
    return (f"A1={int(A1)} A2={int(A2)} A3={int(A3)} A4={int(A4)} A5={int(A5)} "
            f"A6={int(A6)} A7={int(A7)} A8={int(A8)} A4_CAP={A4_CAP} "
            f"JUNEFIX={int(JUNEFIX)}")
