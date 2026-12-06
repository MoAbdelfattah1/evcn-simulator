"""Data-gated public-point eligibility.

No connector or operator restriction is inferred from power, operator name or
vehicle model.  Missing station eligibility fields therefore preserve the
established universal-access reference.  When verified fields are supplied,
the filter is deterministic and applies before station choice.
"""
from __future__ import annotations

import math
import re
from functools import lru_cache


def _missing(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or not str(value).strip()


@lru_cache(maxsize=4096)
def _tokens_from_text(text: str) -> frozenset[str]:
    raw = re.split(r"[;,|]", text)
    out = set()
    aliases = {
        "ccscombo2": "ccs2",
        "ccs2": "ccs2",
        "dcfahrzeugkupplungtypcombo2ccs": "ccs2",
        "dcfahrzeugkupplungcombo2ccs": "ccs2",
        "combinedchargingsystem2": "ccs2",
        "iec62196type2": "type2",
        "typ2": "type2",
        "type2": "type2",
        "actyp2steckdose": "type2",
        "actyp2fahrzeugkupplung": "type2",
        "chademo": "chademo",
        "dcchademo": "chademo",
        "acschuko": "schuko",
    }
    for item in raw:
        token = re.sub(r"[^a-z0-9]+", "", item.strip().lower())
        if token:
            out.add(aliases.get(token, token))
    return frozenset(out)


def _tokens(value) -> frozenset[str]:
    if _missing(value):
        return frozenset()
    return _tokens_from_text(str(value))


def agent_access_signature(agent) -> tuple[frozenset[str], frozenset[str]]:
    """Immutable access fields that can affect public-point eligibility.

    SOC, location, queue state and charging need are deliberately absent: the
    connector and membership fields are fixed vehicle attributes.  Berlin can
    therefore reuse one station-eligibility result for every vehicle with the
    same verified access signature without changing a charging decision.
    """
    connectors = _tokens(getattr(agent, "connector_ac", None)) | _tokens(
        getattr(agent, "connector_dc", None)
    )
    memberships = _tokens(getattr(agent, "charging_memberships", None))
    return frozenset(connectors), frozenset(memberships)


def eligibility_reason_for_signature(
    signature: tuple[frozenset[str], frozenset[str]], station: dict
) -> str | None:
    """Eligibility test using an already-normalized vehicle access signature."""
    vehicle_connectors, memberships = signature
    station_connectors = _tokens(station.get("connector_types", station.get("connectors")))
    if station_connectors:
        if not vehicle_connectors or not station_connectors.intersection(vehicle_connectors):
            return "connector_incompatible"

    accepted = _tokens(station.get("accepted_memberships"))
    ad_hoc = station.get("ad_hoc_access")
    restricted = bool(accepted)
    if not _missing(ad_hoc):
        token = str(ad_hoc).strip().lower()
        if token in {"true", "1", "yes"}:
            restricted = False
        elif token in {"false", "0", "no"}:
            restricted = True
        else:
            raise ValueError(f"station ad_hoc_access is not boolean: {ad_hoc!r}")
    if restricted:
        if not accepted or not memberships.intersection(accepted):
            return "membership_required"
    return None


def eligibility_reason(agent, station: dict) -> str | None:
    """Return None when eligible, otherwise the exact data-backed reason."""
    return eligibility_reason_for_signature(agent_access_signature(agent), station)


def station_is_eligible(agent, station: dict) -> bool:
    return eligibility_reason(agent, station) is None
