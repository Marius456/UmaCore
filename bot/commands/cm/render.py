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


def countdown(e):
    if e.paused:
        return "⏸ Automatic progression paused. An administrator can resume from /cm manage."
    if e.advance_at:
        target = label(e.draft["stage"]) if e.draft else "Tournament completion"
        return f"⏱ {target} <t:{e.advance_at}:R> · <t:{e.advance_at}:T>"
    return "Automatic progression enabled."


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
    lines = [
        f"🏁 **{clean(e.name)} — {label(stage)}{' Complete' if complete else ''}**",
        "",
        f"✅ Completed groups · **{len(completed)}/{len(groups)}**",
        f"✅ Completed races · **{approved}/{races}**",
    ]
    controls = "manage_round"
    if e.conflict:
        lines.append("⚠️ Qualification changed. Review the finalists before continuing.")
    elif pending:
        lines.append("Review the pending corrections in **Groups & results**.")
    elif e.next_action():
        if tied:
            lines.append(f"⚖️ {len(e.tie['remaining'])} contenders for {e.tie['seats']} place(s).")
        elif e.draft:
            lines.append(f"✅ {label(e.draft['stage'])} matchmaking prepared")
        else:
            lines.append(f"Provisional champion · <@{e.selected(True)[0]}>")
        lines.append(countdown(e))
        controls = "paused_round" if e.paused else ("auto_round" if e.draft else "complete_round")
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
            lines.append("Waiting for the remaining Round 1 assignments.")
        else:
            lines.append("Close registration under **Participants** when you're ready for Round 2.")
    elif e.stage == "Final":
        lines.append("Checking final results.")
    else:
        lines.append("Preparing the next draw.")
    return "\n".join(lines), controls


def progress(e):
    groups = e.current()
    counts = Counter(map(status, groups.values()))
    races = sum(
        g["n"] if g["approved"] else len(g.get("partial", []))
        for g in e.valid().values()
        if g["n"] > 1
    )
    q1 = len(e.valid("Q1")) + (len(e.waiting()) + 2) // 3
    expected = 3 * q1 + 6 * ((len(e.active) + 2) // 3) + 5
    lines = [
        f"**{clean(e.name)} • {label(e.stage)}** · {len(e.active)} trainers",
        f"Completed races {races}/{expected} excluding tiebreakers · "
        f"Groups {counts['Completed']}/{len(groups)} · Review {counts['Awaiting approval']} · "
        f"Racing {counts['Racing']}",
    ]
    if e.stage not in ("Completed", "Cancelled"):
        lines.append(countdown(e))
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


def board(e, *, summary=False, section=None):
    lines = progress(e)
    if summary and e.champion:
        races = sum(g["n"] for g in e.valid().values())
        lines = [
            f"🏆 **{clean(e.name)} — Tournament Complete**",
            f"Champion · <@{e.champion}>",
            f"{len(e.active)} trainers · {races} races including tiebreakers",
        ]
        if e.created_at and e.completed_at:
            minutes = max(0, (e.completed_at - e.created_at) // 60)
            lines.append(f"Duration · {minutes // 60}h {minutes % 60}m")
    tags = e.guarantees()
    for final in (False, True):
        if (summary and not final) or (section is not None and final != (section == "final")):
            continue
        rows, totals = e.table(final)
        if not rows:
            continue
        header = "Grand Final • R1 R2 R3 R4 R5" if final else "Qualification • R1 R2 R3"
        totals_only = final and any(
            g["approved"] and not g["approved"]["orders"] for g in e.valid("Final").values()
        )
        lines.append("**Grand Final • Totals only**" if totals_only else f"**{header} • Total**")
        scores = totals
        if final and e.champion:
            scores = {u: (int(u == e.champion), p) for u, p in totals.items()}
        for rank, u in ranked(scores):
            values = " ".join("–" if p is None else str(p) for p in rows[u])
            if totals_only:
                values = ""
            suffix = tags.get(u, "") if not final else ("🏆" if u == e.champion else "")
            lines.append(
                f"`{rank:>3}. {clean(e.players[u]['name'])[:22]:22} {values} | {totals[u]:>2}` {suffix}"
            )
    for k, g in e.current().items():
        prefix = "Tiebreaker • " if g["stage"].startswith("TB") else ""
        lines.append(f"{prefix}Group {g['number']} (#{k}) · {status(g)}")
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
        order = result["orders"][0]
        contenders = [u for u in order if u not in g.get("fillers", [])]
        lines = [
            f"**#{rank}** · {names[u]}" + (" · 🔄 Filler" if u not in contenders else "")
            for rank, u in enumerate(order, 1)
        ]
        contest = g.get("contest", {})
        if len(contest.get("remaining", [])) > 3:
            lines.append(f"Eliminated · {names[contenders[-1]]}")
        else:
            lines.append(
                "Advancing · " + ", ".join(names[u] for u in contenders[: contest.get("seats", 1)])
            )
        return lines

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
        if g.get("partial"):
            lines.append(f"**{len(g['partial'])}/5 races saved** · First → second → third")
            for number, order in enumerate(g["partial"], 1):
                lines.append(f"R{number} · " + " → ".join(trainer_mention(g, u) for u in order))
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
    if g["n"] == 1:
        contest = g.get("contest", {})
        if not g["approved"]:
            if len(contest.get("remaining", [])) > 3:
                lines.append("Last contender is eliminated.")
            elif contest.get("origin") == "Final":
                lines.append("The first contender wins the championship.")
            else:
                lines.append(f"Final places available · {contest.get('seats', 1)}")
        if g.get("fillers"):
            lines.append(
                "🔄 Include all three finishes. Only the contenders’ order decides the tie."
            )
    elif g.get("fillers"):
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
