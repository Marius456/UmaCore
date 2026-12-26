"""Deterministic seeded and Swiss triple partitions."""

from functools import lru_cache
from itertools import combinations

from .scoring import require


def seeded(players, history):
    size = len(players) // 3
    require(size, "At least three unassigned trainers are required.")
    returning = sorted(
        (u for u in players if u in history and not players[u]["seed"]),
        key=lambda u: (*history[u], u),
    )
    for u in sorted(
        (u for u in players if players[u]["seed"]),
        key=lambda u: (players[u]["seed"], u),
        reverse=True,
    ):
        returning.insert(players[u]["seed"] - 1, u)
    order = returning + sorted(set(players) - set(returning))
    groups = [[] for _ in range(size)]
    for i, user in enumerate(order[: 3 * size]):
        pot, slot = divmod(i, size)
        groups[slot if pot % 2 == 0 else size - 1 - slot].append(user)
    return groups


def cost(group, points, previous):
    pairs = list(combinations(sorted(group), 2))
    return (
        sum(previous.get(pair, 0) for pair in pairs),
        sum((points[a] - points[b]) ** 2 for a, b in pairs),
    )


def swiss(points, previous):
    require(points and len(points) % 3 == 0, "Resolve remaining trainers before drawing.")
    users = tuple(sorted(points))

    @lru_cache(maxsize=32000)
    def weight(g):
        return cost(g, points, previous)

    @lru_cache(maxsize=16000)
    def solve(pool):
        if not pool:
            return 0, 0, ()
        best = None
        for b, c in combinations(pool[1:], 2):
            group = (pool[0], b, c)
            r, d = weight(group)
            if best and (r, d) > best[:2]:
                continue
            x, y, rest = solve(tuple(u for u in pool if u not in group))
            candidate = r + x, d + y, (group,) + rest
            if best is None or candidate < best:
                best = candidate
        return best

    if len(users) <= 15:
        return list(map(list, solve(users)[2])), "exact"

    # Greedy score neighborhoods followed by bounded exact local repartitions.
    pool = sorted(users, key=lambda u: (-points[u], u))
    groups = []
    while pool:
        a = pool.pop(0)
        g = min(
            (tuple(sorted((a, b, c))) for b, c in combinations(pool[:24], 2)),
            key=lambda g: (weight(g), g),
        )
        groups.append(g)
        pool = [u for u in pool if u not in g]
    for width in (2, 3, 2):
        for i in range(len(groups)):
            for others in combinations(range(i + 1, min(i + 7, len(groups))), width - 1):
                indices = (i,) + others
                old = [groups[k] for k in indices]
                subset = tuple(sorted(u for g in old for u in g))
                r, d, new = solve(subset)
                if (r, d) < tuple(map(sum, zip(*(weight(g) for g in old)))):
                    for k, g in zip(indices, new):
                        groups[k] = g
    return list(map(list, groups)), "best effort"
