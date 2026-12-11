import numpy as np


def share(value: float, total: float) -> float | None:
    return value / total if total > 0 else None


def distance_summary(distance, weights):
    mask = np.isfinite(distance) & (weights > 0)
    if not mask.any():
        return {"mean_m": None, "median_m": None}
    values, mass = distance[mask], weights[mask]
    order = np.argsort(values, kind="stable")
    median_index = np.searchsorted(np.cumsum(mass[order]), mass.sum() / 2)
    return {"mean_m": float(np.average(values, weights=mass)), "median_m": float(values[order[median_index]])}


def evaluate_coverage(weights, distances_before, candidate_distances, radius_m, unmatched):
    distances_after = (np.minimum(distances_before, candidate_distances.min(axis=0))
                       if len(candidate_distances) else distances_before.copy())
    count = (candidate_distances <= radius_m).sum(axis=0)
    before = distances_before <= radius_m
    after = distances_after <= radius_m
    gains = ~before & after
    total = float(weights.sum())
    existing = float(weights[before].sum())
    additional = float(weights[gains].sum())
    remaining = float(weights[~after].sum())
    stats = {
        "city_demand_people": total,
        "covered_before_people": existing,
        "covered_after_people": float(weights[after].sum()),
        "additional_people": additional,
        "additional_city_share": share(additional, total),
        "additional_unserved_share": share(additional, total - existing),
        "uncovered_people": remaining,
        "uncovered_share": share(remaining, total),
        "unmatched_people": float(weights[unmatched].sum()),
        "unreachable_valid_people": float(weights[~np.isfinite(distances_after) & ~unmatched].sum()),
        "multiple_new_zones_people": float(weights[count > 1].sum()),
        "overlap_new_share": share(float(weights[count > 1].sum()), float(weights[count > 0].sum())),
        "distance_before": distance_summary(distances_before, weights),
        "distance_after": distance_summary(distances_after, weights),
    }
    return stats, before, gains
