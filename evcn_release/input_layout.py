"""Resolve supplied data-package contracts without changing model settings."""
from __future__ import annotations

import json
from pathlib import Path


class InputLayout:
    def __init__(self, args, profile: dict):
        self.data_root = Path(args.data_root).expanduser().resolve() if args.data_root else None
        self.dataset_root = Path(args.dataset_root).expanduser().resolve() if args.dataset_root else None
        self.shared_root = Path(args.shared_dataset_root).expanduser().resolve() if args.shared_dataset_root else None
        self.source_variant = "legacy" if profile["method"] == "daily-activity" else "current"
        self.implementation = profile["implementation"]
        self.bindings = []
        self.roots = [p for p in [self.data_root, self.dataset_root, self.shared_root] if p]
        if self.dataset_root:
            self._read_contract(self.dataset_root, shared_sources_only=False)
            if self.shared_root:
                self._read_contract(self.shared_root, shared_sources_only=True)
        elif self.shared_root:
            raise ValueError("--shared-dataset-root is used together with --dataset-root.")

    def _read_contract(self, root: Path, *, shared_sources_only: bool) -> None:
        contract = root / "INPUT_PATH_CONTRACT.json"
        if not contract.is_file():
            raise ValueError(f"No INPUT_PATH_CONTRACT.json in the supplied dataset directory: {root}")
        data = json.loads(contract.read_text(encoding="utf-8"))
        for entry in data.get("bindings", []):
            include = entry.get("include_implementations")
            exclude = entry.get("exclude_implementations", [])
            for field, values in [("include_implementations", include), ("exclude_implementations", exclude)]:
                if values is not None and (not isinstance(values, list) or not all(isinstance(value, str) for value in values)):
                    raise ValueError(f"Dataset {field} must be a list of implementation keys.")
            if include is not None and self.implementation not in include:
                continue
            if self.implementation in exclude:
                continue
            if entry.get("alternative", False):
                continue
            relative = Path(entry["dataset_path"])
            engine = Path(entry["engine_path"])
            if relative.is_absolute() or ".." in relative.parts or engine.is_absolute() or ".." in engine.parts or not engine.parts or engine.parts[0] != "data":
                raise ValueError("Dataset contract contains a path outside its permitted relative input layout.")
            is_source = engine.as_posix() == "data/sources"
            if shared_sources_only and not is_source:
                continue
            if is_source and relative.parts[-1] in {"current", "legacy"} and relative.parts[-1] != self.source_variant:
                continue
            if any(binding["engine"] == engine for binding in self.bindings):
                raise ValueError(f"Dataset contract has an ambiguous binding for {engine}; select one compatible source.")
            self.bindings.append({"engine": engine, "source": root / relative, "authority": root})

    def resolve(self, engine_path: str) -> tuple[Path, Path] | None:
        path = Path(engine_path)
        if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "data":
            raise ValueError(f"Expected a relative data/... input path, received {engine_path!r}.")
        if self.data_root:
            return self.data_root / path.relative_to("data"), self.data_root
        candidates = [entry for entry in self.bindings if path == entry["engine"] or path.is_relative_to(entry["engine"])]
        if not candidates:
            return None
        entry = max(candidates, key=lambda item: len(item["engine"].parts))
        return entry["source"] / path.relative_to(entry["engine"]), entry["authority"]

    def description(self) -> dict:
        return {"data_root": str(self.data_root) if self.data_root else None,
                "dataset_root": str(self.dataset_root) if self.dataset_root else None,
                "shared_dataset_root": str(self.shared_root) if self.shared_root else None,
                "preserved_implementation": self.implementation,
                "source_table_variant": self.source_variant if self.dataset_root else "supplied canonical data directory"}
