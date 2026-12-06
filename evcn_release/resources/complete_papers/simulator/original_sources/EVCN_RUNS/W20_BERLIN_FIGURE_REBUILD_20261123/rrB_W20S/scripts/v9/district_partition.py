"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import numpy as np
import pandas as pd
import shapely
from scipy.spatial import ConvexHull
from shapely.geometry import Polygon
from shapely.ops import unary_union

_EPS = 1e-7
_CACHE: dict = {}


def _hulls(nodes: pd.DataFrame) -> dict[int, Polygon]:
    out = {}
    for d in range(1, 7):
        m = nodes.districts.astype(str).str.split(";").apply(lambda s: str(d) in s)
        P = nodes.loc[m, ["x", "y"]].to_numpy(float)
        out[d] = Polygon(P[ConvexHull(P).vertices])
    return out


def _union(geoms):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return Polygon()
    return shapely.union_all([g.buffer(_EPS, join_style=2) for g in geoms]).buffer(-_EPS, join_style=2)


def _parts(g):
    if g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]


def partition(nodes: pd.DataFrame, step: float = 0.0006, inset: float = 0.0015) -> dict[int, Polygon]:
    """six non overlapping simple polygons that tile the hole free outline of the district hulls."""
    key = (len(nodes), float(nodes.x.sum()), float(nodes.y.sum()), step, inset)
    if key in _CACHE:
        return _CACHE[key]
    H = _hulls(nodes)
    outline = Polygon(unary_union(list(H.values())).exterior)
    core = {d: H[d].difference(unary_union([H[e] for e in H if e != d])) for d in H}
    # a small inset keeps cores that touch along a shared hull edge apart, so their bisector is a clean line
    # instead of a zigzag between interleaved samples
    core = {d: (g.buffer(-inset, join_style=2) if inset else g) for d, g in core.items()}
    pts, lab = [], []
    for d, g in core.items():
        for q in _parts(g):
            ring = q.exterior
            n = max(int(ring.length / step), 12)
            for t in np.linspace(0.0, ring.length, n, endpoint=False):
                p = ring.interpolate(t)
                pts.append((p.x, p.y))
                lab.append(d)
    pts, lab = np.asarray(pts), np.asarray(lab)
    _, idx = np.unique(np.round(pts, 9), axis=0, return_index=True)
    pts, lab = pts[idx], lab[idx]
    # Voronoi tessellation with Qhull (scipy); four far points make every real cell finite. Cells are clipped to
    # the outline before the dissolve. (The GEOS voronoi_diagram returned overlapping cells for these nearly
    # collinear samples, so it is not used.)
    from scipy.spatial import Voronoi
    far = np.array([[-10.0, -10.0], [-10.0, 10.0], [10.0, -10.0], [10.0, 10.0]])
    vor = Voronoi(np.vstack([pts, far]))
    cells = {d: [] for d in H}
    for i in range(len(pts)):
        reg = vor.regions[vor.point_region[i]]
        if not reg or -1 in reg:
            continue
        c = Polygon(vor.vertices[reg])
        if not c.is_valid:
            c = c.buffer(0)
        c = c.intersection(outline)
        if not c.is_empty:
            cells[int(lab[i])].append(c)
    R = {d: _union(cells[d]).intersection(outline) for d in H}
    # keep the main body of every district; detached slivers and numerical gaps above a tiny area go to the
    # neighbour with the longest shared border (areas below 1e-10 map units squared are invisible and dropped)
    loose = []
    for d in H:
        parts = sorted(_parts(R[d]), key=lambda p: p.area, reverse=True)
        R[d] = parts[0] if parts else Polygon()
        loose += [p for p in parts[1:] if p.area > 1e-10]
    gap = outline.difference(_union(list(R.values())))
    loose += [p for p in _parts(gap) if p.area > 1e-10]
    for p in loose:
        best = max(H, key=lambda d: p.buffer(1e-6).intersection(R[d].boundary).length)
        R[best] = max(_parts(_union([R[best], p])), key=lambda q: q.area)
    # drop numerical pin holes (none expected; a district never encloses another one)
    R = {d: Polygon(p.exterior, [r for r in p.interiors if Polygon(r).area > 1e-10]) for d, p in R.items()}
    _CACHE[key] = R
    return R


def check(nodes: pd.DataFrame) -> dict:
    """numbers for the report: hole area before and after, overlaps, coverage of the outline."""
    H = _hulls(nodes)
    U = unary_union(list(H.values()))
    holes = sum(Polygon(r).area for r in U.interiors)
    R = partition(nodes)
    outline = Polygon(U.exterior)
    ov = sum(R[a].intersection(R[b]).area for a in R for b in R if a < b)
    cover = _union(list(R.values()))
    return dict(hole_area_v1=holes, hole_share_v1=holes / outline.area,
                overlap_area_v2=ov, uncovered_area_v2=outline.difference(cover).area,
                n_parts_v2={d: len(_parts(p)) for d, p in R.items()}, valid_v2=all(p.is_valid for p in R.values()),
                area_change={d: (R[d].area - H[d].area) / H[d].area for d in R})


