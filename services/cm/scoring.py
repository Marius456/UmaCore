"""Exact feasibility checks, independent of Discord and storage."""

from itertools import permutations, product


class Invalid(ValueError):
    """A tournament rule violation safe to display to the caller."""


def require(condition, message):
    if not condition:
        raise Invalid(message)


def outcomes(n):
    counts = set()
    points = set()
    for races in product(permutations((3, 1, 0)), repeat=n):
        columns = list(zip(*races))
        points.add(tuple(map(sum, columns)))
        counts.add(tuple(tuple(c.count(p) for p in (3, 1, 0)) for c in columns))
    return points, counts


POSSIBLE = {n: outcomes(n) for n in (3, 5)}


def score(players, n, raw):
    """Use one-based group slots for finishes, never parse trainer names."""
    require(
        len(set(players)) == len(players) == 3
        or (n == 1 and len(set(players)) == len(players) == 2),
        "Invalid group.",
    )
    parts = raw.lower().replace(",", " ").replace("/", " ").split()
    require(parts, "Enter points, counts or race orders.")
    mode = parts.pop(0) if parts[0] in ("points", "counts", "races") else "points"
    require(
        all(p.isascii() and p.isdigit() and len(p) <= 3 for p in parts),
        "Use non-negative whole numbers.",
    )
    orders = []
    counts = None
    if mode == "races":
        require(
            len(parts) == n and all(sorted(p) == list("123"[: len(players)]) for p in parts),
            f"Enter {n} complete finishing orders using each group slot once.",
        )
        orders = [[players[int(i) - 1] for i in p] for p in parts]
        counts = [
            [sum(order[k] == user for order in orders) for k in range(len(players))]
            for user in players
        ]
        points = [3 * c[0] + c[1] if n != 1 else 0 for c in counts]
    else:
        require(n != 1, "Enter a tiebreak finish, e.g. races 21.")
        numbers = tuple(map(int, parts))
        if mode == "counts":
            counts = tuple(numbers[i : i + 3] for i in range(0, len(numbers), 3))
            require(counts in POSSIBLE[n][1], "Impossible placement counts.")
            points = [3 * c[0] + c[1] for c in counts]
        else:
            require(numbers in POSSIBLE[n][0], f"Impossible scores for {n} races ({4 * n} points).")
            points = numbers
    return dict(
        points=dict(zip(players, points)),
        orders=orders,
        counts=dict(zip(players, counts)) if counts else None,
    )


def ranked(values):
    """Descending competition ranks. Stable IDs only affect display order."""
    previous = None
    rank = 0
    for i, user in enumerate(sorted(sorted(values), key=values.get, reverse=True), 1):
        if values[user] != previous:
            rank = i
            previous = values[user]
        yield rank, user
