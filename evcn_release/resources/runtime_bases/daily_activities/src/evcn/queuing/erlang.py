from __future__ import annotations

from evcn._pa_toggles import A4 as _PA_A4, A4_CAP as _PA_A4_CAP

# PA A4: memoise the deterministic Erlang formulae by their EXACT
# (num_servers, offered_load) arguments (never by a rounded load: that would change
# the value). Both functions are pure (no globals, no I/O), so a cache hit returns
# the bit identical float the unmemoised formula computes. The memos are cleared at
# every day boundary by master.py (clear_erlang_memos) and whenever a memo reaches
# PA_A4_CAP entries (at 35,000 agents the uncapped erlang_c memo reached 3.45 M
# entries in one day); clearing is exact because any re-seen key recomputes to the
# same float.
_ERLANG_B_MEMO: dict[tuple[int, float], float] = {}
_ERLANG_C_MEMO: dict[tuple[int, float], float] = {}
_FACTORIAL_MEMO: dict[int, int] = {}
_ERLANG_STATS = {"b_hits": 0, "b_miss": 0, "c_hits": 0, "c_miss": 0,
                 "b_hwm": 0, "c_hwm": 0, "clears": 0}


def erlang_memo_sizes() -> dict:
    """Current and high water mark memo sizes plus hit and miss counts (A4 telemetry)."""
    return {
        "b_size": len(_ERLANG_B_MEMO), "c_size": len(_ERLANG_C_MEMO),
        "b_hwm": _ERLANG_STATS["b_hwm"], "c_hwm": _ERLANG_STATS["c_hwm"],
        "b_hits": _ERLANG_STATS["b_hits"], "b_miss": _ERLANG_STATS["b_miss"],
        "c_hits": _ERLANG_STATS["c_hits"], "c_miss": _ERLANG_STATS["c_miss"],
        "clears": _ERLANG_STATS["clears"],
    }


def clear_erlang_memos() -> dict:
    """Drop both memos (called at the day boundary). Returns the pre clear sizes."""
    sizes = {"b_size": len(_ERLANG_B_MEMO), "c_size": len(_ERLANG_C_MEMO)}
    _ERLANG_B_MEMO.clear()
    _ERLANG_C_MEMO.clear()
    _ERLANG_STATS["clears"] += 1
    return sizes


def erlang_b(num_servers: int, offered_load_erlangs: float) -> float:
    if _PA_A4:
        _hit = _ERLANG_B_MEMO.get((num_servers, offered_load_erlangs))
        if _hit is not None:
            _ERLANG_STATS["b_hits"] += 1
            return _hit
    if num_servers <= 0:
        raise ValueError("num_servers must be positive.")
    if offered_load_erlangs < 0.0:
        raise ValueError("offered_load_erlangs must be non-negative.")
    blocking = 1.0
    for server_idx in range(1, num_servers + 1):
        blocking = (offered_load_erlangs * blocking) / (server_idx + offered_load_erlangs * blocking)
    result = float(blocking)
    if _PA_A4:
        if len(_ERLANG_B_MEMO) >= _PA_A4_CAP:
            _ERLANG_B_MEMO.clear()
            _ERLANG_STATS["clears"] += 1
        _ERLANG_B_MEMO[(num_servers, offered_load_erlangs)] = result
        _ERLANG_STATS["b_miss"] += 1
        if len(_ERLANG_B_MEMO) > _ERLANG_STATS["b_hwm"]:
            _ERLANG_STATS["b_hwm"] = len(_ERLANG_B_MEMO)
    return result


def erlang_c(num_servers: int, offered_load_erlangs: float) -> float:
    if _PA_A4:
        _hit = _ERLANG_C_MEMO.get((num_servers, offered_load_erlangs))
        if _hit is not None:
            _ERLANG_STATS["c_hits"] += 1
            return _hit
    if num_servers <= 0:
        raise ValueError("num_servers must be positive.")
    if offered_load_erlangs < 0.0:
        raise ValueError("offered_load_erlangs must be non-negative.")
    if offered_load_erlangs >= num_servers:
        if _PA_A4:
            if len(_ERLANG_C_MEMO) >= _PA_A4_CAP:
                _ERLANG_C_MEMO.clear()
                _ERLANG_STATS["clears"] += 1
            _ERLANG_C_MEMO[(num_servers, offered_load_erlangs)] = 1.0
            _ERLANG_STATS["c_miss"] += 1
            if len(_ERLANG_C_MEMO) > _ERLANG_STATS["c_hwm"]:
                _ERLANG_STATS["c_hwm"] = len(_ERLANG_C_MEMO)
        return 1.0
    inverse_blocking_denominator = 0.0
    if _PA_A4:
        # Incremental sum (dev42-P2). The original computed every term from
        # scratch: term = 1.0; term *= load/1; term *= load/2; ...; term *= load/k.
        # Carrying term_(k-1) forward and multiplying by load/k performs exactly the
        # same floating point multiplications in the same order, so every term is
        # bit identical, at O(c) instead of O(c^2) cost.
        term = 1.0
        for k in range(num_servers):
            if k:
                term *= offered_load_erlangs / k
            inverse_blocking_denominator += term
    else:
        for k in range(num_servers):
            term = 1.0
            for factor in range(1, k + 1):
                term *= offered_load_erlangs / factor
            inverse_blocking_denominator += term
    tail = (
        (offered_load_erlangs ** num_servers)
        / _factorial(num_servers)
        * (num_servers / (num_servers - offered_load_erlangs))
    )
    result = float(tail / (inverse_blocking_denominator + tail))
    if _PA_A4:
        if len(_ERLANG_C_MEMO) >= _PA_A4_CAP:
            _ERLANG_C_MEMO.clear()
            _ERLANG_STATS["clears"] += 1
        _ERLANG_C_MEMO[(num_servers, offered_load_erlangs)] = result
        _ERLANG_STATS["c_miss"] += 1
        if len(_ERLANG_C_MEMO) > _ERLANG_STATS["c_hwm"]:
            _ERLANG_STATS["c_hwm"] = len(_ERLANG_C_MEMO)
    return result


def _factorial(value: int) -> int:
    # PA A4: exact integer function memoised by its integer argument.
    if _PA_A4:
        cached = _FACTORIAL_MEMO.get(value)
        if cached is not None:
            return cached
    result = 1
    for factor in range(2, value + 1):
        result *= factor
    if _PA_A4:
        _FACTORIAL_MEMO[value] = result
    return result
