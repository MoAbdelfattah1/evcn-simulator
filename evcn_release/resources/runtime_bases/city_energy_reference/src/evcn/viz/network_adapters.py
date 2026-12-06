"""Network topology adapters for the dashboard.

The simulator engine is currently bound to its own 6-district synthetic
topology (built from Sioux-Falls + 6 power-grid buses). This module exposes
*additional* topologies for the visualization layer: IEEE 33-bus and
CIGRE LV are pulled directly from pandapower's built-in cases.

These are visualization-only previews — selecting them in the dashboard
re-renders the map but does NOT change the running simulation. Wiring a
foreign topology into the agent layer requires changes in:

    src/evcn/network/build_network.py     (graph + districts)
    src/evcn/agents/population.py         (home/work assignment)
    src/evcn/network/power_flow.py        (bus-to-district mapping)

A full separation would need a larger restructuring of the code. See
docs/networks.md for the planned interface.
"""
from __future__ import annotations

import math
from typing import Any


def topology_default() -> dict:
    """The current 6-district synthetic topology.

    Coordinates and peak loads come from config/base.yaml.
    """
    return {
        "id": "default",
        "label": "Sioux-Falls 6-district synthetic",
        "license": "CC-BY-SA — derived from public Sioux-Falls trip table",
        "buses": [
            {"id": 1, "x": 0.0,  "y": 1.1,  "type": "R", "p_mw": 20.0},
            {"id": 2, "x": 1.4,  "y": 2.1,  "type": "I", "p_mw": 20.0},
            {"id": 3, "x": 0.2,  "y": -0.1, "type": "I", "p_mw": 85.0},
            {"id": 4, "x": 2.1,  "y": 0.2,  "type": "R", "p_mw": 40.0},
            {"id": 5, "x": 3.0,  "y": 1.5,  "type": "C", "p_mw": 25.0},
            {"id": 6, "x": 2.6,  "y": 2.7,  "type": "R", "p_mw": 15.0},
        ],
        "lines": [
            {"from": 1, "to": 2}, {"from": 1, "to": 3},
            {"from": 2, "to": 4}, {"from": 3, "to": 4},
            {"from": 4, "to": 5}, {"from": 5, "to": 6}, {"from": 2, "to": 6},
        ],
    }


def _force_layout(adj: list[set[int]], n: int, iterations: int = 200,
                  seed: int = 42) -> list[tuple[float, float]]:
    """Tiny deterministic spring layout. Avoids networkx dep here."""
    import random

    rng = random.Random(seed)
    pos = [(rng.uniform(-1, 1), rng.uniform(-1, 1)) for _ in range(n)]
    k = 1.0 / math.sqrt(max(n, 1))
    for it in range(iterations):
        t = 0.1 * (1.0 - it / iterations)
        disp = [[0.0, 0.0] for _ in range(n)]
        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                dx = pos[i][0] - pos[j][0]
                dy = pos[i][1] - pos[j][1]
                d2 = dx * dx + dy * dy + 1e-9
                d = math.sqrt(d2)
                rep = (k * k) / d
                disp[i][0] += dx / d * rep
                disp[i][1] += dy / d * rep
        for i, ns in enumerate(adj):
            for j in ns:
                if j == i:
                    continue
                dx = pos[i][0] - pos[j][0]
                dy = pos[i][1] - pos[j][1]
                d = math.sqrt(dx * dx + dy * dy) + 1e-9
                attr = (d * d) / k
                disp[i][0] -= dx / d * attr
                disp[i][1] -= dy / d * attr
        for i in range(n):
            dx, dy = disp[i]
            mag = math.sqrt(dx * dx + dy * dy) + 1e-9
            mag = min(mag, t)
            pos[i] = (pos[i][0] + (dx / max(mag, 1e-9)) * mag,
                      pos[i][1] + (dy / max(mag, 1e-9)) * mag)
    return pos


def _from_pandapower(net: Any, label: str, network_id: str) -> dict:
    """Extract a {buses, lines} payload from a pandapower network."""
    bus_df = net.bus
    line_df = net.line if hasattr(net, "line") else None
    n = len(bus_df)
    # Build adjacency from line table.
    adj = [set() for _ in range(n)]
    if line_df is not None and len(line_df) > 0:
        index_to_pos = {bid: i for i, bid in enumerate(bus_df.index.tolist())}
        for _, row in line_df.iterrows():
            i = index_to_pos.get(int(row["from_bus"]))
            j = index_to_pos.get(int(row["to_bus"]))
            if i is None or j is None:
                continue
            adj[i].add(j)
            adj[j].add(i)
    # Layout.
    coords = _force_layout(adj, n)
    bus_indices = bus_df.index.tolist()
    p_load_by_bus = {}
    if hasattr(net, "load") and len(net.load) > 0:
        for _, row in net.load.iterrows():
            bid = int(row["bus"])
            p_load_by_bus[bid] = p_load_by_bus.get(bid, 0.0) + float(row.get("p_mw", 0.0))
    buses = []
    for i, bid in enumerate(bus_indices):
        x, y = coords[i]
        buses.append({
            "id": int(bid),
            "x": float(x), "y": float(y),
            "type": "B",
            "p_mw": float(p_load_by_bus.get(int(bid), 0.0)),
        })
    lines = []
    if line_df is not None:
        for _, row in line_df.iterrows():
            lines.append({
                "from": int(row["from_bus"]),
                "to": int(row["to_bus"]),
                "length_km": float(row.get("length_km", 0.0)),
            })
    return {
        "id": network_id, "label": label,
        "license": "BSD-3-Clause (pandapower built-in)",
        "buses": buses, "lines": lines,
    }


def topology_ieee33() -> dict:
    """IEEE 33-bus radial distribution system from pandapower."""
    import pandapower.networks as pn  # local import; heavy
    net = pn.case33bw()
    return _from_pandapower(net, "IEEE 33-bus radial", "ieee33")


def topology_cigre_lv() -> dict:
    """CIGRE LV residential network from pandapower."""
    import pandapower.networks as pn
    net = pn.create_cigre_network_lv()
    return _from_pandapower(net, "CIGRE LV residential", "cigre_lv")


REGISTRY = {
    "default": topology_default,
    "ieee33": topology_ieee33,
    "cigre_lv": topology_cigre_lv,
}


def get(network_id: str) -> dict:
    fn = REGISTRY.get(network_id)
    if fn is None:
        raise KeyError(f"unknown network: {network_id}")
    return fn()
