from __future__ import annotations

from functools import lru_cache

def erlang_b(num_servers: int, offered_load_erlangs: float) -> float:
    if num_servers <= 0:
        raise ValueError("num_servers must be positive.")
    if offered_load_erlangs < 0.0:
        raise ValueError("offered_load_erlangs must be non-negative.")
    blocking = 1.0
    for server_idx in range(1, num_servers + 1):
        blocking = (offered_load_erlangs * blocking) / (server_idx + offered_load_erlangs * blocking)
    return float(blocking)

@lru_cache(maxsize=8192, typed=True)
def erlang_c(num_servers: int, offered_load_erlangs: float) -> float:
    """Return the waiting probability, reusing only exactly identical inputs.

    Live queue rates can be queried repeatedly between events. The bounded
    cache preserves the calculation below without rounding or grouping rates.
    """
    if num_servers <= 0:
        raise ValueError("num_servers must be positive.")
    if offered_load_erlangs < 0.0:
        raise ValueError("offered_load_erlangs must be non-negative.")
    if offered_load_erlangs >= num_servers:
        return 1.0
    # Equivalent stable recurrence for large aggregated station groups.
    # Preserve the established small-station arithmetic for regression parity.
    import math
    if num_servers > 170 or (offered_load_erlangs > 0 and num_servers * math.log(offered_load_erlangs) > 700):
        blocking = erlang_b(num_servers, offered_load_erlangs)
        rho = offered_load_erlangs / num_servers
        return float(blocking / (1.0 - rho + rho * blocking))
    inverse_blocking_denominator = 0.0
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
    return float(tail / (inverse_blocking_denominator + tail))

def _factorial(value: int) -> int:
    result = 1
    for factor in range(2, value + 1):
        result *= factor
    return result
