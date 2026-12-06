"""table3_post.py (17 Nov 2026, new driver): Table 3 six district rows with the unchanged v25_data.six_series + stats
(row six_all = D1, D2, D3, D5, D6; statistic v_peakmean = the rule), for two windows:
  table : onset to onset + 79 h (= Table 3 as printed)
  after : from restoration (onset + 31 h) to onset + 79 h (same rule, window starting when power returns)
Usage: python table3_post.py <scripts dir holding v25_outage_table_options> <out csv>"""
import sys
import numpy as np, pandas as pd
sys.path.insert(0, sys.argv[1] + "/v25_outage_table_options")
import v25_data as V  # noqa: E402
six = V.six_series()
rows = []
for k in V.IND:
    for r in V.RESP:
        t, X, N = six[k][r]
        locs = [(f"D{d}", d - 1) for d in (1, 2, 3, 5, 6)]
        A = V.stats(t, X, locs, k, V.SIX_WIN, False, N)
        P = V.stats(np.asarray(t, float) - 31.0, X, locs, k, V.SIX_WIN - 31.0, False, N)
        rows.append(dict(ind=k, resp=r, table=A["v_peakmean"], table_clock=V.clock(V.SIX_ON + A["t_peakmean"]), table_loc=A["loc_peakmean"],
                         after=P["v_peakmean"], after_clock=V.clock(V.SIX_ON + 31.0 + P["t_peakmean"]), after_loc=P["loc_peakmean"]))
T = pd.DataFrame(rows); T.to_csv(sys.argv[2], index=False); print(T.round(3).to_string())
