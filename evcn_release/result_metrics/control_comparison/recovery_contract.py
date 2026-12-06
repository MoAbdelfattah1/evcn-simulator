"""Exact sustained-recovery rules; no historical module setup or writes."""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
import numpy as np
import pandas as pd
from . import aggregate_contract as B

BAND, SURGE, SUST = 40.0, 100.0, 48

def r05(v):
    return float((Decimal(repr(float(v))) * 2).quantize(Decimal(1), rounding=ROUND_HALF_UP)) / 2

def curve(recv, cfg, prof):
    """t (h after outage start) and the twice-smoothed worst-district UF increase, exactly as compute_uf builds it."""
    o = cfg["outage"]
    dur = float(o.get("outage_duration_h", 0.0) or 0.0)
    inj = int(o.get("injection_day", B.DAY_MIN) or B.DAY_MIN)
    st = float(o.get("outage_start_hour", 0.0) or 0.0)
    a = recv.merge(prof, on=["day_type", "time_bin", "district_id"], how="left", validate="many_to_one")
    assert not a.tipping_base_uf.isna().any()
    a["rel_h"] = (a.day - inj) * 24.0 + a.hour_of_day - st
    a = a[a.rel_h >= 0.0].copy()
    a["inc"] = ((a.uf - a.tipping_base_uf) / a.tipping_base_uf.clip(lower=B.UF_FLOOR) * 100.0).clip(lower=0.0)
    w = a.loc[a.groupby("rel_h").inc.idxmax()].sort_values("rel_h")
    t = w.rel_h.to_numpy(float)
    twice = B.smooth(B.smooth(w.inc.to_numpy(float)))
    assert np.allclose(np.diff(t), 0.5), "curve is not on a contiguous half-hour grid"
    return t, twice, dur

def first_window(twice, start):
    for pos in range(start, len(twice) - SUST + 1):
        if np.nanmax(twice[pos:pos + SUST]) < BAND:
            return pos
    return None

def rules(t, twice, dur):
    pk = int(np.nanargmax(twice))
    rs = first_window(twice, pk)
    out = dict(peak_h=float(t[pk]), peak_pct=float(twice[pk]), horizon_after_restoration_h=float(t[-1] - dur))
    if rs is None:
        return dict(out, rec_p1=np.nan, rec_sus=np.nan, win_start_h=np.nan, surge_max=np.nan, last_surge_h=np.nan,
                    sus_status="right_censored (the tipping point study rule)")
    rec_p1 = max(0.0, float(t[rs] - dur))
    after = twice[rs + SUST:]
    smax = float(np.nanmax(after)) if len(after) else 0.0
    out.update(rec_p1=rec_p1, win_start_h=float(t[rs]), surge_max=smax)
    if smax <= SURGE:
        return dict(out, rec_sus=rec_p1, last_surge_h=np.nan, sus_status="recovered (no later surge)")
    last = rs + SUST + int(np.where(after > SURGE)[0].max())
    pos = first_window(twice, last)
    if pos is None:
        return dict(out, rec_sus=np.nan, last_surge_h=float(t[last]), sus_status="right_censored (after surge)")
    return dict(out, rec_sus=max(0.0, float(t[pos] - dur)), last_surge_h=float(t[last]),
                sus_status="recovered after the last surge")
