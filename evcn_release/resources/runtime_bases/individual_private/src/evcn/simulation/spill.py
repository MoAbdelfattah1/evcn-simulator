"""LAB-C: disk-backed records for the chronological runtime, so finished event records do not stay in memory.

SpillLog     append-only list of records kept on disk as pickled chunks. Iteration returns the records in append order with
             identical content (pickle keeps dict key order, value types and exact float bits).
DayBuckets   one SpillLog per calendar day; a record goes to every day d it may overlap (stop > origin_d and
             start < origin_d + 24), a superset of what calendar_intervals and the station history keep for that day.
write_csv_like_pandas
             writes rows in chunks with bytes identical to pd.DataFrame(list(rows)).to_csv(path, index=False,
             float_format=...): pass 1 finds the column order (first appearance) and each column's dtype by the same rules
             pandas uses for a list of dicts; pass 2 writes each chunk with those columns and dtypes.
"""
import math
import os
import pickle

import numpy as np
import pandas as pd

_PROTO = pickle.HIGHEST_PROTOCOL


class SpillLog:
    def __init__(self, path, chunk=256):
        self.path, self._chunk, self._buf, self._n, self._fh = str(path), int(chunk), [], 0, None

    def append(self, rec):
        self._buf.append(rec)
        self._n += 1
        if len(self._buf) >= self._chunk:
            self._flush()

    def extend(self, recs):
        for r in recs:
            self.append(r)

    def _flush(self):
        if self._buf:
            if self._fh is None:
                self._fh = open(self.path, "ab")
            pickle.dump(self._buf, self._fh, protocol=_PROTO)
            self._buf = []

    def close(self):
        self._flush()
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __len__(self):
        return self._n

    def __iter__(self):
        self._flush()
        if self._fh is not None:
            self._fh.flush()
        if os.path.exists(self.path):
            with open(self.path, "rb") as f:
                while True:
                    try:
                        chunk = pickle.load(f)
                    except EOFError:
                        break
                    yield from chunk


class DayBuckets:
    def __init__(self, root, name, num_days):
        self.root, self.name, self.num_days, self.logs = str(root), name, int(num_days), {}

    def _log(self, d):
        if d not in self.logs:
            self.logs[d] = SpillLog(os.path.join(self.root, f"{self.name}_day{d:03d}.pkl"))
        return self.logs[d]

    def add(self, rec, start, stop, payload=None):
        start, stop = float(start), float(stop)
        lo = max(1, int(math.floor(start / 24.0)))
        hi = min(self.num_days, int(math.floor(stop / 24.0)) + 1)
        for d in range(lo, hi + 1):
            origin = (d - 1) * 24.0
            if stop > origin and start < origin + 24.0:
                self._log(d).append(rec if payload is None else payload)

    def day(self, d):
        return list(self.logs[d]) if d in self.logs else []


def _tag(v):
    if v is None:
        return "none"
    if isinstance(v, (bool, np.bool_)):
        return "bool"
    if isinstance(v, (int, np.integer)):
        return "int"
    if isinstance(v, (float, np.floating)):
        return "float"
    return "obj"


def _dtype(tags, absent):
    s = set(tags) | ({"float"} if absent else set())  # a missing key is filled with NaN (a float) by pandas
    if s == {"int"}:
        return "int64"
    if s == {"bool"}:
        return "bool"
    if s <= {"int", "float", "none"} and s & {"int", "float"}:
        return "float64"
    return "object"


def write_csv_like_pandas(rows_factory, path, float_format="%.9f", chunk=50000):
    """Rows_factory(): returns a fresh iterator over the rows (dicts) in final order; it is called twice."""
    cols, seen, tags, present, n = [], set(), {}, {}, 0
    for row in rows_factory():
        n += 1
        for k, v in row.items():
            if k not in seen:
                seen.add(k); cols.append(k); tags[k] = set(); present[k] = 0
            tags[k].add(_tag(v))
            present[k] += 1
    dtypes = {c: _dtype(tags[c], present[c] < n) for c in cols}
    nan = float("nan")

    def frame(buf):
        data = {}
        for c in cols:
            vals = [r.get(c, nan) for r in buf]
            t = dtypes[c]
            if t == "int64":
                data[c] = np.array(vals, dtype=np.int64)
            elif t == "bool":
                data[c] = np.array(vals, dtype=bool)
            elif t == "float64":
                data[c] = np.array([nan if v is None else v for v in vals], dtype=np.float64)
            else:
                a = np.empty(len(vals), dtype=object)
                a[:] = vals
                data[c] = a
        return pd.DataFrame(data, columns=cols)

    with open(path, "w", newline="") as fh:
        if n == 0:
            pd.DataFrame([]).to_csv(fh, index=False, float_format=float_format)
            return 0
        buf, first = [], True
        for row in rows_factory():
            buf.append(row)
            if len(buf) >= chunk:
                frame(buf).to_csv(fh, index=False, header=first, float_format=float_format)
                buf, first = [], False
        if buf:
            frame(buf).to_csv(fh, index=False, header=first, float_format=float_format)
    return n


def frame_like_pandas(rows_factory):
    """A DataFrame equal to pd.DataFrame(list(rows)) (same columns, order, dtypes and values), built column by column from
    two passes over the rows, so the rows never have to be in memory all at once."""
    cols, seen, tags, present, n = [], set(), {}, {}, 0
    for row in rows_factory():
        n += 1
        for k, v in row.items():
            if k not in seen:
                seen.add(k); cols.append(k); tags[k] = set(); present[k] = 0
            tags[k].add(_tag(v))
            present[k] += 1
    if n == 0:
        return pd.DataFrame([])
    dtypes = {c: _dtype(tags[c], present[c] < n) for c in cols}
    nan = float("nan")
    data = {}
    for c in cols:
        t = dtypes[c]
        data[c] = (np.empty(n, dtype=np.int64) if t == "int64" else np.empty(n, dtype=bool) if t == "bool"
                   else np.full(n, nan, dtype=np.float64) if t == "float64" else np.full(n, nan, dtype=object))
    for i, row in enumerate(rows_factory()):
        for k, v in row.items():
            if dtypes[k] == "float64" and v is None:
                continue
            data[k][i] = v
    return pd.DataFrame(data, columns=cols)
