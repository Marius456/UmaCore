from collections import Counter

from .scoring import ranked


def places(event):
    _, q = event.table()
    _, f = event.table(True)
    order = {u: (2, int(u == event.champion), f[u]) if u in f else (1, 0, q[u]) for u in q}
    return {u: rank for rank, u in ranked(order)}


def statistics(events):
    stats = {}
    for e in events:
        if e.stage != "Completed":
            continue
        placement = places(e)
        final = e.table(True)[1]
        for u, points in e.table()[1].items():
            s = stats.setdefault(
                u,
                dict(
                    name=e.players[u]["name"],
                    events=0,
                    titles=0,
                    podiums=0,
                    finals=0,
                    qualification=0,
                    wins=0,
                    known=0,
                    fillers=0,
                    best=placement[u],
                    opponents=Counter(),
                ),
            )
            s["events"] += 1
            s["titles"] += int(u == e.champion)
            s["podiums"] += int(u in final and placement[u] <= 3)
            s["finals"] += int(u in final)
            s["qualification"] += points
            s["best"] = min(s["best"], placement[u])
        for g in e.valid().values():
            for u in g["users"]:
                s = stats[u]
                s["opponents"].update(v for v in g["users"] if v != u)
                if u in g.get("fillers", []):
                    s["fillers"] += 1
                    continue
                counts = g["approved"]["counts"]
                if counts and g["n"] != 1:
                    s["wins"] += counts[u][0]
                    s["known"] += g["n"]
    return stats
