"""Assemble a selected implementation and verify its complete source tree."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

RESOURCE_ROOT = Path(__file__).resolve().parent / "resources"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest() -> dict:
    return json.loads((RESOURCE_ROOT / "runtime_specs.json").read_text(encoding="utf-8"))


def tree_sha256(files: dict) -> str:
    body = "".join(f"{name}\t{files[name]['sha256']}\n" for name in sorted(files))
    return hashlib.sha256(body.encode()).hexdigest()


def setup_files(setup: str) -> tuple[dict[str, Path], dict]:
    records = manifest()
    if setup not in records["setups"]:
        raise ValueError("Unknown preserved execution setup.")
    spec = records["setups"][setup]
    base = records["bases"][spec["base"]]
    paths = {name: RESOURCE_ROOT / base["path"] / name for name in base["files"]}
    for name in spec["removed_paths"]:
        paths.pop(name, None)
    for name in spec["overlay_files"]:
        paths[name] = RESOURCE_ROOT / spec["overlay_path"] / name
    expected = spec["files"]
    if set(paths) != set(expected):
        raise ValueError("Execution setup has missing or extra source paths.")
    for name, source in paths.items():
        if Path(name).is_absolute() or ".." in Path(name).parts or not source.is_file() or source.is_symlink():
            raise ValueError("Execution setup contains an invalid source path.")
        if sha256(source) != expected[name]["sha256"]:
            raise ValueError("An implementation source file failed its byte-hash check.")
    if tree_sha256(expected) != spec["tree_sha256"]:
        raise ValueError("Execution setup failed its complete-tree hash check.")
    return paths, spec


def setup_file(setup: str, relative: str) -> Path | None:
    paths, _ = setup_files(setup)
    return paths.get(relative)


def reconstruct_runtime(setup: str, destination: Path) -> dict:
    destination = Path(destination)
    if destination.exists():
        raise ValueError("Execution reconstruction needs a new directory.")
    paths, spec = setup_files(setup)
    for relative, source in paths.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    actual = {str(file.relative_to(destination)): {"sha256": sha256(file)}
              for file in destination.rglob("*") if file.is_file()}
    if set(actual) != set(spec["files"]) or tree_sha256(actual) != spec["tree_sha256"]:
        raise ValueError("Assembled source differs from the selected implementation manifest.")
    return {"files_verified": len(actual), "exact_file_match": True,
            "full_tree_sha256": spec["tree_sha256"],
            "recorded_source_tree_sha256": spec.get("recorded_tree_sha256", spec["tree_sha256"]),
            "source_documentation_updated": spec.get("recorded_tree_sha256", spec["tree_sha256"]) != spec["tree_sha256"],
            "scientific_code_changed": False,
            "producing_run_source_fingerprint": spec.get("producing_run_source_fingerprint"),
            "source_inventory_note": spec.get("source_inventory_note")}


def verify_all_setups() -> dict:
    results = {}
    for setup in manifest()["setups"]:
        files, spec = setup_files(setup)
        results[setup] = {"files_verified": len(files), "full_tree_sha256": spec["tree_sha256"]}
    return {"checked_files": sum(item["files_verified"] for item in results.values()),
            "scientific_bases": len(manifest()["bases"]), "effective_setups": results,
            "mismatches": [], "scope": "Exact effective source/core-rule trees; not validation of scientific results."}
