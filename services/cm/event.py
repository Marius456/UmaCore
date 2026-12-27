"""State transitions. Apply to a private snapshot inside the repository transaction."""

from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations
from time import time
from uuid import uuid4

from .matching import seeded, seeded_fillers, swiss
from .scoring import ranked, require, score

QUAL = ("Q1", "Q2", "Q3")
BASE_RULES = (
    "**Champions Meeting rules**\n"
    "• Three trainers per group. Bring three Umas each.\n"
    "• Qualification has three rounds, with three races per round. Points carry over.\n"
    "• Your best-finishing Uma determines your trainer placement in each race. "
    "First earns 3 points, second earns 1 and third earns 0.\n"
    "• The top three trainers advance to a five-race grand final. Everyone starts the final "
    "at zero. The highest final score wins.\n"
    "• Ties for a qualifying spot or the championship are settled by extra races "
    "without adding points.\n"
    "• Coordinate with your group and create rooms in game. Sharing room IDs is optional. "
    "One group member submits the results. Valid scores count immediately."
)
PREVIOUS_RULES = BASE_RULES + (
    "\n• Uneven field? You may race twice. Use the same three Umas in both groups. "
    "Only your scoring group counts, in either race order. Fillers race to win."
)
RULES = PREVIOUS_RULES + (
    "\n• For two-way ties, a third trainer fills the race. Only the contenders’ order counts."
    "\n• Automatic progression gives you five minutes to report mistakes before the next stage."
)
ADVANCE_DELAY = 300
END = ("Completed", "Cancelled")
ADMIN = {
    "add",
    "remove",
    "seed",
    "close",
    "start_q1",
    "draw",
    "swap",
    "publish",
    "approve",
    "reject",
    "correct",
    "cancel",
    "complete",
    "override",
    "undo_race",
    "reopen",
    "deadline",
    "refill",
    "pause",
    "resume",
    "schedule",
    "fill_tie",
}


