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
    return "Awaiting approval" if g["pending"] else "Completed" if g["approved"] else "Racing"


def registration_notice(e):
    if not e.opened:
        return "Registration closed"
    if e.stage == "Registration":
        return f"Round 1 groups start automatically <t:{e.deadline}:F> (<t:{e.deadline}:R>)."
    waiting = len(e.waiting())
    return (
        "Late registration is open until an admin closes it. "
        f"{waiting} waiting · {3 - waiting % 3} more needed for the next group."
    )


def round_notice(e):
    """Return announcement text and the persistent controls for this batch."""
    tied = e.stage == "Awaiting tiebreaker"
    if not tied and not e.done():
        return None
    stage = e.tie["origin"] if tied else e.stage
    groups = e.valid(stage)
    completed = [g for g in groups.values() if g["approved"] and not g["pending"]]
    races = sum(g["n"] for g in groups.values())
    approved = sum(g["n"] for g in completed)
    pending = any(g["pending"] for g in e.valid().values())
    complete = e.ready() and not tied
    message = "all assigned groups have finished."
    if complete:
        message = "all results are in."
    elif pending:
        message = "a correction needs your review."
    lines = [
        f"🏁 **{clean(e.name)} — {label(stage)}{' Complete' if complete else ''}**",
        f"<@{e.organizer}>, {message}",
        "",
        f"✅ Completed groups · **{len(completed)}/{len(groups)}**",
        f"✅ Completed races · **{approved}/{races}**",
    ]
    controls = "manage_round"
    if e.conflict:
        lines.append("⚠️ Qualification changed. Review the finalists before continuing.")
    elif pending:
        lines.append("Review the pending corrections in **Groups & results**.")
    elif tied:
        seats = e.tie["seats"]
        lines.append(
            f"⚖️ {len(e.tie['remaining'])} trainers are tied for {seats} {'place' if seats == 1 else 'places'}."
        )
        lines.append(
            "Review the tiebreaker draw." if e.draft else "Choose the next tiebreaker heat."
        )
    elif e.opened or e.waiting():
        waiting = len(e.waiting())
        lines.extend(
            [
                f"⏳ Unassigned trainers · **{waiting}**",
                "🟢 Registration open" if e.opened else "🔒 Registration closed",
                "",
            ]
        )
        if waiting and e.opened:
            need = 3 - waiting
            lines.append(
                f"Waiting for {need} more trainer{'s' if need != 1 else ''} to form another group."
            )
            lines.append("Close registration to assign fillers automatically.")
        elif waiting:
            lines.append(
                "Waiting for the remaining Round 1 assignments."
            )
        else:
            lines.append("Close registration under **Participants** when you're ready for Round 2.")
    elif e.draft:
        target = e.draft["stage"]
        next_round = f"Round {target[1:]}" if target in QUAL else label(target)
        lines.extend(
            [f"✅ {next_round} matchmaking prepared", "", "Review and publish the next round."]
        )
        controls = "review_round"
    elif e.stage == "Final":
        lines.append("Confirm the champion and complete the tournament.")
    else:
        lines.append("Prepare the next draw from the dashboard.")
    return "\n".join(lines), controls


