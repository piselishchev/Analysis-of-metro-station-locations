from dataclasses import dataclass
from itertools import combinations

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_matrix


@dataclass(frozen=True, slots=True)
class Selection:
    indices: tuple[int, ...]
    status: str
    maximum_found: int | None = None
    maximum_proven: bool = False


def select_sites(cover: csr_matrix, weights: np.ndarray, pairs: tuple[tuple[int, int], ...],
                 k: int, ranking: np.ndarray | None = None) -> Selection:
    count = cover.shape[0]
    neighbours = [set() for _ in range(count)]
    for i, j in pairs:
        neighbours[i].add(j)
        neighbours[j].add(i)

    def evaluate(selected):
        if not selected:
            return 0.0
        if ranking is not None:
            return float(ranking[list(selected)].sum())
        return float(weights[np.asarray(cover[list(selected)].sum(axis=0)).ravel() > 0].sum())

    if count <= 14:
        for size in range(min(count, k), -1, -1):
            allowed = (group for group in combinations(range(count), size)
                       if all(j not in neighbours[i] for i, j in combinations(group, 2)))
            best = max(allowed, key=evaluate, default=None)
            if best is not None:
                return Selection(best, "optimal" if size == k else "insufficient",
                                 None if size == k else size, size != k)

    selected = []
    excluded = set()
    remaining = weights.copy()
    for _ in range(k):
        scores = np.asarray(cover @ remaining) if ranking is None else ranking
        available = [i for i in range(count) if i not in excluded]
        if not available:
            break
        best = max(available, key=lambda i: (scores[i], -len(neighbours[i]), -i))
        selected.append(best)
        excluded.update(neighbours[best] | {best})
        remaining[cover[best].indices] = 0

    status = "heuristic"
    maximum = None
    proved = False
    if len(selected) < k:
        candidate, proved = maximize_count(count, pairs, k)
        if len(candidate) > len(selected):
            selected = candidate
        if len(selected) < k:
            status = "insufficient"
            maximum = len(selected)
        else:
            proved = False

    # A bounded deterministic sequence of best single replacements improves the
    # greedy selection without altering the number of sites or the constraints.
    for _ in range(2):
        tally = np.asarray(cover[selected].sum(axis=0)).ravel()
        blocked = np.zeros(count, dtype=int)
        for i in selected:
            blocked[list(neighbours[i])] += 1
        best_gain = 1e-9
        swap = None
        for position, old in enumerate(selected):
            local_blocked = blocked.copy()
            local_blocked[list(neighbours[old])] -= 1
            local_blocked[selected] += 1
            allowed = np.flatnonzero(local_blocked == 0)
            if not allowed.size:
                continue
            if ranking is None:
                absent = tally == 0
                disappearing = cover[old].indices[tally[cover[old].indices] == 1]
                absent[disappearing] = True
                gains = (cover @ (weights * absent)) - weights[disappearing].sum()
            else:
                gains = ranking - ranking[old]
            replacement = allowed[np.argmax(gains[allowed])]
            if gains[replacement] > best_gain:
                best_gain = gains[replacement]
                swap = (position, int(replacement))
        if swap is None:
            break
        selected[swap[0]] = swap[1]

    return Selection(tuple(selected), status, maximum, proved)


def maximize_count(count: int, pairs, k: int) -> tuple[list[int], bool]:
    i, j = np.array(pairs, dtype=int).reshape(-1, 2).T
    rows = np.repeat(np.arange(len(pairs)), 2)
    columns = np.column_stack((i, j)).ravel()
    pair_rows = csr_matrix((np.ones(len(rows)), (rows, columns)), shape=(len(pairs), count))
    constraints = [
        LinearConstraint(pair_rows, -np.inf, 1),
        LinearConstraint(np.ones((1, count)), 0, k),
    ]
    result = milp(-np.ones(count), integrality=np.ones(count), bounds=Bounds(0, 1),
                  constraints=constraints, options={"time_limit": 2.0})
    if result.x is None:
        return [], False
    selected = list(map(int, np.flatnonzero(result.x > 0.5)))
    chosen = set(selected)
    if len(selected) > k or any(i in chosen and j in chosen for i, j in pairs):
        return [], False
    return selected, result.status == 0