@dataclass
class Event:
    guild: int
    channel: int
    name: str
    organizer: str
    deadline: int = field(default_factory=lambda: int(time()) + 86400)
    rules: str = RULES
    settings: str = ""  # Preserve older tournament snapshots.
    id: str = field(default_factory=lambda: str(uuid4()))
    rev: int = 0
    stage: str = "Registration"
    opened: bool = True
    players: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    draft: dict = field(default_factory=dict)
    history: dict = field(default_factory=dict)
    past_fillers: dict = field(default_factory=dict)
    tie: dict = field(default_factory=dict)
    decisions: dict = field(default_factory=dict)
    conflict: bool = False
    next_deadline: int = 0
    champion: str = ""
    paused: bool = False
    advance_at: int = 0
    created_at: int = 0
    completed_at: int = 0

    def __post_init__(self):
        # Refresh the built-in rules on active snapshots created before automatic scoring.
        if self.stage not in END and self.rules in (
            PREVIOUS_RULES,
            BASE_RULES,
            BASE_RULES.replace(
                "One group member submits the results. Valid scores count immediately.",
                "One group member submits the results for administrator approval.",
            ),
        ):
            self.rules = RULES
        if any(g.get("fillers") for g in self.valid("Q1").values()):
            self.opened = False

    @property
    def registration_locked(self):
        return not self.opened

    @property
    def active(self):
        return {u: p for u, p in self.players.items() if p["active"]}

    def valid(self, stage=None):
        return {
            k: g
            for k, g in self.groups.items()
            if not g.get("void") and (stage is None or g["stage"] == stage)
        }

    def waiting(self):
        assigned = {u for g in self.valid("Q1").values() for u in g["users"]}
        return {u: p for u, p in self.active.items() if u not in assigned}

    def publish_waiting(self):
        """Only draw unassigned trainers. Never advance beyond Q1 here."""
        require(self.stage in ("Registration", "Q1"), "Round 1 has ended.")
        deadline = self.next_deadline
        if len(self.waiting()) >= 3:
            if self.draft.get("stage") != "Q1":
                self.prepare()
            self.publish()
        else:
            self.stage = "Q1"

        if not self.opened and self.waiting() and len(self.active) >= 3:
            waiting = sorted(self.waiting())
            taken = {u for g in self.current().values() for u in g.get("fillers", [])}
            fillers = seeded_fillers(
                self.active,
                self.history,
                waiting,
                set(self.active) - set(waiting) - taken,
                self.opponents(),
                self.past_fillers,
            )
            self.next_deadline = deadline
            self.draft = dict(
                stage="Q1", groups=[waiting + fillers], mode="seeded", fillers=fillers
            )
            self.publish()

    def current(self):
        return self.valid(self.stage)

    def done(self):
        return bool(self.current()) and all(
            g["approved"] and not g["pending"] for g in self.current().values()
        )

    def ready(self):
        return (
            self.done()
            and not self.opened
            and not self.waiting()
            and not self.conflict
            and not any(g["pending"] for g in self.valid().values())
        )

    def next_action(self):
        """Return the only safe automatic transition, independent of the clock."""
        if self.conflict or self.opened or any(g["pending"] for g in self.valid().values()):
            return None
        if self.stage == "Awaiting tiebreaker":
            if len(self.tie["remaining"]) <= 3 and self.draft.get("stage", "").startswith("TB"):
                return "publish"
        elif self.stage in QUAL and self.ready() and self.draft and self.draft["stage"] != "Q1":
            return "publish"
        elif self.stage == "Final" and self.ready() and self.selected(True):
            return "complete"
        return None

    def sync_timer(self):
        if self.paused or not self.next_action():
            self.advance_at = 0
        elif not self.advance_at:
            self.advance_at = int(time()) + ADVANCE_DELAY

    def tiebreak_filler(self, contenders):
        if self.tie["origin"] == "Final":
            eligible = set(self.table(True)[1]) - set(contenders)
        else:
            eligible = set(self.active) - set(self.tie["tied"])
        require(eligible, "No eligible filler outside the tie. Choose a three-trainer heat.")
        duties = Counter(u for g in self.valid().values() for u in g.get("fillers", []))
        points = self.table()[1]
        previous = self.opponents()

        def priority(u):
            return (
                duties[u],
                abs(points[u] - points[contenders[0]]),
                sum(previous[tuple(sorted((u, v)))] for v in contenders),
                self.past_fillers.get(u, 0),
                u,
            )

        return min(eligible, key=priority)

    def opponents(self):
        return Counter(
            pair
            for g in self.valid().values()
            if g["stage"] in QUAL
            for pair in combinations(sorted(g["users"]), 2)
        )

    def table(self, final=False):
        rows = {} if final else {u: [None] * 3 for u in self.active}
        totals = {} if final else dict.fromkeys(rows, 0)
        for g in self.valid().values():
            s, result = g["stage"], g["approved"]
            if final and s == "Final":
                for u in g["users"]:
                    rows[u] = [None] * 5
                    totals[u] = 0
                    for index, order in enumerate(g.get("partial", [])):
                        points = (3, 1, 0)[order.index(u)]
                        rows[u][index] = points
                        totals[u] += points
                    if result:
                        totals[u] = result["points"][u]
                        if result["orders"]:
                            rows[u] = [(3, 1, 0)[order.index(u)] for order in result["orders"]]
            elif not final and s in QUAL and result:
                for u, n in result["points"].items():
                    if u in rows and u not in g.get("fillers", []):
                        rows[u][QUAL.index(s)] = n
                        totals[u] += n
        return rows, totals

    def guarantees(self):
        if self.opened or self.waiting():
            return {}
        rows, points = self.table()
        high = {u: points[u] + 9 * r.count(None) for u, r in rows.items()}
        labels = {}
        for u in rows:
            if sum(high[v] >= points[u] for v in rows if u != v) < 3:
                labels[u] = "Finalist"
            elif sum(points[v] > high[u] for v in rows if u != v) >= 3:
                labels[u] = "Out"
        if self.valid("Final") and not self.conflict:
            labels = {u: "Finalist" if u in self.table(True)[0] else "Out" for u in rows}
        return labels

    def cutoff(self, final):
        _, totals = self.table(final)
        seats = 1 if final else 3
        ordered = [u for _, u in ranked(totals)]
        limit = totals[ordered[seats - 1]]
        tied = [u for u in ordered if totals[u] == limit]
        locked = [u for u in ordered if totals[u] > limit]
        return locked, tied, seats - len(locked)

    def selected(self, final):
        locked, tied, seats = self.cutoff(final)
        if len(tied) == seats:
            return locked + tied
        decision = self.decisions.get("F" if final else "Q", {})
        if decision.get("tied") == tied and decision.get("seats") == seats:
            return locked + decision["winners"]
        return []

    def reconcile(self):
        """Detect cutoffs after approval. Draft generation runs separately."""
        if self.stage in END:
            return
        if self.stage == "Awaiting tiebreaker":
            # A correction before the next heat may remove or change the tie.
            origin = self.tie["origin"]
            _, tied, seats = self.cutoff(origin == "Final")
            if tied == self.tie["tied"] and seats == self.tie["seats"]:
                return
            self.stage, self.tie, self.draft = origin, {}, {}
        if self.valid("Final") and all(g["approved"] for g in self.valid("Q3").values()):
            self.conflict = set(self.selected(False)) != set(self.table(True)[0])
        if not self.ready():
            return
        if self.stage.startswith("TB"):
            g = next(iter(self.current().values()))
            order = [u for u in g["approved"]["orders"][0] if u not in g.get("fillers", [])]
            remaining = self.tie["remaining"]
            if len(remaining) > 3:
                remaining.remove(order[-1])
                if len(remaining) > self.tie["seats"]:
                    self.stage = "Awaiting tiebreaker"
                    return
                order = remaining
            self.decisions[self.tie["key"]] = dict(self.tie, winners=order[: self.tie["seats"]])
            self.stage = self.tie["origin"]
            self.tie = {}
        if self.stage in ("Q3", "Final"):
            final = self.stage == "Final"
            if not self.selected(final):
                _, tied, seats = self.cutoff(final)
                self.tie = dict(
                    key="F" if final else "Q",
                    tied=tied,
                    remaining=tied[:],
                    seats=seats,
                    origin=self.stage,
                )
                self.stage = "Awaiting tiebreaker"

    def prepare(self, heat=None):
        fillers = []
        require(not self.conflict, "Resolve changed finalists first.")
        if self.stage == "Awaiting tiebreaker":
            require(
                not any(g["pending"] for g in self.valid().values()), "Review corrections first."
            )
            pool = self.tie["remaining"]
            if len(pool) <= 3:
                heat = pool
            require(
                heat
                and len(heat) in (2, 3)
                and len(set(heat)) == len(heat)
                and set(heat) <= set(pool),
                "Choose two or three eligible heat members.",
            )
            stage = "TB" + str(1 + sum(g["stage"].startswith("TB") for g in self.groups.values()))
            if len(heat) == 2:
                fillers = [self.tiebreak_filler(heat)]
            groups, mode = [list(heat) + fillers], "tiebreaker"
        elif self.stage == "Registration" or (self.stage == "Q1" and self.waiting()):
            stage, groups, mode = "Q1", seeded(self.waiting(), self.history), "seeded"
        else:
            require(self.ready(), "Close registration, resolve leftovers and finish all groups.")
            if self.stage in ("Q1", "Q2"):
                stage = QUAL[QUAL.index(self.stage) + 1]
                duties, extra = Counter(), Counter()
                for g in self.valid().values():
                    if g.get("fillers"):
                        duties.update(g["fillers"])
                        extra.update(set(g["users"]) - set(g["fillers"]))
                groups, mode = swiss(
                    self.table()[1], self.opponents(), duties, extra, self.past_fillers
                )
                remainder = len(self.active) % 3
                if remainder:
                    fillers = groups[-1][remainder:]
            else:
                require(self.stage == "Q3" and self.selected(False), "No further draw required.")
                stage, groups, mode = "Final", [self.selected(False)], "finalists"
        self.draft = dict(stage=stage, groups=groups, mode=mode, fillers=fillers)

    def publish(self):
        require(self.draft and not self.conflict, "Generate a valid draft first.")
        stage, groups = self.draft["stage"], self.draft["groups"]
        fillers = self.draft.get("fillers", [])
        require(
            groups and all(len(set(g)) == len(g) for g in groups), "Duplicate trainer in group."
        )
        require(
            not fillers
            or (
                (stage in QUAL or (stage.startswith("TB") and len(fillers) == 1))
                and len(fillers) in (1, 2)
                and groups[-1][-len(fillers) :] == fillers
                and len(set(fillers)) == len(fillers)
            ),
            "Invalid filler slots.",
        )
        flat = [u for group in groups for u in group]
        if fillers:
            flat = flat[: -len(fillers)]
        require(
            len(set(flat)) == len(flat) and set(flat) <= set(self.active),
            "Duplicate or inactive trainer.",
        )
        require(all(len(group) == 3 for group in groups), "Groups must have three trainers.")
        if stage == "Q1":
            waiting = set(self.waiting())
            used = {u for g in self.valid("Q1").values() for u in g.get("fillers", [])}
            require(
                set(flat) <= waiting and len(waiting) - len(flat) < 3, "Roster changed. Regenerate."
            )
            if fillers:
                require(
                    not self.opened
                    and set(flat) == waiting
                    and set(fillers) <= set(self.active) - waiting - used,
                    "Invalid Round 1 fillers.",
                )
        elif stage in QUAL:
            require(
                self.ready() and set(flat) == set(self.active) and set(fillers) <= set(flat),
                "Incomplete draw.",
            )
        elif stage == "Final":
            require(self.ready() and set(flat) == set(self.selected(False)), "Cutoff changed.")
        else:
            require(
                self.stage == "Awaiting tiebreaker"
                and self.tie
                and len(groups) == 1
                and set(flat) <= set(self.tie["remaining"])
                and not self.conflict
                and not any(g["pending"] for g in self.valid().values()),
                "Tie changed.",
            )
            if len(self.tie["remaining"]) <= 3:
                require(set(flat) == set(self.tie["remaining"]), "All contenders must race.")
            if fillers:
                require(fillers == [self.tiebreak_filler(flat)], "Invalid tiebreaker filler.")
        self.stage = stage
        for index, users in enumerate(groups):
            key = str(len(self.groups) + 1)
            self.groups[key] = dict(
                stage=stage,
                number=len(self.current()) + 1,
                users=users,
                fillers=fillers if index == len(groups) - 1 else [],
                n=5 if stage == "Final" else 3 if stage in QUAL else 1,
                deadline=self.next_deadline,
                rooms=[],
                notified=False,
                approved=None,
                pending=None,
                feedback="",
            )
            if stage.startswith("TB"):
                self.groups[key]["contest"] = dict(self.tie, remaining=self.tie["remaining"][:])
        self.next_deadline = 0
        self.draft = {}
        self.advance_at = 0

    def apply(self, action, actor, admin=False, **data):
        require(self.stage not in END, "Tournament closed.")
        require(action not in ADMIN or admin, "Administrator permission required.")
        user = data.get("user", actor)
        value = data.get("value", "").strip()
        if (
            data.get("automatic")
            and action in ("publish", "complete")
            and self.draft.get("stage") != "Q1"
        ):
            require(
                not self.paused
                and self.advance_at
                and time() >= self.advance_at
                and self.next_action() == action,
                "Automatic progression is not due.",
            )
        if action in ("pause", "resume"):
            require(self.paused == (action == "resume"), "Progression status changed.")
            self.paused = action == "pause"
        elif action == "schedule":
            require(
                not self.paused and self.next_action() and not self.advance_at,
                "No countdown needed.",
            )
        elif action == "fill_tie":
            # Upgrade an unfinished two-person heat published by an older bot.
            require(self.stage.startswith("TB"), "No active tiebreaker.")
            g = next(iter(self.current().values()))
            require(
                len(g["users"]) == 2 and not g["approved"] and not g["pending"], "Heat changed."
            )
            filler = self.tiebreak_filler(g["users"])
            g.update(
                users=g["users"] + [filler],
                fillers=[filler],
                notified=False,
                contest=dict(self.tie, remaining=self.tie["remaining"][:]),
            )
        elif action in ("join", "add", "leave", "remove", "seed"):
            require(self.opened, "Registration is permanently locked.")
            require(admin or user == actor, "Only manage your own registration.")
            # A join can win the row lock just before the deadline worker. Draw
            # the original field first so late entrants cannot change its groups.
            if self.stage == "Registration" and self.opened and time() >= self.deadline:
                self.publish_waiting()
            require(self.stage in ("Registration", "Q1"), "Registration period ended.")
            self.draft = {}
            if action in ("join", "add"):
                require(user not in self.active, "Already registered.")
                name = data.get("name", "").strip()
                require(
                    0 < len(name) <= 60 and name.isprintable(),
                    "Enter your in-game name on one line (1–60 characters).",
                )
                self.players[user] = dict(
                    name=name, member=data.get("member"), active=True, seed=None
                )
                if self.stage == "Q1":
                    self.publish_waiting()
            else:
                require(user in self.waiting(), "Only unassigned trainers can leave or be seeded.")
                if action == "seed":
                    require(value.isdecimal() and len(value) <= 9, "Enter a seed or 0 to clear.")
                    self.players[user]["seed"] = int(value) or None
                else:
                    self.players[user]["active"] = False
        elif action == "start_q1":
            require(
                self.stage == "Registration" and (not self.opened or time() >= self.deadline),
                "Initial registration is still open or Round 1 already started.",
            )
            self.opened = self.opened or data.get("late_registration", False)
            self.publish_waiting()
        elif action == "close":
            require(self.stage in ("Registration", "Q1"), "Registration period ended.")
            require(
                len(self.active) >= 3, "At least three trainers are needed to close registration."
            )
            self.opened = False
            self.publish_waiting()
        elif action == "deadline":
            require(data["deadline"] > time(), "Use a future deadline.")
            self.next_deadline = data["deadline"]
        elif action == "draw":
            self.prepare(data.get("heat"))
        elif action == "swap":
            groups = self.draft.get("groups", [])
            a, b = data["pair"]
            require(a != b and all(any(u in g for g in groups) for u in (a, b)), "Invalid swap.")
            self.draft.update(
                groups=[[b if u == a else a if u == b else u for u in g] for g in groups],
                fillers=[
                    b if u == a else a if u == b else u for u in self.draft.get("fillers", [])
                ],
                mode="manual",
            )
        elif action == "publish":
            self.publish()
        elif action == "complete":
            require(
                self.stage == "Final" and self.ready() and self.selected(True), "Final incomplete."
            )
            self.champion = self.selected(True)[0]
            self.stage = "Completed"
            self.completed_at = int(time())
        elif action == "cancel":
            require(value, "Give a cancellation reason.")
            self.stage, self.opened, self.draft = "Cancelled", False, {}
        elif action == "reopen":
            require(value and self.conflict, "Provide a reason for resetting the affected final.")
            for g in self.valid().values():
                if g["stage"] not in QUAL:
                    g["void"] = True
            self.stage, self.conflict, self.decisions, self.tie = "Q3", False, {}, {}
        else:
            self.group_action(action, actor, admin, data, value)
        if action in ("submit", "approve", "reject", "override", "close", "reopen"):
            self.reconcile()
        self.sync_timer()

    def can_correct_heat(self, g):
        contest = g.get("contest")
        if not contest or g is not self.groups.get(str(len(self.groups))) or self.stage in END:
            return False
        if self.stage not in ("Awaiting tiebreaker", contest["origin"]):
            return False
        _, tied, seats = self.cutoff(contest["origin"] == "Final")
        return tied == contest["tied"] and seats == contest["seats"]

    def group_action(self, action, actor, admin, data, value):
        g = self.valid().get(data.get("group"))
        require(g and (admin or actor in g["users"]), "This is not your group.")
        if g["stage"] != self.stage:
            require(
                admin
                and action in ("correct", "approve", "reject")
                and g["approved"]
                and (
                    self.can_correct_heat(g)
                    or (g["stage"] in QUAL and not self.tie)
                    or (self.stage == "Awaiting tiebreaker" and g["stage"] == self.tie["origin"])
                ),
                "Group closed.",
            )
        require(not self.conflict, "Finalists changed. Review required.")
        if action == "refill":
            old, new = data["old"], data["user"]
            require(
                value and old in g.get("fillers", []) and not g["approved"] and not g["pending"],
                "Choose an unscored filler slot and provide a reason.",
            )
            assigned = {u for h in self.current().values() for u in h["users"]}
            if self.stage.startswith("TB") and self.tie["origin"] == "Q3":
                assigned = set(self.active) - set(self.tie["tied"])
            used = {u for h in self.current().values() for u in h.get("fillers", [])}
            require(
                new in assigned - used - set(g["users"]),
                "Choose another assigned trainer without a filler duty.",
            )
            g["users"][g["users"].index(old)] = new
            g["fillers"][g["fillers"].index(old)] = new
            g.update(rooms=[], notified=False, feedback="")
        elif action in ("rooms", "append", "notify"):
            require(not g["approved"], "Group finished.")
            if action == "notify":
                require(g["rooms"] and not g["notified"], "No new rooms to announce.")
                g["notified"] = True
            else:
                ids = value.replace(",", " ").split()
                rooms = (g["rooms"] if action == "append" else []) + ids
                require(
                    ids
                    and len(set(rooms)) == len(rooms) <= g["n"]
                    and rooms != g["rooms"]
                    and all(r.isascii() and r.isalnum() and len(r) <= 32 for r in rooms),
                    "Supply distinct room IDs within the race count.",
                )
                g.update(rooms=rooms, notified=False)
        elif action == "undo_race":
            require(value and g.get("partial"), "Provide a reason and select an unfinished final.")
            g["partial"].pop()
        elif action in ("submit", "correct", "override"):
            require(not g["pending"], "A submission is awaiting review.")
            require(bool(g["approved"]) == (action == "correct"), "Check current result status.")
            if action in ("correct", "override"):
                require(data.get("reason", "").strip(), "A reason is required.")
            if "race" in data:
                orders = g.get("partial", [])
                require(
                    action == "submit"
                    and g["stage"] == "Final"
                    and data["race"] == len(orders) + 1,
                    "Race changed. Reopen /cm submit for the next race.",
                )
                order = score(g["users"], 1, value)["orders"][0]
                orders = [*orders, order]
                if len(orders) < g["n"]:
                    g["partial"] = orders
                    return
                # Submit the complete set through the same validator and audit path as bulk orders.
                slots = {u: str(i) for i, u in enumerate(g["users"], 1)}
                value = "races " + " ".join("".join(slots[u] for u in row) for row in orders)
            else:
                require(
                    action == "override" or not g.get("partial"),
                    "Finish the remaining races with /cm submit.",
                )
            result = score(g["users"], g["n"], value)
            g.pop("partial", None)
            result.update(
                id=str(uuid4()),
                actor=actor,
                raw=value,
                reason=data.get("reason"),
            )
            g["pending"] = result
            g["feedback"] = ""
            if action == "correct":
                self.draft = {}
                return
            self.approve(g)
        elif action == "approve":
            self.approve(g)
        elif action == "reject":
            require(g["pending"] and value, "Give feedback for a pending result.")
            g.update(pending=None, feedback=value[:300])
        else:
            require(False, "Unknown operation.")

    def approve(self, g):
        require(g["pending"], "No pending result.")
        if g["approved"] and self.can_correct_heat(g):
            contest = g["contest"]
            self.tie = dict(contest, remaining=contest["remaining"][:])
            self.decisions.pop(self.tie["key"], None)
            self.stage = g["stage"]
        g.update(approved=g["pending"], pending=None)
        self.draft = {}
