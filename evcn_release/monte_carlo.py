"""`evcn monte-carlo`: Monte Carlo statistics of the simulator paper from saved per run results.

No simulation is started. Every output directory must be new; the supplied results are only read.
Reference values are read only after every calculation has finished and never enter a calculation.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
import tarfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "resources" / "monte_carlo"
REFERENCES = ROOT / "approved_references"
PUBLISHED_TRACE_DATASET_SHA256 = "f73e3c6b099e76ef6bffd122633ab4394efa6e19fc73bb7c858c3aff23f4fcb3"
NORMAL_RUN_MEMBERS = ("FILE_MANIFEST.json", "config_snapshot.json", "charging_events.csv", "deferred_events.csv",
                      "stranded_events.csv", "aggregated_metrics.csv")


# ---------------------------------------------------------------------------------------------- helpers
def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _new_directory(path) -> Path:
    out = Path(path).expanduser().resolve()
    if out.exists():
        raise ValueError(f"Choose a new output directory; {out} exists and stays unchanged.")
    out.mkdir(parents=True)
    return out


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=1, allow_nan=True) + "\n", encoding="utf-8")


def _workers(value) -> int:
    n = int(value or 1)
    if n < 1:
        raise ValueError("--workers must be at least 1.")
    return n


def _read_csv_rows(path: Path) -> list[dict]:
    with Path(path).open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def _checkpoints(n: int) -> list[int]:
    from .result_metrics.monte_carlo import CHECKPOINTS
    points = [c for c in CHECKPOINTS if c <= n]
    if not points or points[-1] != n:
        points.append(n)
    return points


def _printed_matches(value: float, number: float, decimals: int) -> bool:
    return float(f"{value:.{int(decimals)}f}") == float(number)


def _reference_rows(tables: tuple) -> list[dict]:
    import pandas as pd
    P = pd.read_csv(REFERENCES / "printed_values.csv", float_precision="round_trip")
    return [r for r in P.to_dict("records") if r["table"] in tables]


def _compare_numbers(rows) -> dict:
    """rows: (label, recomputed, reference). Equality means identical floating point values."""
    import math
    diffs, unequal = [], []
    for label, mine, ref in rows:
        if (isinstance(ref, float) and math.isnan(ref)) and (isinstance(mine, float) and math.isnan(mine)):
            continue
        d = abs(float(mine) - float(ref))
        diffs.append(d)
        if not float(mine) == float(ref):
            unequal.append(dict(value=label, recomputed=float(mine), reference=float(ref), difference=d))
    return dict(compared=len(diffs), equal=len(diffs) - len(unequal), largest_difference=max(diffs) if diffs else 0.0,
                differences=unequal[:200])


# ---------------------------------------------------------------------------------------------- outage sets
def _outage_one(job):
    from .result_metrics.monte_carlo import outage_set_envelopes
    roots, seed = job
    return outage_set_envelopes(roots, seed)


def _outage_inputs(roots, seeds, listed: dict) -> dict:
    """Check the saved measurements of each set against the stored SHA-256 values where the set is listed."""
    from .result_metrics.monte_carlo import find_measurement, FAMILY_CODE, MEASUREMENT_FILES
    checked, unlisted = 0, 0
    for s in seeds:
        for family, code in FAMILY_CODE.items():
            for name in MEASUREMENT_FILES:
                path = find_measurement(roots, family, s, name)
                want = listed.get((f"W20__{code}__s{s}", name))
                if want is None:
                    unlisted += 1
                    continue
                if _sha(path) != want:
                    raise ValueError(f"Saved measurement differs from the stored SHA-256: {path}")
                checked += 1
    return dict(files_checked_against_stored_sha256=checked, files_without_stored_sha256=unlisted)


def outage(args) -> int:
    import numpy as np
    import pandas as pd
    from .result_metrics import monte_carlo as M
    roots = [str(Path(r).expanduser().resolve()) for r in args.measurement_root]
    set_list = Path(args.set_list).expanduser().resolve() if args.set_list else ROOT / "outage_sets.csv"
    rows = sorted(_read_csv_rows(set_list), key=lambda r: int(r["order"]))
    seeds = [int(r["seed"]) for r in rows]
    if args.sets:
        if args.sets > len(seeds):
            raise ValueError(f"The set list has {len(seeds)} sets; --sets {args.sets} is larger.")
        seeds = seeds[:args.sets]
    if len(set(seeds)) != len(seeds) or len(seeds) < 2:
        raise ValueError("The set list needs at least two distinct seeds.")
    listed = {(r["run"], r["file"]): r["sha256"] for r in _read_csv_rows(ROOT / "outage_set_measurements.csv")}
    inputs = _outage_inputs(roots, seeds, listed)       # every file is found and checked before any output is written
    out = _new_directory(args.output)
    workers = _workers(args.workers)
    jobs = [(roots, s) for s in seeds]
    if workers == 1:
        per_set = [_outage_one(j) for j in jobs]
    else:
        with ProcessPoolExecutor(workers) as pool:
            per_set = list(pool.map(_outage_one, jobs, chunksize=4))
    C = M.stack_envelopes(per_set, seeds)
    np.savez_compressed(out / "matched_set_envelopes.npz", **C)
    n = len(seeds)
    checkpoints = _checkpoints(n)
    trace = M.bootstrap_trace(M.outage_quantities(C), checkpoints)
    trace.to_csv(out / "uncertainty_by_number_of_runs.csv", index=False, float_format="%.17g")
    paper_n = min(300, n)
    t3 = trace[(trace.n == paper_n) & (trace.quantity.str.count(r"\.") == 1)].copy()
    t3.to_csv(out / "table3_six_district.csv", index=False, float_format="%.17g")
    M.outage_figure_bands(C, paper_n).to_csv(out / "figure9_band_values.csv", index=False, float_format="%.17g")
    report = dict(analysis="six district outage comparison over matched sets", matched_sets=n, paper_sets=paper_n,
                  checkpoints=checkpoints, bootstrap_resamples=M.B, generator_seed=M.GENERATOR_SEED, set_list=str(set_list),
                  measurement_roots=roots, simulations_started=0, **inputs)
    if args.check_reference:
        report["reference_check"] = check_outage(out, trace, C, paper_n)
    _write_json(out / "MONTE_CARLO_REPORT.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "reference_check"} | (
        {"reference_check": report["reference_check"]["summary"]} if args.check_reference else {}), indent=1))
    return 0 if not args.check_reference or report["reference_check"]["summary"]["all_equal"] else 3


def check_outage(out: Path, trace, C, paper_n: int) -> dict:
    import pandas as pd
    ref = pd.read_csv(REFERENCES / "uncertainty_by_number_of_runs.csv", float_precision="round_trip")
    ref = ref[~ref.quantity.str.startswith("normal.")]
    T = trace.set_index(["quantity", "n"])
    full = []
    for r in ref.itertuples(index=False):
        if (r.quantity, r.n) not in T.index:
            continue
        for col in ("point", "ci_lo", "ci_hi", "uncertainty_pct"):
            full.append((f"{r.quantity} n={r.n} {col}", T.loc[(r.quantity, r.n), col], getattr(r, col)))
    printed = []
    pv = {"Table 3, six district case": [], "Section 4 exhibit (b)": [], "SD Table S28": []}
    for r in _reference_rows(tuple(pv)):
        if r["quantity"].startswith("normal."):
            continue
        if r["table"] == "Table 3, six district case":
            n, col = paper_n, {"value": "point", "interval_low": "ci_lo", "interval_high": "ci_hi"}[r["part"]]
        elif r["part"] == "estimate_300":
            n, col = 300, "point"
        else:
            n, col = int(r["part"].split("_")[1]), "uncertainty_pct"
        if (r["quantity"], n) not in T.index:
            continue
        mine = float(T.loc[(r["quantity"], n), col])
        pv[r["table"]].append(_printed_matches(mine, r["printed_number"], r["decimals"]))
        printed.append((f"{r['table']}: {r['quantity']} {r['part']}", mine, r["full_precision"]))
    from .result_metrics.monte_carlo import outage_figure_bands
    bands = outage_figure_bands(C, paper_n)
    fr = pd.read_csv(REFERENCES / "figure9_band_curves.csv", float_precision="round_trip")
    curves = []
    if paper_n == 300:
        key = ["response", "panel", "hours_after_outage_start"]
        m = fr.merge(bands, on=key, suffixes=("_ref", ""))
        if len(m) != len(fr):
            curves.append(("figure 9 rows", len(m), len(fr)))
        for col in ("mean", "p05", "p95", "matched_normal"):
            for i, (a, b) in enumerate(zip(m[col], m[col + "_ref"])):
                if not (a != a and b != b):
                    curves.append((f"figure 9 {m.response.iat[i]} {m.panel.iat[i]} {m.hours_after_outage_start.iat[i]} {col}", a, b))
    result = dict(full_precision=_compare_numbers(full), printed_cells_full_precision=_compare_numbers(printed),
                  printed_cells={k: dict(compared=len(v), equal=sum(v)) for k, v in pv.items()},
                  figure9_band_values=_compare_numbers(curves) if curves else "not compared (fewer than 300 sets)")
    ok = (result["full_precision"]["compared"] == result["full_precision"]["equal"]
          and all(v["compared"] == v["equal"] for v in result["printed_cells"].values()))
    exact = ok and result["printed_cells_full_precision"]["compared"] == result["printed_cells_full_precision"]["equal"] and (
        not curves or result["figure9_band_values"]["compared"] == result["figure9_band_values"]["equal"])
    result["summary"] = dict(all_printed_values_equal=all(v["compared"] == v["equal"] for v in result["printed_cells"].values()),
                             all_equal=exact, printed_cells=sum(v["compared"] for v in result["printed_cells"].values()),
                             full_precision_values=result["full_precision"]["compared"])
    _write_json(out / "REFERENCE_CHECK.json", result)
    return result


# ---------------------------------------------------------------------------------------------- normal operation, 21 days
def _published_trace(path: Path):
    import pandas as pd
    import numpy as np
    path = Path(path).expanduser().resolve()
    if path.suffix == ".json":
        j = json.loads(path.read_text())

        def arr(d, i):
            x = d[str(i)]
            return np.array([x[str(b)] for b in sorted(int(k) for k in x)], float)
        nb = min(min(len(j["base_load_per_district"][str(i)]) for i in range(6)),
                 min(len(j["ev_load_per_district"][str(i)]) for i in range(6)))
        base = np.array([arr(j["base_load_per_district"], i)[:nb] for i in range(6)]).sum(0)
        ev = np.array([arr(j["ev_load_per_district"], i)[:nb] for i in range(6)]).sum(0)
        tot = base + ev
        return pd.DataFrame({"h": np.arange(nb) * 0.5, "base": base, "ev": ev, "total": tot, "norm": tot / tot.mean()}), "published JSON"
    if _sha(path) != PUBLISHED_TRACE_DATASET_SHA256:
        raise ValueError("The daily trace file must be the published JSON or the normal_data.pkl of the six district dataset.")
    return pd.read_pickle(path)["tang"], "six district dataset copy"


def _load_records(directory: Path, runs: list) -> list:
    import numpy as np
    records = []
    for run in runs:
        path = Path(directory) / f"{run}.npz"
        if not path.is_file():
            raise ValueError(f"Missing per run record {path}")
        with np.load(path, allow_pickle=False) as z:
            records.append({k: z[k] for k in z.files})
    return records


def normal(args) -> int:
    import numpy as np
    import pandas as pd
    from .result_metrics import monte_carlo as M
    run_list = Path(args.run_list).expanduser().resolve() if args.run_list else ROOT / "normal_21_day_runs.csv"
    rows = sorted(_read_csv_rows(run_list), key=lambda r: int(r["order"]))
    if args.runs:
        rows = rows[:args.runs]
    runs = [r["run"] for r in rows]
    if len(set(runs)) != len(runs) or len(runs) < 2:
        raise ValueError("The run list needs at least two distinct runs.")
    out = _new_directory(args.output)
    levels = _load_records(Path(args.level_records).expanduser().resolve(), runs)
    services = _load_records(Path(args.service_records).expanduser().resolve(), runs)
    n = len(runs)
    Q, tw = M.busiest_district_quantities(levels, services)
    trace = M.bootstrap_trace(Q, _checkpoints(n))
    trace["hours_after_window_start_of_point"] = tw[trace.index_of_point.to_numpy()]
    trace.loc[trace.quantity == "normal.wt", "uncertainty_pct"] = np.nan
    trace.to_csv(out / "uncertainty_by_number_of_runs.csv", index=False, float_format="%.17g")
    peak = M.network_busiest_half_hour(M.six_district_network_curves(levels, services))
    _write_json(out / "normal_table_six_district.json", peak)
    report = dict(analysis="six district normal operation over runs of 21 days", runs=n, run_list=str(run_list),
                  checkpoints=_checkpoints(n), bootstrap_resamples=M.B, generator_seed=M.GENERATOR_SEED, simulations_started=0)
    figure = None
    if args.published_daily_trace:
        trace_frame, kind = _published_trace(args.published_daily_trace)
        order = sorted(range(n), key=lambda i: runs[i])          # the figure builder read the runs in file name order
        values, curves = M.normal_figure_values([levels[i] for i in order], trace_frame)
        _write_json(out / "figure7_values.json", values)
        curves.to_csv(out / "figure7_band_values.csv", index=False, float_format="%.17g")
        figure = (values, curves)
        report["published_daily_trace"] = kind
    if args.check_reference:
        report["reference_check"] = check_normal(out, trace, peak, figure, args.normal_statistics)
    _write_json(out / "MONTE_CARLO_REPORT.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "reference_check"} | (
        {"reference_check": report["reference_check"]["summary"]} if args.check_reference else {}), indent=1))
    return 0 if not args.check_reference or report["reference_check"]["summary"]["all_equal"] else 3


def check_normal(out: Path, trace, peak, figure, statistics_file) -> dict:
    import pandas as pd
    ref = pd.read_csv(REFERENCES / "uncertainty_by_number_of_runs.csv", float_precision="round_trip")
    ref = ref[ref.quantity.str.startswith("normal.")]
    T = trace.set_index(["quantity", "n"])
    full = []
    for r in ref.itertuples(index=False):
        if (r.quantity, r.n) in T.index:
            for col in ("point", "ci_lo", "ci_hi", "uncertainty_pct"):
                full.append((f"{r.quantity} n={r.n} {col}", T.loc[(r.quantity, r.n), col], getattr(r, col)))
    pv = {"Section 4 exhibit (b)": [], "SD Table S28": [], "Normal operation table": [], "SD Table S27": []}
    printed = []
    w20 = pd.read_csv(statistics_file, float_precision="round_trip").set_index("metric") if statistics_file else None
    s27col = {"mean": "W20_mean", "interval_half_width": "W20_ci95_half", "central_run_range_low_pct": "W20_p2_5_rel_pct",
              "central_run_range_high_pct": "W20_p97_5_rel_pct", "week3_change_pct": "W20_w3_vs_w2_full_pct"}
    for r in _reference_rows(tuple(pv)):
        if r["table"] in ("Section 4 exhibit (b)", "SD Table S28"):
            if not r["quantity"].startswith("normal."):
                continue
            n = 300 if r["part"] == "estimate_300" else int(r["part"].split("_")[1])
            if (r["quantity"], n) not in T.index:
                continue
            if r["quantity"] == "normal.wt":            # printed as 0 min; its uncertainty is not given
                pv[r["table"]].append(round(float(T.loc[(r["quantity"], n), "point"])) == 0)
                continue
            mine = float(T.loc[(r["quantity"], n), "point" if r["part"] == "estimate_300" else "uncertainty_pct"])
        elif r["table"] == "Normal operation table":
            case, ind = r["quantity"].split(".")
            if case != "six":
                continue
            mine = float(peak[ind][r["part"].split(":")[1]])
        else:
            if w20 is None:
                continue
            mine = float(w20.loc[r["quantity"], s27col[r["part"]]])
        pv[r["table"]].append(_printed_matches(mine, r["printed_number"], r["decimals"]))
        printed.append((f"{r['table']}: {r['quantity']} {r['part']}", mine, r["full_precision"]))
    result = dict(full_precision=_compare_numbers(full), printed_cells_full_precision=_compare_numbers(printed),
                  printed_cells={k: dict(compared=len(v), equal=sum(v)) for k, v in pv.items()})
    if w20 is None:
        result["sd_table_s27"] = "not compared: pass --normal-statistics with the statistics file of evcn analyse-paper --paper simulator"
    if figure is not None:
        values, curves = figure
        refv = json.loads((REFERENCES / "figure7_values.json").read_text())

        def flat(d, p=""):
            for k, v in d.items():
                if isinstance(v, dict):
                    yield from flat(v, p + k + "/")
                else:
                    yield p + k, v
        a, b = dict(flat(values)), dict(flat(refv))
        result["figure7_values"] = _compare_numbers([(k, a[k], b[k]) for k in b])
        fr = pd.read_csv(REFERENCES / "figure7_band_curves.csv", float_precision="round_trip")
        rows = []
        if len(fr) == len(curves) and (fr.panel.to_numpy() == curves.panel.to_numpy()).all():
            for col in ("hour", "mean", "p05", "p95"):
                rows += [(f"figure 7 {p} {h} {col}", x, y) for p, h, x, y in zip(curves.panel, curves.hour, curves[col], fr[col])]
        else:
            rows.append(("figure 7 rows", len(curves), len(fr)))
        result["figure7_band_values"] = _compare_numbers(rows)
    parts = [result["full_precision"], result["printed_cells_full_precision"]] + (
        [result["figure7_values"], result["figure7_band_values"]] if figure is not None else [])
    printed_ok = all(v["compared"] == v["equal"] for v in result["printed_cells"].values())
    result["summary"] = dict(all_printed_values_equal=printed_ok,
                             all_equal=printed_ok and all(p["compared"] == p["equal"] for p in parts),
                             printed_cells=sum(v["compared"] for v in result["printed_cells"].values()),
                             full_precision_values=result["full_precision"]["compared"])
    _write_json(out / "REFERENCE_CHECK.json", result)
    return result


# ---------------------------------------------------------------------------------------------- Berlin normal operation
def _berlin_one(job):
    from .result_metrics.monte_carlo import berlin_service_record
    run_dir, scratch = job
    return berlin_service_record(Path(run_dir), Path(scratch))


def berlin_normal(args) -> int:
    import numpy as np
    from .result_metrics import monte_carlo as M
    runs_root = Path(args.berlin_runs).expanduser().resolve()
    rows = _read_csv_rows(ROOT / "berlin_normal_runs.csv")
    out = _new_directory(args.output)
    report = dict(analysis="Berlin normal operation, whole city at its busiest half hour", simulations_started=0, fleets={})
    services = {}
    if args.service_records:
        src = Path(args.service_records).expanduser().resolve()
        for r in rows:
            with np.load(src / f"{r['run']}.npz", allow_pickle=False) as z:
                services[r["run"]] = {k: z[k] for k in z.files}
        report["service_records"] = str(src)
    else:
        (out / "service_records").mkdir()
        jobs = [(runs_root / r["run"], out / "scratch") for r in rows]
        with ProcessPoolExecutor(_workers(args.workers)) as pool:
            results = list(pool.map(_berlin_one, jobs))
        for r, (rec, info) in zip(rows, results):
            np.savez_compressed(out / "service_records" / f"{r['run']}.npz", **rec)
            services[r["run"]] = rec
            report.setdefault("service_info", {})[r["run"]] = info
    peaks = {}
    for fleet, case in (("present day", "bp"), ("2030", "b30")):
        fr = [r for r in rows if r["fleet"] == fleet]
        cv = M.berlin_network_curves([runs_root / r["run"] for r in fr], [services[r["run"]] for r in fr])
        peaks[case] = M.network_busiest_half_hour(cv)
        report["fleets"][fleet] = dict(runs=len(fr), busiest_half_hour=f"{peaks[case]['day']} {peaks[case]['clock']}")
    _write_json(out / "normal_table_berlin.json", peaks)
    if args.check_reference:
        pv, printed = [], []
        for r in _reference_rows(("Normal operation table",)):
            case, ind = r["quantity"].split(".")
            if case not in peaks:
                continue
            mine = float(peaks[case][ind][r["part"].split(":")[1]])
            pv.append(_printed_matches(mine, r["printed_number"], r["decimals"]))
            printed.append((f"{r['quantity']} {r['part']}", mine, r["full_precision"]))
        res = dict(printed_cells=dict(compared=len(pv), equal=sum(pv)), printed_cells_full_precision=_compare_numbers(printed))
        res["summary"] = dict(all_printed_values_equal=len(pv) == sum(pv),
                              all_equal=len(pv) == sum(pv) and res["printed_cells_full_precision"]["compared"] == res["printed_cells_full_precision"]["equal"],
                              printed_cells=len(pv))
        _write_json(out / "REFERENCE_CHECK.json", res)
        report["reference_check"] = res
    _write_json(out / "MONTE_CARLO_REPORT.json", report)
    print(json.dumps({k: v for k, v in report.items() if k not in ("reference_check", "service_info")} | (
        {"reference_check": report["reference_check"]["summary"]} if args.check_reference else {}), indent=1))
    return 0 if not args.check_reference or report["reference_check"]["summary"]["all_equal"] else 3


# ---------------------------------------------------------------------------------------------- per run records
def _members_from_archive(archive: Path, names) -> dict:
    """Read the named members of a run archive (.tar.zst, needs the zstd program, or .tar/.tar.gz) without unpacking it."""
    archive = Path(archive)
    sidecar = archive.with_name(archive.name + ".sha256")
    if sidecar.exists() and _sha(archive) != sidecar.read_text().split()[0]:
        raise ValueError(f"Archive differs from its .sha256 file: {archive}")
    mem = {}
    if archive.name.endswith(".zst"):
        import shutil
        zstd = shutil.which("zstd")
        if not zstd:
            raise ValueError("Reading a .tar.zst archive needs the zstd program on the PATH.")
        proc = subprocess.Popen([zstd, "-q", "-dc", str(archive)], stdout=subprocess.PIPE)
        stream = tarfile.open(fileobj=proc.stdout, mode="r|")
    else:
        proc, stream = None, tarfile.open(archive, mode="r:*")
    with stream as tf:
        for m in tf:
            nm = m.name.split("/", 1)[-1]
            if nm in names and m.isfile():
                mem[nm] = tf.extractfile(m).read()
    if proc is not None:
        proc.stdout.close()
        proc.wait()
    return mem


def _members_from_directory(directory: Path, names) -> dict:
    mem = {}
    for nm in names:
        p = Path(directory) / nm
        if not p.exists() and Path(str(p) + ".gz").exists():
            import gzip
            mem[nm] = gzip.decompress(Path(str(p) + ".gz").read_bytes())
        elif p.exists():
            mem[nm] = p.read_bytes()
    return mem


def record_normal_run(args) -> int:
    import numpy as np
    from .result_metrics.monte_carlo import normal_run_record, normal_service_record
    source = Path(args.run_archive or args.run_directory).expanduser().resolve()
    mem = (_members_from_archive(source, NORMAL_RUN_MEMBERS) if args.run_archive
           else _members_from_directory(source, NORMAL_RUN_MEMBERS))
    missing = [nm for nm in NORMAL_RUN_MEMBERS if nm not in mem and nm != "FILE_MANIFEST.json"]
    if missing:
        raise ValueError(f"The run lacks {missing}")
    checked = []
    if "FILE_MANIFEST.json" in mem:
        files = json.loads(mem["FILE_MANIFEST.json"])["files"]
        for nm in NORMAL_RUN_MEMBERS[1:]:
            if nm in files:
                want = files[nm]["sha256"] if isinstance(files[nm], dict) else files[nm]
                if hashlib.sha256(mem[nm]).hexdigest() != want:
                    raise ValueError(f"{nm} differs from the run's FILE_MANIFEST.json")
                checked.append(nm)
    run = args.run_name or source.name.split(".tar")[0]
    out = Path(args.output).expanduser().resolve()
    level_path, service_path = out / "level_records" / f"{run}.npz", out / "service_records" / f"{run}.npz"
    for p in (level_path, service_path):
        if p.exists():
            raise ValueError(f"{p} exists and stays unchanged.")
        p.parent.mkdir(parents=True, exist_ok=True)
    level = normal_run_record(mem["aggregated_metrics.csv"], mem["charging_events.csv"])
    service, info = normal_service_record(mem, Path(args.station_table).expanduser().resolve(), out / "scratch")
    np.savez_compressed(level_path, **level)
    np.savez_compressed(service_path, **service)
    receipt = dict(run=run, source=str(source), members_checked_against_file_manifest=checked, strandings=info["n_strand"],
                   strandings_after_a_failed_search=info["n_chain"], level_record=str(level_path), service_record=str(service_path),
                   simulations_started=0)
    _write_json(out / f"{run}.receipt.json", receipt)
    print(json.dumps(receipt, indent=1))
    return 0


def record_berlin_service(args) -> int:
    import numpy as np
    from .result_metrics.monte_carlo import berlin_service_record
    run_dir = Path(args.run_directory).expanduser().resolve()
    out = Path(args.output).expanduser().resolve()
    target = out / f"{run_dir.name}.npz"
    if target.exists():
        raise ValueError(f"{target} exists and stays unchanged.")
    out.mkdir(parents=True, exist_ok=True)
    rec, info = berlin_service_record(run_dir, out / "scratch")
    np.savez_compressed(target, **rec)
    print(json.dumps(dict(run=run_dir.name, record=str(target), **info, simulations_started=0), indent=1))
    return 0


# ---------------------------------------------------------------------------------------------- command line
def add_parser(sub) -> None:
    mc = sub.add_parser("monte-carlo", help="Monte Carlo statistics of the simulator paper from saved per run results; runs no simulation.")
    act = mc.add_subparsers(dest="monte_carlo", required=True)
    o = act.add_parser("outage", help="Six district outage comparison over matched sets: Table 3 means and intervals, uncertainty by number of runs, outage figure bands.")
    o.add_argument("--measurement-root", action="append", required=True,
                   help="Folder with saved measurements (runs/<family>-<seed>/ or measures/W20__<run>__s<seed>/); repeat for several folders.")
    o.add_argument("--set-list", help="CSV with order and seed of the matched sets; default: the 786 sets in their order of use (the first 300 are those of the paper).")
    o.add_argument("--sets", type=int, help="Use only the first N sets of the list, for example 300.")
    o.add_argument("--workers", type=int, default=1, help="Processes that read the saved measurements (default 1).")
    o.add_argument("--output", required=True, help="A new output directory.")
    o.add_argument("--check-reference", action="store_true", help="After the calculation, compare with the stored reference values.")
    n = act.add_parser("normal", help="Six district normal operation over the runs of 21 days: uncertainty of the busiest district, normal figure values and bands, whole network at its busiest half hour.")
    n.add_argument("--level-records", required=True, help="Folder of per run level records (<run>.npz), written by record-normal-run.")
    n.add_argument("--service-records", required=True, help="Folder of per run service records (<run>.npz), written by record-normal-run.")
    n.add_argument("--run-list", help="CSV with order and run; default: the 300 runs of 21 days in the order of the seed list.")
    n.add_argument("--runs", type=int, help="Use only the first N runs of the list.")
    n.add_argument("--published-daily-trace", help="Published daily load trace for the correlation of the normal figure: the published JSON file or normal_data.pkl of the six district dataset.")
    n.add_argument("--normal-statistics", help="Optional: the normal operation statistics file written by evcn analyse-paper --paper simulator, to check the summary of the 300 runs.")
    n.add_argument("--output", required=True)
    n.add_argument("--check-reference", action="store_true")
    b = act.add_parser("berlin-normal", help="Berlin normal operation (10 runs per fleet): whole city at its busiest half hour.")
    b.add_argument("--berlin-runs", required=True, help="Folder with the Berlin run folders BE__normal__s<seed> and BE2030__normal__s<seed>.")
    b.add_argument("--service-records", help="Optional folder of per run city service records (<run>.npz); default: calculated here.")
    b.add_argument("--workers", type=int, default=1)
    b.add_argument("--output", required=True)
    b.add_argument("--check-reference", action="store_true")
    r = act.add_parser("record-normal-run", help="Write the level and service records of one six district run of 21 days.")
    src = r.add_mutually_exclusive_group(required=True)
    src.add_argument("--run-archive", help="Run archive (.tar.zst needs the zstd program).")
    src.add_argument("--run-directory", help="Finished run folder.")
    r.add_argument("--run-name", help="Name of the records; default: the archive or folder name.")
    r.add_argument("--station-table", required=True, help="district_stations.csv of the network used by the run.")
    r.add_argument("--output", required=True, help="Folder that receives level_records/ and service_records/.")
    s = act.add_parser("record-berlin-service", help="Write the city service record of one Berlin normal run.")
    s.add_argument("--run-directory", required=True)
    s.add_argument("--output", required=True)


def main(args) -> int:
    return {"outage": outage, "normal": normal, "berlin-normal": berlin_normal, "record-normal-run": record_normal_run,
            "record-berlin-service": record_berlin_service}[args.monte_carlo](args)
