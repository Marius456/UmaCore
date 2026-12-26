from collections import Counter
from itertools import combinations

import discord

from services.cm.event import QUAL
from services.cm.matching import cost
from services.cm.scoring import ranked

LABELS = {**{s: f"Qualification Round {s[1]}" for s in QUAL}, "Final": "Grand Final"}


def clean(name):
    return discord.utils.escape_mentions(name.replace("\n", " ").replace("`", "'"))


def label(s):
    return "Tiebreaker " + s[2:] if s.startswith("TB") else LABELS.get(s, s)


def pages(lines, limit=1850):
    page = ""
    for line in lines:
        if len(page) + len(line) + 1 > limit and page:
            yield page
            page = ""
        page += line + "\n"
    yield page or "No entries yet."


def status(g):
    return "Awaiting approval" if g["pending"] else "Approved" if g["approved"] else "Racing"


def progress(e):
    groups = e.current()
    counts = Counter(map(status, groups.values()))
    races = sum(g["n"] for g in e.valid().values() if g["approved"] and g["n"] > 1)
    expected = 9 * len(e.active) // 3 + 5
    lines = [
        f"**{clean(e.name)} • {label(e.stage)}** · {len(e.active)} trainers",
        f"Approved races {races}/{expected} excluding tiebreakers · "
        f"Groups {counts['Approved']}/{len(groups)} · Review {counts['Awaiting approval']} · "
        f"Racing {counts['Racing']}",
    ]
    if e.opened:
        lines.append(f"Registration open until <t:{e.deadline}:F>")
    if e.waiting():
        lines.append(f"{len(e.waiting())} unassigned")
    if e.conflict:
        lines.append("⚠ Finalists changed. An administrator must review the final.")
    if e.tie:
        lines.append(f"Tied for {e.tie['seats']} place(s). Coordinate a tiebreaker.")
    if e.champion:
        lines.append(f"🏆 Champion <@{e.champion}>")
    return lines


def board(e, *, summary=False):
    lines = progress(e)
    tags = e.guarantees()
    for final in (False, True):
        if summary and not final:
            continue
        rows, totals = e.table(final)
        if not rows:
            continue
        header = "Grand Final • R1 R2 R3 R4 R5" if final else "Qualification • R1 R2 R3"
        lines.append(f"**{header} • Total**")
        scores = totals
        if final and e.champion:
            scores = {u: (int(u == e.champion), p) for u, p in totals.items()}
        for rank, u in ranked(scores):
            values = " ".join("–" if p is None else str(p) for p in rows[u])
            suffix = tags.get(u, "") if not final else ("🏆" if u == e.champion else "")
            lines.append(
                f"`{rank:>3}. {clean(e.players[u]['name'])[:22]:22} {values} | {totals[u]:>2}` {suffix}"
            )
    lines.extend(f"Group {g['number']} (#{k}) · {status(g)}" for k, g in e.current().items())
    return lines


def registration(e):
    lines = [
        f"**{clean(e.name)} • Registration {'open' if e.opened else 'closed'}**",
        f"<t:{e.deadline}:F> (<t:{e.deadline}:R>)",
        e.rules,
        *([e.settings] if e.settings else []),
        f"**Registered · {len(e.active)}**",
    ]
    waiting = e.waiting()
    lines.extend(
        f"{i}. {clean(p['name'])} <@{u}>" + (" · unassigned" if u in waiting else "")
        for i, (u, p) in enumerate(e.active.items(), 1)
    )
    return lines


def coordination(e, k):
    g = e.groups[k]
    lines = [
        f"**{clean(e.name)} • {label(g['stage'])} • Group {g['number']} (#{k})**",
        " · ".join(f"{i}. <@{u}>" for i, u in enumerate(g["users"], 1)),
        f"{g['n']} race(s) • {status(g)}",
        *([e.settings] if e.settings else []),
        "Decide who creates the rooms in game. Sharing IDs here is optional.",
    ]
    if g["deadline"]:
        lines.append(f"Deadline <t:{g['deadline']}:F>")
    lines.extend(f"Room {i} · `{room}`" for i, room in enumerate(g["rooms"], 1))
    if g["feedback"]:
        lines.append("Rejected · " + g["feedback"])
    if g["approved"]:
        lines.append("Approved · " + g["approved"]["raw"])
    return "\n".join(lines)


def draft_lines(e):
    if not e.draft:
        return ["No draft yet."]
    groups = e.draft["groups"]
    points = e.table()[1]
    prior = e.opponents()
    mode = e.draft["mode"]
    repeats, diff = map(sum, zip(*(cost(g, points, prior) for g in groups)))
    warning = " (unavoidable)" if repeats and mode == "exact" else ""
    lines = [
        f"**Draft • {label(e.draft['stage'])} • {mode}**",
        f"Repeat encounters {repeats}{warning} · Squared differences {diff}",
    ]
    for i, group in enumerate(groups, 1):
        trainers = []
        for u in group:
            seed = e.players[u]["seed"]
            info = f"{points[u]}pt"
            if e.draft["stage"] == "Q1":
                info = (
                    f"seed {seed}"
                    if seed
                    else (f"previous #{e.history[u][0]}" if u in e.history else "unranked")
                )
            trainers.append(f"{clean(e.players[u]['name'])} ({info})")
        lines.append(f"{i}. " + " · ".join(trainers))
        for a, b in combinations(sorted(group), 2):
            if prior[a, b]:
                lines.append(f"↻ <@{a}> and <@{b}> met {prior[a, b]} time(s)")
    return lines
