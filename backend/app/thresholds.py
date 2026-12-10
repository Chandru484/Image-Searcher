"""Authoritative search thresholds and timeouts.

All relevance filtering (ranking, fallback counting, cache storage and cache
retrieval) must use the values in this module. Do not define local copies.
"""

import os


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# Single relevance contract. A score equal to the threshold is accepted.
MIN_RELEVANCE_THRESHOLD = _env_float("MIN_RELEVANCE_THRESHOLD", 0.70)

# Overall search budget. The manager stops starting new fallback phases when
# this budget is nearly used, so partial results are returned instead of losing
# all results to an outer timeout.
SEARCH_TIMEOUT_SECONDS = _env_float("SEARCH_TIMEOUT_SECONDS", 35.0)

# Extra time the outer guard waits for the manager to finish cleanly.
SEARCH_TIMEOUT_GRACE_SECONDS = 2.0


def is_relevant_score(score: float) -> bool:
    """Return True when a relevance score meets the single threshold."""
    try:
        return float(score) >= MIN_RELEVANCE_THRESHOLD
    except (TypeError, ValueError):
        return False
