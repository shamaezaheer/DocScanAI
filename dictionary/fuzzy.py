from Levenshtein import distance as levenshtein_distance, ratio as levenshtein_ratio


def is_fuzzy_match(a: str, b: str, max_distance: int = 2, min_ratio: float = 0.85) -> bool:
    """
    Returns True if strings a and b are close enough to be considered a match.

    Criteria (both must be satisfied):
    - Levenshtein distance <= max_distance
    - Levenshtein ratio >= min_ratio

    The dual criteria prevent short strings from matching via ratio alone
    and long strings from matching via distance alone.
    """
    if a == b:
        return True

    dist = levenshtein_distance(a, b)
    if dist > max_distance:
        return False

    ratio = levenshtein_ratio(a, b)
    return ratio >= min_ratio


def best_fuzzy_match(
    query: str,
    candidates: list[str],
    max_distance: int = 2,
    min_ratio: float = 0.85,
) -> str | None:
    """
    Find the best matching string from candidates for query.
    Returns the best match or None if no candidate meets the threshold.
    """
    best: str | None = None
    best_ratio = 0.0

    for candidate in candidates:
        if not is_fuzzy_match(query, candidate, max_distance, min_ratio):
            continue
        ratio = levenshtein_ratio(query, candidate)
        if ratio > best_ratio:
            best_ratio = ratio
            best = candidate

    return best
