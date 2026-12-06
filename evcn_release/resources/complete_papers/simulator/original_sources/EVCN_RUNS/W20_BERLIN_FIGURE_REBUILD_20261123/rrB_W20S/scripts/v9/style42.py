"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations
import os, tempfile, json
import numpy as np
import pandas as pd
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIG, DATA = ROOT / "figures", ROOT / "data"
NET = DATA / "network"

# ---------------------------------------------------------------- fixed visual identity (COMMON_BRIEF)
NC, EV, NS = "No controller", "EVCAR", "NSGA-II policy"
DURS = [12, 24, 48, 120]


# ---------------------------------------------------------------- six district map geometry (simulator files)
def geometry():
    """district outlines, centroids, links and node xy of the six district case, read from the engine network cache
    copy (data/network, copied from engine/data/network_cache_ls2p0). r3 v2: the outlines are the gap free
    partition of district_partition.py (convex hulls of v1 with overlaps and the central hole split between
    neighbours by nearest district); the key stays "hulls" so that callers are unchanged."""
    from district_partition import partition_coords
    n = pd.read_csv(NET / "district_nodes.csv")
    links = pd.read_csv(NET / "district_links.csv")
    xy = n.set_index("node")[["x", "y"]]
    hulls, cent = {}, {}
    PART = partition_coords(n)
    for d in range(1, 7):
        m = n[n.districts.astype(str).str.split(";").apply(lambda s: str(d) in s)]
        pts = m[["x", "y"]].values
        hulls[d] = PART[d]
        cent[d] = n[n.district_id == d][["x", "y"]].mean().values
    st = pd.read_csv(NET / "district_stations.csv")
    seg = []
    seen = set()
    for a, b in zip(links.init_node, links.term_node):
        k = (min(a, b), max(a, b))
        if k in seen:
            continue
        seen.add(k)
        seg.append([xy.loc[a].values, xy.loc[b].values])
    return dict(hulls=hulls, cent=cent, seg=np.array(seg), xy=xy, st=st, nodes=n)


