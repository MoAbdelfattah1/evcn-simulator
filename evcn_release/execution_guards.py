"""Bind explicit historical external-input states before preparing a run."""
from __future__ import annotations
import copy
import hashlib
import json
from pathlib import Path


def _states():
    return json.loads((Path(__file__).parent / "resources" / "historical_schedule_states.json").read_text())["states"]


def _settings(value):
    if isinstance(value, dict):
        return {key: _settings(item) for key, item in value.items()
                if key not in {"results_dir", "output_dir", "metadata"} and not key.endswith("_doc")}
    if isinstance(value, list):
        return [_settings(item) for item in value]
    return value


def _settings_sha(configuration):
    return hashlib.sha256(json.dumps(_settings(configuration), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _settings_without_labels_sha(configuration):
    """The settings checksum without the top level labels that only name a run: scenario_id, mode and location_key."""
    return _settings_sha({key: item for key, item in configuration.items()
                          if key not in {"scenario_id", "mode", "location_key"}})


def _state_note(state):
    return {"condition_id": state["id"], "external_schedule_state": "none-loaded",
            "basis": "The original case-specific loader failed with FileNotFoundError [Errno 2]; no external schedule was consumed. The portable null explicitly preserves that state.",
            "original_snapshot_sha256": state["original_configuration_sha256"],
            "original_declared_reference_sha256": state["original_reference_sha256"],
            "source_log_sha256": state["source_log_sha256"],
            "source_warning_line_sha256": state["source_warning_line_sha256"],
            "forensic_report_sha256": state["forensic_report_sha256"]}


def prepare_execution_configuration(configuration, implementation):
    """Normalise only an exact evidenced historical configuration, never a path alone."""
    identity = _settings_sha(configuration)
    identity_without_labels = _settings_without_labels_sha(configuration)
    for state in _states():
        identities = {state["original_settings_sha256"], state["portable_settings_sha256"],
                      state["prior_disabled_descriptor_settings_sha256"]}
        if identity in identities or identity_without_labels == state["portable_settings_without_labels_sha256"]:
            if implementation != state["implementation"]:
                raise ValueError("This historical input state requires its matching daily-activities-controls-historical implementation.")
            if configuration.get("_shed_schedule_oracle"):
                raise ValueError("The original case loaded no external schedule; nonempty injected external schedule state is refused before workspace creation.")
            result = copy.deepcopy(configuration)
            result.pop("_historical_execution_disabled", None)
            result["shed_schedule_source"] = None
            result["_historical_schedule_state_doc"] = _state_note(state)
            return result
    validate_execution_configuration(configuration, implementation)
    note = configuration.get("_historical_schedule_state_doc")
    if note:
        raise ValueError("Historical source settings were modified outside the explicit interface. Start from the exact configuration and use explicit overrides, or supply a separate custom configuration without its historical provenance marker.")
    return configuration


def validate_execution_configuration(configuration, implementation):
    """Reject unknown disabled inputs and accidental activation of a failed reference."""
    if implementation == "chronological_city_energy_reference":
        from .normal_energy_inputs import validate_configuration
        validate_configuration(configuration)
    if configuration.get("_historical_execution_disabled"):
        raise ValueError("Unverified historical input descriptor: no workspace or simulation was created.")
    schedule = configuration.get("shed_schedule_source")
    if isinstance(schedule, dict):
        raise ValueError("Unverified historical schedule descriptor: no workspace or simulation was created.")
    states = _states()
    note = configuration.get("_historical_schedule_state_doc")
    if note:
        known = next((item for item in states if item["id"] == note.get("condition_id")), None)
        if known is None or implementation != known["implementation"] or note != _state_note(known):
            raise ValueError("Historical input-state provenance or implementation does not match; no workspace was created.")
        if schedule is not None or configuration.get("_shed_schedule_oracle"):
            raise ValueError("This recorded historical state has no external schedule. A nonnull source or nonempty injected schedule is refused before workspace creation.")
    if isinstance(schedule, str):
        digest = hashlib.sha256(schedule.encode()).hexdigest()
        if any(digest == item["original_reference_sha256"] for item in states):
            raise ValueError("A known failed historical reference cannot be loaded under different settings. Use the exact evidenced configuration or an explicitly separate custom input; no workspace was created.")


def validate_preparation_inputs(args, profile, configuration):
    """Pin the original data/cache family before creating a known-case workspace."""
    validate_execution_configuration(configuration, profile["implementation"])
    if profile["implementation"] == "chronological_city_energy_reference":
        from .normal_energy_inputs import check_inputs
        check_inputs(args, profile, configuration)
        return
    note = configuration.get("_historical_schedule_state_doc")
    if not note:
        return
    from .input_layout import InputLayout
    state = next(item for item in _states() if item["id"] == note["condition_id"])
    layout = InputLayout(args, profile)
    for item in state["expected_inputs"]:
        resolved = layout.resolve(item["engine_path"])
        if not resolved or not resolved[0].is_file():
            from .network_rebuild import accept_built_network
            if accept_built_network(item, layout, args, profile, configuration):
                continue
            raise ValueError("Missing exact historical input " + item["engine_path"] + "; no workspace was created.")
        if hashlib.sha256(resolved[0].read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("Historical input identity does not match " + item["engine_path"] + "; no workspace was created.")
