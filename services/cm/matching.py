"""Deterministic seeded and Swiss triple partitions."""

from functools import lru_cache
from itertools import combinations

from .scoring import require


def seed_order(players, history):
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
    return returning


def seeded(players, history):
    size = len(players) // 3
    require(size, "At least three unassigned trainers are required.")
    returning = seed_order(players, history)
    newcomers = sorted(set(players) - set(returning))
    # Reserve a representative partial group instead of always leaving the
    # last seeds or all newcomers together when the field is uneven.
    remaining = len(players) % 3
    reserved = round(remaining * len(returning) / len(players))
    ranked_count = len(returning)
    for i in range(reserved, 0, -1):
        index = (i * ranked_count) // (reserved + 1)
        returning.pop(index)
    order = returning + newcomers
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


def swiss(points, previous, duties=None, extra_scores=None, past=None):
    """The last group holds any repeat assignments, with scoring slots first."""
    require(len(points) >= 3, "At least three trainers are required.")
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

    def partition(roster):
        if len(users) <= 15:
            return solve(roster)[2]
        # Greedy score neighborhoods followed by bounded exact local repartitions.
        pool = sorted(roster, key=lambda u: (-points[u], u))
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
        return tuple(groups)

    mode = "exact" if len(users) <= 15 else "best effort"
    remainder = len(users) % 3
    if not remainder:
        return list(map(list, partition(users))), mode

    duties, extra_scores, past = duties or {}, extra_scores or {}, past or {}
    if mode == "exact":
        candidates = combinations(users, remainder)
    else:
        # Bound the number of full-size draws. Try different score neighborhoods.
        order = sorted(users, key=lambda u: (extra_scores.get(u, 0), points[u], u))
        candidates = [
            tuple(order[i : i + remainder])
            for i in sorted({0, len(users) // 3, len(users) // 2, len(users) - remainder})
        ]

    best = None
    for scoring in candidates:
        pool = tuple(u for u in users if u not in scoring)
        ordinary = partition(pool)
        location = {u: i for i, g in enumerate(ordinary) for u in g}
        base_r, base_d = map(sum, zip(*(weight(g) for g in ordinary)))
        eligible = pool
        if len(pool) > 48:
            eligible = sorted(
                pool,
                key=lambda u: (
                    weight(scoring + (u,))[0],
                    duties.get(u, 0),
                    weight(scoring + (u,))[1],
                    past.get(u, 0),
                    u,
                ),
            )[:48]
        for fillers in combinations(eligible, 3 - remainder):
            extra = scoring + fillers
            r, d = weight(extra)
            groups = ordinary
            x, y = base_r, base_d
            if len(fillers) == 2 and location[fillers[0]] == location[fillers[1]]:
                # The two fillers would meet twice this round. In exact mode
                # also solve the best partition keeping them apart.
                x += 1
                if mode == "exact" and len(pool) > 3:
                    a, b = fillers
                    for pair in combinations((u for u in pool if u not in fillers), 2):
                        g = tuple(sorted((a, *pair)))
                        gr, gd = weight(g)
                        if (gr, gd) > (x, y):
                            continue
                        rx, dy, rest = solve(tuple(u for u in pool if u not in g))
                        option = (gr + rx, gd + dy, tuple(sorted((g,) + rest)))
                        if option < (x, y, groups):
                            x, y, groups = option
            candidate = (
                x + r,
                sum(duties.get(u, 0) for u in fillers),
                y + d,
                sum(extra_scores.get(u, 0) for u in scoring),
                sum(past.get(u, 0) for u in fillers),
                groups,
                extra,
            )
            if best is None or candidate < best:
                best = candidate
    return list(map(list, (*best[-2], best[-1]))), mode


def seeded_fillers(players, history, waiting, eligible, previous, past):
    """Complete an already seeded field. Unknown strength contributes no seed bias."""
    count = 3 - len(waiting)
    require(
        len(eligible) >= count,
        "Too few eligible trainers for the remaining filler slots.",
    )
    order = seed_order(players, history)
    strength = {u: 2 * i + 1 - len(order) for i, u in enumerate(order)}

    def key(pair):
        group = [*waiting, *pair]
        ranks = [strength.get(u, 0) for u in group]
        return (
            sum(previous.get(tuple(sorted(p)), 0) for p in combinations(group, 2)),
            abs(
                sum(u not in strength for u in group) * len(players)
                - 3 * (len(players) - len(order))
            ),
            abs(sum(ranks)),
            -(max(ranks) - min(ranks)),
            sum(past.get(u, 0) for u in pair),
            pair,
        )

    pool = sorted(eligible)
    if count == 2 and len(pool) > 120:
        # Sample across seed bands, including the least-used historical fillers.
        ranked = sorted(pool, key=lambda u: (strength.get(u, 0), u))
        pool = sorted(
            set(ranked[:: len(pool) // 60] + sorted(pool, key=lambda u: (past.get(u, 0), u))[:60])
        )
    return list(min(combinations(pool, count), key=key))
