from __future__ import annotations

def erlang_b(num_servers: int, offered_load_erlangs: float) -> float:
    if num_servers <= 0:
        raise ValueError("num_servers must be positive.")
    if offered_load_erlangs < 0.0:
        raise ValueError("offered_load_erlangs must be non-negative.")
    blocking = 1.0
    for server_idx in range(1, num_servers + 1):
        blocking = (offered_load_erlangs * blocking) / (server_idx + offered_load_erlangs * blocking)
    return float(blocking)

def erlang_c(num_servers: int, offered_load_erlangs: float) -> float:
    if num_servers <= 0:
        raise ValueError("num_servers must be positive.")
    if offered_load_erlangs < 0.0:
        raise ValueError("offered_load_erlangs must be non-negative.")
    if offered_load_erlangs >= num_servers:
        return 1.0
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
