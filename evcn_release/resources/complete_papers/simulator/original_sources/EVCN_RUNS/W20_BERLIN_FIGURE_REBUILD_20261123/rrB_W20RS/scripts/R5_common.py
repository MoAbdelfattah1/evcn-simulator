"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import numpy as np
import pandas as pd

import evcnfig as E

SEEDS = [42, 100042, 200042]
LAT0 = 52.5
KX, KY = 111.32 * np.cos(np.radians(LAT0)), 110.574  # km per degree


# ---------------------------------------------------------------- geometry
def _rings(geom):
    if geom["type"] == "Polygon":
        return [geom["coordinates"][0]]
    return [p[0] for p in geom["coordinates"]]


def project(lon, lat):
    return (np.asarray(lon) - 13.4) * KX, (np.asarray(lat) - LAT0) * KY


def area_polys():
    """dict district_id -> list of (N, 2) arrays in km (equirectangular, x scaled by cos(latitude))."""
    out = {}
    for f in E.berlin_geo()["features"]:
        did = int(f["properties"]["district_id"])
        rs = []
        for r in _rings(f["geometry"]):
            a = np.asarray(r, float)
            x, y = project(a[:, 0], a[:, 1])
            rs.append(np.column_stack([x, y]))
        out[did] = rs
    return out


