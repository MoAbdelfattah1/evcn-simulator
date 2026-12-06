"""Original Berlin response means with explicit completed-run input bindings.

The adapter changes file lookup and output locations only. Service sums use the
retained request/search/towing scorer; UF and electrical means retain the
original Berlin group and matched-normal rules. It does not simulate vehicles.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import warnings
import numpy as np
import pandas as pd

from ..recording import csv_path, file_sha256
from .simulator_service import score_run
from .simulator_reported_mean import _bind_records, _dump, _check_configuration
from .simulator_mean_core import fmt

SEEDS = [42 + 100_000 * k for k in range(10)]
RESP = ["none", "het", "uniform"]
NAMES = {"none": "routine", "het": "mixed", "uniform": "precautionary"}
TAG = {"normal": "normal", **{r: "koep_" + r for r in RESP}}
BE_ON = 62.0 + 10.0 / 60.0
WIN = 31.2 + 48.0
DAYS = ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]
STEPS = np.arange(-12.0, 96.0, 0.5)
H = np.arange(0.0, 240.0, 0.5)


def clock(t):
    m = int(round((BE_ON + t) * 60))
    return f"{DAYS[(m // 1440) % 7]} {(m % 1440) // 60:02d}:{m % 60:02d}"


def ratio(S, N):
    with np.errstate(all="ignore"):
        return np.where(N > 0, S / np.maximum(N, 1e-12), np.nan)


def _aggregate(raw, records):
    """Read the selected interval recording without changing its stored values."""
    config = json.loads((raw / "config_snapshot.json").read_text())
    warm = int(config["simulation"]["warmup_days"])
    cols = {"day", "day_type", "district_id", "time_bin", "hour_of_day", "uf", "num_chargers",
            "nvd_delta", "tlr", "nvd_valid", "tlr_valid"}
    a = pd.read_csv(csv_path(records, "aggregated_metrics.csv"), usecols=lambda c: c in cols, low_memory=False)
    required = cols - {"day_type"}
    if not required.issubset(a.columns):
        raise ValueError(f"Selected interval recording lacks required columns: {sorted(required - set(a.columns))}")
    if set(a.district_id.unique()) - {0, *range(1, 59)}:
        raise ValueError("This Berlin calculation requires the original 58 planning-area IDs.")
    a = a[a.district_id > 0].copy()
    # The original grid arrays use all clock-aligned recorded days, before the UF warm-up filter.
    grid = {m: np.full((58, len(H)), np.nan) for m in ["nvd_delta", "tlr"]}
    a.loc[~a.nvd_valid.astype(bool), "nvd_delta"] = np.nan
    a.loc[~a.tlr_valid.astype(bool), "tlr"] = np.nan
    h = (a.day - 1) * 24 + a.time_bin / 2.0
    ix = np.round(h * 2).astype(int).to_numpy()
    ok = (ix >= 0) & (ix < len(H))
    areas = a.district_id.to_numpy(int) - 1
    for metric in grid:
        grid[metric][areas[ok], ix[ok]] = a[metric].to_numpy(float)[ok]
    # This is the UF part of dash.prepare, without constructing unused episode windows.
    a = a[a.day > warm].copy()
    a["rel_day"] = a.day - warm
    a["t"] = (a.rel_day - 1) * 24.0 + a.hour_of_day
    a["uf_ok"] = a.uf
    o = config.get("outage") or {}
    if o.get("enabled"):
        start = (int(o["injection_day"]) - 1 - warm) * 24.0 + float(o["outage_start_hour"])
        end = start + float(o["outage_duration_h"])
        dark = a.district_id.isin(o["outage_districts"]) & (a.t >= start) & (a.t < end)
        a["uf_ok"] = a.uf.where(~dark)
    else:
        start = BE_ON - warm * 24.0
    return a, grid, start


def group_uf(outage, normal, start, groups):
    """Port-weighted group UF; original day-type/half-hour/area normal profile."""
    ufp = normal.groupby(["day_type", "time_bin", "district_id"]).uf.mean()
    a = outage.merge(ufp.rename("ufn").reset_index(), on=["day_type", "time_bin", "district_id"], how="left")
    out = {}
    for g, ds in groups.items():
        x = a[a.district_id.isin(ds)]
        ok = x.uf_ok.notna()
        x = x.assign(po=x.num_chargers.where(ok, 0.0), uo=(x.uf_ok * x.num_chargers).where(ok, 0.0),
                     un=(x.ufn * x.num_chargers).where(ok, 0.0))
        gg = x.groupby("t")[["po", "uo", "un"]].sum()
        ufo, ufn = gg.uo / gg.po.where(gg.po > 0), gg.un / gg.po.where(gg.po > 0)
        inc = np.maximum(0.0, 100 * (ufo - ufn) / np.maximum(ufn, 0.05))
        out[g] = dict(t_uf=(gg.index.to_numpy() - start).astype(np.float32), uf=ufo.to_numpy(np.float32),
                      uf_n=ufn.to_numpy(np.float32), uf_inc=inc.to_numpy(np.float32))
    return out


def table_rows(OD, G, CV, ring):
    """Original v25_final3 table arithmetic; final target values are not inputs."""
    ts = OD["steps"]
    gs = lambda t, s, k: sum(OD["data"][f"BE__{TAG[t]}__s{s}"]["res"][a][k] for a in ring)
    rows = []
    for r in RESP:
        R, W, NR, NW = [], [], [], []
        for s in SEEDS:
            R.append(ratio(gs(r, s, "rS"), gs(r, s, "rN")) - ratio(gs("normal", s, "rS"), gs("normal", s, "rN")))
            W.append(np.where(gs(r, s, "wN") > 0, gs(r, s, "wS") / np.maximum(gs(r, s, "wN"), 1), 0.0)
                     - np.where(gs("normal", s, "wN") > 0, gs("normal", s, "wS") / np.maximum(gs("normal", s, "wN"), 1), 0.0))
            NR.append(gs(r, s, "rN"))
            NW.append(gs(r, s, "wN"))
        R, W, NR, NW = map(np.array, (R, W, NR, NW))
        tu = np.asarray(CV[r][SEEDS[0]]["ring"]["t_uf"], float)
        U = np.array([CV[r][s]["ring"]["uf_inc"] for s in SEEDS], float)
        gh = G["h"] - BE_ON
        ai = [a - 1 for a in ring]
        with np.errstate(all="ignore"):
            NV = np.nanmean(G["data"][r]["nvd_delta"][:, ai, :], 1) - np.nanmean(G["data"]["normal"]["nvd_delta"][:, ai, :], 1)
            TL = np.nanmean(G["data"][r]["tlr"][:, ai, :], 1) - np.nanmean(G["data"]["normal"]["tlr"][:, ai, :], 1)
        series = {"uf": (tu, U, None, True), "rel": (ts, R, NR, False), "wt": (ts, W, NW, False),
                  "nvd": (gh, NV, None, True), "tlr": (gh, TL, None, True)}
        for k, (t, X, N, al) in series.items():
            w = ((t > -0.5 + 1e-9) if al else (t >= -1e-9)) & (t < WIN - 1e-9)
            with np.errstate(all="ignore"):
                m = np.nanmean(X, 0)
            idx = np.where(w & np.isfinite(m))[0]
            if not len(idx):
                raise ValueError(f"No finite {r}/{k} observation in the original analysis window.")
            j = idx[np.argmin(m[idx])] if k == "rel" else idx[np.argmax(m[idx])]
            row = dict(resp=r, ind=k, value=float(m[j]), t=float(t[j]), clock=clock(float(t[j])),
                       seed_lo=float(np.nanmin(X[:, j])), seed_hi=float(np.nanmax(X[:, j])))
            if N is not None:
                row["n_mean"] = float(N[:, j].mean())
                row["n_min"] = float(N[:, j].min())
                X10 = np.where(N >= 10, X, np.nan)
                with np.errstate(all="ignore"):
                    m10 = np.nanmean(X10, 0)
                ok = idx[np.isfinite(m10[idx])]
                j10 = ok[np.argmin(m10[ok])] if k == "rel" else ok[np.argmax(m10[ok])]
                row.update(value_min10=float(m10[j10]), clock_min10=clock(float(t[j10])),
                           seeds_at_min10=int(np.isfinite(X10[:, j10]).sum()), n_mean_min10=float(N[:, j10].mean()))
            rows.append(row)
    return rows


def _band(t, X):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return pd.DataFrame({"relative_time_h": t, "mean": np.nanmean(X, 0),
                             "seed_min": np.nanmin(X, 0), "seed_max": np.nanmax(X, 0)})


def write_curves(output, OD, G, CV, groups):
    """Export original plotted group lines and their ten-seed ranges.

    Service plots use interval ends (+0.5 h); the table uses interval starts.
    Waiting plots are absolute waiting, whereas table cells are matched-normal changes.
    """
    for r in RESP:
        for g, areas in groups.items():
            sums = lambda family, seed, k: sum(OD["data"][f"BE__{TAG[family]}__s{seed}"]["res"][a][k] for a in areas)
            R, W, W0 = [], [], []
            for s in SEEDS:
                no, so = sums(r, s, "rN"), sums(r, s, "rS")
                nn, sn = sums("normal", s, "rN"), sums("normal", s, "rS")
                R.append(np.where(no > 0, so / np.maximum(no, 1), np.nan) - np.where(nn > 0, sn / np.maximum(nn, 1), np.nan))
                n, w = sums(r, s, "wN"), sums(r, s, "wS")
                W.append(np.where(n > 0, w / np.maximum(n, 1), 0.0))
                n, w = sums("normal", s, "wN"), sums("normal", s, "wS")
                W0.append(np.where(n > 0, w / np.maximum(n, 1), 0.0))
            base = f"{NAMES[r]}_{g}"
            _band(OD["steps"] + 0.5, np.asarray(R)).to_csv(output / (base + "_reliability_change.csv"), index=False)
            _band(OD["steps"] + 0.5, np.asarray(W)).to_csv(output / (base + "_waiting_minutes.csv"), index=False)
            _band(OD["steps"] + 0.5, np.asarray(W0)).to_csv(output / (base + "_normal_waiting_minutes.csv"), index=False)
            t = CV[r][SEEDS[0]][g]["t_uf"].astype(float)
            X = np.array([CV[r][s][g]["uf_inc"] for s in SEEDS], float)
            _band(t, X).to_csv(output / (base + "_utilisation_increase_percent.csv"), index=False)


def main(args, example):
    from ..reproduction import _resource, _expectations
    if getattr(args, "write_results_map_template", None):
        target = Path(args.write_results_map_template).expanduser().resolve()
        if target.exists():
            raise ValueError("Refusing to overwrite an existing results map.")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_resource(example["results_map_template"]), target)
        print(f"Wrote forty-run Berlin results-map template: {target}")
        return 0
    if not args.results_map:
        raise ValueError("This analysis requires --results-map for the forty completed Berlin runs; it does not execute a fleet campaign.")
    if args.prepare_only:
        raise ValueError("This command analyses completed runs. Use run/prepare for individual physical simulations.")
    if not args.output:
        raise ValueError("Supply a new --output directory.")
    output = Path(args.output).expanduser().resolve()
    software = Path(__file__).resolve().parents[2]
    if output == software or output.is_relative_to(software) or software.is_relative_to(output):
        raise ValueError("Keep analysis output separate from the software directory.")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite a nonempty output directory.")
    supplied = json.loads(Path(args.results_map).expanduser().read_text())
    runs = example["runs"]
    if not isinstance(supplied, dict) or set(supplied) != {r["id"] for r in runs}:
        raise ValueError("The map must contain exactly the forty original IDs from the template.")
    plans = []
    for run in runs:
        entry = supplied[run["id"]]
        if not isinstance(entry, dict) or not all(entry.get(k) for k in ["raw", "records", "episodes"]):
            raise ValueError("Each Berlin map entry requires raw, records and episodes paths, identifying its selected observation stage.")
        paths = {k: Path(entry[k]).expanduser().resolve() for k in ["raw", "records", "episodes"]}
        for p in paths.values():
            if output == p or output.is_relative_to(p) or p.is_relative_to(output):
                raise ValueError("Keep analysis output separate from every supplied input path.")
        snap = paths["raw"] / "config_snapshot.json"
        _check_configuration(paths["raw"], run)
        config = json.loads(snap.read_text())
        if int(config.get("seed", -1)) != run["seed"]:
            raise ValueError(f"{run['id']}: seed mismatch.")
        plans.append((run, entry, paths))
    output.mkdir(parents=True, exist_ok=True)
    _dump(output / "comparison_definition.json", example)
    OD = {"steps": STEPS, "data": {}}
    G = {"h": H, "data": {k: {m: [] for m in ["nvd_delta", "tlr"]} for k in ["normal", *RESP]}}
    aggs, starts, evidence = {}, {}, []
    for run, entry, paths in plans:
        case = output / "analysis" / run["id"]
        case.mkdir(parents=True)
        view, recording = _bind_records(paths["raw"], entry, case, None)
        result, info = score_run(paths["raw"], view, {a: [a] for a in range(1, 59)}, STEPS, BE_ON)
        OD["data"][run["id"]] = {"res": result, "info": info}
        np.savez_compressed(case / "service_sums.npz", steps=STEPS,
                            **{f"A{a}_{k}": v for a, values in result.items() for k, v in values.items()})
        agg, grid, start = _aggregate(paths["raw"], view)
        family = "normal" if run["family"] == "normal" else run["family"].replace("koep_", "")
        aggs[(family, run["seed"])] = agg
        starts[(family, run["seed"])] = start
        for metric in grid:
            G["data"][family][metric].append(grid[metric])
        evidence.append({"id": run["id"], "seed": run["seed"], "config_snapshot_sha256": file_sha256(paths["raw"] / "config_snapshot.json"),
                         "recording_stage": recording, "raw_charging_events_sha256": file_sha256(csv_path(paths["raw"], "charging_events.csv")),
                         "service_stage": "recalculated original service sums from raw events and the explicitly selected recording stage",
                         "uf_stage": "recalculated from selected interval UF and same-seed normal profile",
                         "grid_stage": "selected interval electrical fields with original validity masks; no isolated-area replay substituted"})
        _dump(output / "stage_evidence.json", evidence)
        print(f"Analysed {run['id']}", flush=True)
    for family in G["data"]:
        for metric in G["data"][family]:
            G["data"][family][metric] = np.array(G["data"][family][metric])
    CV = {r: {s: group_uf(aggs[(r, s)], aggs[("normal", s)], starts[(r, s)], example["groups"]) for s in SEEDS} for r in RESP}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        rows = table_rows(OD, G, CV, example["groups"]["ring"])
        write_curves(output, OD, G, CV, example["groups"])
    metrics = {}
    for row in rows:
        row["response"] = NAMES[row["resp"]]
        row["formatted_value"] = fmt(row["value"], example["reported_format_decimals"][row["ind"]], tex=False)
        metrics[f"{row['response']}.{row['ind']}"] = row["value"]
    pd.DataFrame(rows).to_csv(output / "reported_results.csv", index=False)
    # Expectations are read only after all observations, group sums and table values have been calculated.
    checks = _expectations(metrics, example["expected_metrics"])
    passed = all(x["matches"] for x in checks.values())
    report = {"example": args.example, "scope": example["reference_scope"], "action": "analyse supplied completed results",
              "runs": len(runs), "seeds": SEEDS, "responses": [NAMES[r] for r in RESP], "vehicles": 65719,
              "table_location": "ring of thirteen planning areas around Köpenick", "ring_areas": example["groups"]["ring"],
              "table_rule": "pool service sums before ratios; port-weight UF; area-mean electrical values per seed; matched-normal difference, ten-seed mean, then peak/minimum",
              "interval_start_window_h": [0.0, WIN], "electrical_and_uf_onset_rule": "include the clock-aligned half-hour interval holding onset",
              "service_table_grid": "onset-relative half-hour starts", "service_plot_grid": "same intervals labelled by their ends",
              "waiting_table": "change from matched normal", "waiting_plot": "absolute outage and normal waiting in separate files",
              "checks": checks, "all_selected_metrics_match": passed, "stage_evidence": "stage_evidence.json",
              "source_provenance": example["source_provenance"]}
    _dump(output / "comparison_report.json", report)
    print(json.dumps(report, indent=2))
    return 0 if passed else 1