def progress(e):
    groups = e.current()
    counts = Counter(map(status, groups.values()))
    races = sum(g["n"] for g in e.valid().values() if g["approved"] and g["n"] > 1)
    q1 = len(e.valid("Q1")) + (len(e.waiting()) + 2) // 3
    expected = 3 * q1 + 6 * ((len(e.active) + 2) // 3) + 5
    lines = [
        f"**{clean(e.name)} • {label(e.stage)}** · {len(e.active)} trainers",
        f"Completed races {races}/{expected} excluding tiebreakers · "
        f"Groups {counts['Completed']}/{len(groups)} · Review {counts['Awaiting approval']} · "
        f"Racing {counts['Racing']}",
    ]
    if e.opened:
        lines.append(registration_notice(e))
    elif e.waiting():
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
    title = "Late registration" if e.stage == "Q1" and e.opened else "Registration"
    lines = [
        f"**{clean(e.name)} • {title} {'open' if e.opened else 'closed'}**",
        *([registration_notice(e)] if e.opened else []),
        e.rules,
        *([e.settings] if e.settings else []),
        f"**Registered · {len(e.active)}**",
    ]
    if e.registration_locked:
        lines.insert(1, "🔒 Registration permanently locked.")
    assignments = {}
    for g in e.valid("Q1").values():
        for u in g["users"]:
            role = " (filler)" if u in g.get("fillers", []) else ""
            assignments.setdefault(u, []).append(f"Round 1 Group {g['number']}{role}")
    lines.extend(
        f"{i}. {clean(p['name'])} <@{u}>"
        + (" · " + " · ".join(assignments[u]) if u in assignments else " · unassigned")
        for i, (u, p) in enumerate(e.active.items(), 1)
    )
    return lines


def result_lines(e, g, result):
    """Rank by points without losing the trainer identity attached to each score."""
    names = {u: clean(e.players[u]["name"]) for u in g["users"]}
    duplicates = Counter(name.casefold() for name in names.values())
    for u, name in names.items():
        names[u] = discord.utils.escape_markdown(name)
        if duplicates[name.casefold()] > 1:
            names[u] += f" <@{u}>"
    if g["n"] == 1:
        return [f"**#{rank}** · {names[u]}" for rank, u in enumerate(result["orders"][0], 1)]

    lines = []
    for rank, u in ranked(result["points"]):
        points = result["points"][u]
        unit = "point" if points == 1 else "points"
        line = f"**#{rank}** · {names[u]} — **{points} {unit}**"
        if result["orders"]:
            finishes = [("1st", "2nd", "3rd")[order.index(u)] for order in result["orders"]]
            line += " · " + " / ".join(finishes)
        elif result["counts"]:
            wins, seconds, thirds = result["counts"][u]
            line += f" · 1st × {wins}, 2nd × {seconds}, 3rd × {thirds}"
        if u in g.get("fillers", []):
            line += " · 🔄 Filler"
        lines.append(line)
    return lines


def trainer_mention(g, u):
    return f"<@{u}>" + (" 🔄 Filler" if u in g.get("fillers", []) else "")


def coordination(e, k, *, review=False):
    g = e.groups[k]
    lines = [f"**{clean(e.name)} • {label(g['stage'])} • Group {g['number']}**"]
    races = "1 race" if g["n"] == 1 else f"{g['n']} races"
    slots = " · ".join(f"{i}. {trainer_mention(g, u)}" for i, u in enumerate(g["users"], 1))
    if g["approved"]:
        lines.append(f"✅ **Group results** · {races}")
        lines.extend(result_lines(e, g, g["approved"]))
    elif not g["pending"]:
        lines.extend([slots, f"{races} • Racing"])
        if e.settings:
            lines.append(e.settings)
        if g["deadline"]:
            lines.append(f"Deadline <t:{g['deadline']}:F>")
        if not g["rooms"]:
            lines.append("Decide who creates the rooms in game. Sharing IDs here is optional.")
        lines.extend(f"Room {i} · `{room}`" for i, room in enumerate(g["rooms"], 1))
    if g["pending"]:
        if not g["approved"] and not review:
            lines.append(slots)
        heading = "Correction awaiting approval" if g["approved"] else "Awaiting approval"
        lines.append(f"**{heading}** · {races}")
        if review:
            lines.extend(result_lines(e, g, g["pending"]))
    if review and (g["approved"] or g["pending"]):
        lines.append("Submission slots · " + slots)
    if g.get("fillers"):
        lines.append(
            "🔄 Filler scores do not count toward qualification. Use the same team in both groups."
        )
    if g["feedback"]:
        lines.append("Rejected · " + g["feedback"])
    return "\n".join(lines)


def draft_lines(e):
    if not e.draft:
        return ["No draft yet."]
    groups = e.draft["groups"]
    points = e.table()[1]
    prior = e.opponents()
    mode = e.draft["mode"]
    repeats, diff = map(sum, zip(*(cost(g, points, prior) for g in groups)))
    fillers = e.draft.get("fillers", [])
    if len(fillers) == 2 and any(set(fillers) <= set(g) for g in groups[:-1]):
        repeats += 1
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
            if i == len(groups) and u in fillers:
                info += " · 🔄 Filler"
            trainers.append(f"{clean(e.players[u]['name'])} ({info})")
        lines.append(f"{i}. " + " · ".join(trainers))
        for a, b in combinations(sorted(group), 2):
            if prior[a, b]:
                lines.append(f"↻ <@{a}> and <@{b}> met {prior[a, b]} time(s)")
    return lines
