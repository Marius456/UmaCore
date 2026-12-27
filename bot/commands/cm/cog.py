import asyncio
import logging
from datetime import datetime
from functools import partial
from uuid import UUID

import discord
from discord import app_commands
from discord.ext import commands, tasks

from models import UserLink, Member, Club
from models.cm import Store
from services.cm.event import Event, END, RULES
from services.cm.scoring import Invalid, require, ranked
from services.cm.history import statistics
from .delivery import Delivery
from .render import (
    board,
    clean,
    coordination,
    draft_lines,
    progress,
    registration,
    round_notice,
    status,
)
from .views import Form, Panel, ScoreForm, send, show, race_picker

log = logging.getLogger(__name__)
MODAL_LOOKUP_SECONDS = 1.8


def administrator(i):
    return bool(i.guild_id and i.permissions.administrator)


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(dt.tzinfo, "Include a time zone, e.g. 2027-01-21T19:00Z.")
        return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        raise Invalid("Enter an ISO date and time with zone, e.g. 2027-01-21T19:00Z.")


async def trainer(member, guild):
    require(
        isinstance(member, discord.Member) and member.guild.id == guild and not member.bot,
        "Select a non-bot server member.",
    )
    link = await UserLink.get_by_discord_id(member.id)
    if link:
        m = await Member.get_by_id(link.member_id)
        if m:
            club = await Club.get_by_id(m.club_id)
            if club and club.belongs_to_guild(guild):
                return dict(name=m.trainer_name, member=str(m.member_id))
    return None


PUBLIC = {
    "registration": [
        ("Register", "join"),
        ("Withdraw", "leave"),
        ("My Status", "status"),
        ("View Rules", "rules"),
    ],
    "locked_registration": [("My Status", "status"), ("View Rules", "rules")],
    "board": [("My Group", "group"), ("Standings", "standings"), ("Manage", "manage")],
    "manage_round": [("Manage Tournament", "manage")],
    "auto_round": [
        ("View Standings", "standings"),
        ("Pause Progression", "pause"),
        ("Start Now", "start"),
    ],
    "paused_round": [
        ("View Standings", "standings"),
        ("Manage Tournament", "manage"),
        ("Resume Progression", "resume"),
    ],
    "summary": [
        ("Final Standings", "final"),
        ("Qualification Standings", "qualification"),
        ("All-Time Leaderboard", "leaderboard"),
    ],
    "complete_round": [
        ("View Standings", "standings"),
        ("Pause Progression", "pause"),
        ("Complete Now", "start"),
    ],
    "group": [
        ("Add Room IDs", "append"),
        ("Update Room IDs", "rooms"),
        ("Notify Opponents", "notify"),
        ("Submit Results", "submit"),
        ("View Group", "group"),
    ],
}


class ChampionsMeeting(commands.Cog):
    cm = app_commands.Group(name="cm", description="Champions Meeting tournaments", guild_only=True)

    def __init__(self, bot):
        self.bot = bot
        self.store = Store()
        self.delivery = Delivery(self)
        self.views = []

    async def cog_load(self):
        for kind in PUBLIC:
            v = self.public(kind)
            self.views.append(v)
            self.bot.add_view(v)

    def cog_unload(self):
        self.worker.cancel()
        for v in self.views:
            v.stop()

    @commands.Cog.listener()
    async def on_ready(self):
        self.delivery.check = True
        if not self.worker.is_running():
            self.worker.start()

    @tasks.loop(seconds=5)
    async def worker(self):
        try:
            await self.delivery.tick()
        except Exception:
            log.exception("CM background work failed")

    def public(self, kind):
        v = Panel(True)
        for title, op in PUBLIC[kind]:
            v.button(title, partial(self.open, op=op, source=kind), key=f"cm:{kind}:{op}")
        return v

    async def mutate(self, i, e, action, **kw):
        if not i.response.is_done():
            await i.response.defer(ephemeral=True, thinking=True)
        try:
            require(i.guild_id == e.guild and not i.user.bot, "Invalid server or member.")
            if action == "add":
                member = kw.pop("target")
                profile = await trainer(member, e.guild)
                require(
                    profile,
                    "No linked trainer in this server. Ask this player to use /cm join and enter their in-game name.",
                )
                kw.update(profile, user=str(member.id))
            if action == "deadline":
                kw["deadline"] = timestamp(kw.pop("value"))
            if action == "swap":
                kw["pair"] = kw.pop("value").split()
                require(len(kw["pair"]) == 2, "Enter two Discord IDs.")
            if action == "draw" and "value" in kw:
                kw["heat"] = kw.pop("value").split()
            new = await self.store.change(e, str(i.user.id), administrator(i), action, **kw)
            if action == "submit" and new.groups[kw["group"]].get("partial"):
                return await self.score_entry(i, new, kw["group"])
            if (
                action != "submit"
                and not new.draft
                and new.ready()
                and new.stage in ("Q1", "Q2", "Q3")
            ):
                # The recovery worker can win this race after the approval commits.
                try:
                    new = await self.store.change(
                        new, str(i.user.id), administrator(i), "draw", automatic=True
                    )
                except Invalid:
                    new = await self.store.active(e.guild)
            if action in ("draw", "swap"):
                return await self.dashboard(i, new)
            if action in (
                "add",
                "remove",
                "seed",
                "close",
                "pause",
                "resume",
                "deadline",
                "publish",
                "approve",
                "reject",
                "reopen",
                "override",
                "undo_race",
                "refill",
                "correct",
            ):
                await send(i, "Saved.")
                return await self.dashboard(i, new)
            await send(
                i,
                {
                    "join": "Registered.",
                    "leave": "Withdrawn.",
                    "submit": "Results recorded. Your group is complete.",
                    "notify": "Opponent notification queued.",
                }.get(action, "Saved."),
            )
        except Invalid as exc:
            await send(i, str(exc))

    def form(self, e, action, title, hint, **data):
        async def submit(i, value):
            await self.mutate(i, e, action, value=value, **data)

        async def launch(i):
            await i.response.send_modal(Form(title, [(title, hint)], submit))

        return launch

    def confirm(self, e, action, detail, **data):
        async def ask(i):
            await send(
                i,
                detail,
                Panel().button(
                    "Confirm " + action,
                    partial(self.mutate, e=e, action=action, **data),
                    danger=True,
                ),
            )

        return ask

    def exceptional(self, e, action, **data):
        async def submit(i, *args):
            if len(args) == 2:
                data["value"], data["reason"] = args
            else:
                data["value"] = args[0]
            await self.confirm(e, action, f"Confirm {action} • " + " · ".join(args), **data)(i)

        async def launch(i):
            fields = [("Reason", "Required for the audit log")]
            if action in ("correct", "override"):
                hint = (
                    "races 123 (include the filler)"
                    if e.groups[data["group"]]["n"] == 1
                    else "7 5 0 or races 123 213 123"
                )
                fields.insert(0, ("Result", hint))
            await i.response.send_modal(Form(action.title(), fields, submit))

        return launch

    async def context_for(self, i, source):
        e = await self.store.active(i.guild_id)
        group = None
        if source:
            key = await self.store.db.fetchval(
                """SELECT kind FROM cm_messages
                WHERE event=$1 AND channel=$2 AND message=$3\n                AND kind NOT LIKE 'announce:%'""",
                UUID(e.id),
                i.channel_id,
                i.message.id,
            )
            if source in ("manage_round", "complete_round", "auto_round", "paused_round"):
                notice = round_notice(e)
                require(
                    key == f"ready:{len(e.groups)}" and notice and notice[1] == source,
                    "This notice has changed. Use the latest tournament message.",
                )
            else:
                prefix = "registration" if source == "locked_registration" else source
                require(key and key.startswith(prefix + ":"), "This control has expired.")
            if source == "group":
                group = key.split(":")[1]
                require(group in e.current(), "That round has ended.")
        return e, group

    async def registration_context(self, i, source):
        e, _ = await self.context_for(i, source)
        require(e.opened, "Registration is permanently locked.")
        require(str(i.user.id) not in e.active, "Already registered.")
        return e, await trainer(i.user, e.guild)

    async def register(self, i, e, profile):
        if profile:
            return await self.mutate(i, e, "join", **profile)

        async def submit(j, name):
            if j.user.id != i.user.id:
                return await send(j, "This registration belongs to another trainer.")
            await self.mutate(j, e, "join", name=name)

        async def prompt(j):
            form = Form(
                "Register for CM", [("In-game trainer name", "As shown in Uma Musume")], submit
            )
            form.children[0].style = discord.TextStyle.short
            form.children[0].max_length = 60
            await j.response.send_modal(form)

        if i.response.is_done():
            return await send(
                i, "Enter your in-game name to register.", Panel().button("Enter name", prompt)
            )
        await prompt(i)

    async def summary(self, i, op):
        await i.response.defer(ephemeral=True, thinking=True)
        event_id = await self.store.db.fetchval(
            """SELECT m.event FROM cm_messages m JOIN cm_tournaments t ON t.id=m.event
               WHERE m.kind='summary' AND t.state='Completed' AND t.guild_id=$1
               AND m.channel=$2 AND m.message=$3""",
            i.guild_id,
            i.channel_id,
            i.message.id,
        )
        if not event_id:
            return await send(i, "Tournament summary unavailable.")
        if op == "leaderboard":
            return await self.show_leaderboard(i)
        events = await self.store.history(i.guild_id, str(event_id))
        if events:
            return await show(i, board(events[0], section=op))
        await send(i, "Tournament unavailable.")

    async def open(self, i, op, source=None):
        if source == "summary":
            return await self.summary(i, op)
        room_modal = source == "group" and op in ("rooms", "append")
        if not room_modal and op not in ("submit", "join"):
            await i.response.defer(ephemeral=True, thinking=True)
        try:
            if op in ("submit", "join"):
                # A modal needs the initial Discord response. Defer only on a slow lookup.
                resolve = self.registration_context if op == "join" else self.context_for
                lookup = asyncio.create_task(resolve(i, source))
                _, pending = await asyncio.wait({lookup}, timeout=MODAL_LOOKUP_SECONDS)
                if pending:
                    await i.response.defer(ephemeral=True, thinking=True)
                if op == "join":
                    e, profile = await lookup
                    return await self.register(i, e, profile)
                e, group = await lookup
            else:
                e, group = await self.context_for(i, source)
            actor = str(i.user.id)
            if op == "leave":
                return await self.mutate(i, e, op)
            if op == "standings":
                return await show(i, board(e))
            if op == "rules":
                return await send(i, e.rules)
            own = [k for k, g in e.current().items() if actor in g["users"]]
            if op == "status":
                lines = progress(e)
                if actor in e.active:
                    lines.append(f"Registered · {e.table()[1][actor]} qualification points")
                    for k in own:
                        lines.append(coordination(e, k))
                else:
                    lines.append("You are not registered.")
                return await show(i, lines)
            if op in ("group", "rooms", "append", "submit", "notify"):
                if not group and len(own) > 1:
                    return await self.assignments(i, e, own, op)
                k = group or (own[0] if own else None)
                require(k and (k in own or administrator(i)), "No matching current group.")
                if op == "submit":
                    return await self.score_entry(i, e, k)
                if op == "notify":
                    return await self.mutate(i, e, "notify", group=k)
                if room_modal:
                    return await self.form(
                        e,
                        op,
                        "Add room IDs" if op == "append" else "Replace all room IDs",
                        "Space-separated IDs",
                        group=k,
                    )(i)
                return await self.group_panel(i, e, k)
            require(administrator(i), "Administrator permission required.")
            if op in ("pause", "resume"):
                return await self.mutate(i, e, op)
            if op == "start":
                action = e.next_action()
                require(action and e.advance_at and not e.paused, "Countdown no longer active.")
                if action == "complete":
                    return await self.confirm(
                        e, "complete", f"Confirm champion <@{e.selected(True)[0]}>?"
                    )(i)
                return await self.mutate(i, e, action)
            await self.dashboard(i, e)
        except Invalid as exc:
            await send(i, str(exc))
        except asyncio.TimeoutError:
            await send(i, "The request timed out. Check your group before retrying.")

    async def assignments(self, i, e, keys, op):
        actor = str(i.user.id)
        panel = Panel()
        lines = ["**Your assignments** · Use the same three Umas in both groups."]
        for k in sorted(keys, key=lambda key: e.groups[key]["number"]):
            g = e.groups[k]
            role = "Filler" if actor in g.get("fillers", []) else "Scoring"
            title = f"Group {g['number']} · {role}"
            opponents = " · ".join(f"<@{u}>" for u in g["users"] if u != actor)
            link = await self.group_link(e, k) if op == "group" else ""
            lines.append(f"{title} · {opponents} · {status(g)}{link}")
            callback = self.score_entry if op == "submit" else self.group_panel
            panel.button(
                title,
                partial(callback, e=e, k=k),
                disabled=op != "group" and bool(g["pending"] or g["approved"]),
            )
        await send(i, "\n".join(lines), panel)

    @staticmethod
    def race_names(e, g):
        return [
            ("🔄 " if u in g.get("fillers", []) else "") + e.players[u]["name"] for u in g["users"]
        ]

    async def score_entry(self, i, e, k):
        g = e.groups[k]
        require(not g["pending"], "A submission is awaiting review.")
        require(not g["approved"], "This group's results are already recorded.")

        async def submit(j, value):
            await self.mutate(j, e, "submit", group=k, value=value)

        if g["stage"] == "Final":
            race = len(g.get("partial", [])) + 1

            async def save_race(j, value):
                await self.mutate(j, e, "submit", group=k, value=value, race=race)

            prompt = f"Grand Final · Race {race} of 5 · Select first → second → third"
            if race > 1:
                prompt = f"Saved {race - 1}/5 races. You can resume with /cm submit.\n" + prompt
            return await race_picker(i, self.race_names(e, g), 1, save_race, prompt=prompt)

        if g["n"] == 1:
            return await race_picker(i, self.race_names(e, g), 1, submit)

        async def popup(j):
            await j.response.send_modal(ScoreForm(e, g, submit))

        if i.response.is_done():
            return await send(i, "Your group is ready.", Panel().button("Open scores", popup))
        await popup(i)

    async def group_panel(self, i, e, k):
        g = e.groups[k]
        v = Panel()
        if not g["approved"] and not g["pending"] and k in e.current():
            for title, action in (("Add Room IDs", "append"), ("Update Room IDs", "rooms")):
                v.button(title, self.form(e, action, title, "Space-separated IDs", group=k))
            v.button(
                "Notify Opponents",
                partial(self.mutate, e=e, action="notify", group=k),
                disabled=not g["rooms"] or g["notified"],
            )

            async def submit(j, value):
                await self.mutate(j, e, "submit", group=k, value=value)

            async def races(j):
                if g["stage"] == "Final":
                    return await self.score_entry(j, e, k)
                await race_picker(j, self.race_names(e, g), g["n"], submit)

            async def summary(j):
                await j.response.send_modal(
                    Form(
                        "Submit results",
                        [
                            (
                                "Slot order • points or placement counts",
                                "7 5 0 or counts 2 1 0 / 1 2 0 / 0 0 3",
                            )
                        ],
                        submit,
                    )
                )

            v.button("Race orders", races)
            if g["n"] != 1 and not g.get("partial"):
                v.button("Submit totals or counts", summary)
        text = coordination(e, k)
        text += await self.group_link(e, k)
        await send(i, text, v if v.children else None)

    async def group_link(self, e, k):
        ref = await self.store.db.fetchrow(
            "SELECT channel,message FROM cm_messages WHERE event=$1 AND kind=$2",
            UUID(e.id),
            "group:" + k,
        )
        if ref:
            return f"\n[Coordination](https://discord.com/channels/{e.guild}/{ref['channel']}/{ref['message']})"
        return ""

    async def dashboard(self, i, e):
        if not administrator(i) or i.guild_id != e.guild:
            return await send(i, "Administrator permission required.")
        if e.stage in END:
            return await show(i, board(e))
        v = Panel()
        v.button("Participants", partial(self.roster, e=e))
        v.button("Groups & results", partial(self.reviews, e=e))
        v.button("Standings", partial(self.open, op="standings"))
        v.button("Refresh", partial(self.open, op="manage"))
        v.button(
            "Next deadline", self.form(e, "deadline", "Next round deadline", "2027-01-21T19:00Z")
        )
        v.button(
            "Resume Progression" if e.paused else "Pause Progression",
            partial(self.mutate, e=e, action="resume" if e.paused else "pause"),
        )
        lines = progress(e)
        if e.next_deadline:
            lines.append(f"Next publication deadline <t:{e.next_deadline}:F>")
        if e.conflict:
            v.button("Void affected final", self.exceptional(e, "reopen"), danger=True)
        elif e.stage == "Awaiting tiebreaker" and len(e.tie["remaining"]) > 3:
            lines += ["Choose a heat. Last place is eliminated."] + [
                f"<@{u}> · {u}" for u in e.tie["remaining"]
            ]

            async def heat(j, value):
                await self.mutate(j, e, "draw", value=value)

            v.member("Arrange heat • select three trainers", heat, minimum=3, maximum=3)
        elif e.stage == "Final" and e.ready() and e.selected(True):
            v.button(
                "Complete" if e.paused else "Complete Now",
                self.confirm(e, "complete", f"Champion <@{e.selected(True)[0]}>"),
            )
        elif not e.advance_at:
            can_draw = (
                e.ready()
                or e.stage == "Awaiting tiebreaker"
                or (e.stage in ("Registration", "Q1") and len(e.waiting()) >= 3)
            )
            v.button(
                "Regenerate" if e.draft else "Prepare draw",
                partial(self.mutate, e=e, action="draw"),
                disabled=not can_draw,
            )
            if not can_draw:
                if e.stage == "Registration":
                    lines.append("At least three trainers are needed to form the first group.")
                elif e.stage == "Q1" and e.opened:
                    lines.append("Use Participants → Close registration before Round 2.")
                else:
                    lines.append("Resolve unassigned trainers and finish remaining groups.")
        if e.draft and e.advance_at:
            v.button("Start Now", partial(self.mutate, e=e, action="publish"))
            v.button("Matchmaking Details", partial(self.matchmaking_details, e=e))
        elif e.draft:
            lines.extend(draft_lines(e))
            if len(e.draft["groups"]) > 1:

                async def swap(j, value):
                    await self.mutate(j, e, "swap", value=value)

                if e.draft.get("fillers"):
                    lines.append("Swapping trainers exchanges both scoring and filler assignments.")
                v.member("Swap two trainers", swap, minimum=2, maximum=2)
            v.button(
                "Publish", self.confirm(e, "publish", "Publish these groups and notify trainers?")
            )
        lines.extend(f"#{k} · Group {g['number']} · {status(g)}" for k, g in e.current().items())
        v.button("Cancel CM", self.exceptional(e, "cancel"), danger=True)
        await show(i, lines, v)

    async def matchmaking_details(self, i, e):
        if not administrator(i) or i.guild_id != e.guild:
            return await send(i, "Administrator permission required.")
        await show(i, draft_lines(e))

    async def roster(self, i, e):
        v = Panel()
        if e.registration_locked or e.stage not in ("Registration", "Q1"):
            return await show(i, registration(e))

        v.button(
            "Close registration",
            self.confirm(
                e,
                "close",
                "Close registration permanently? Any remaining Round 1 slots will be filled automatically.",
            ),
        )

        async def add(j, member):
            await self.mutate(j, e, "add", target=member)

        v.member("Add a linked trainer", add)

        async def edit(j, member):
            u = str(member.id)
            if u not in e.waiting():
                return await send(j, "Choose a registered trainer without a group.")
            controls = Panel()
            controls.button(
                "Seed", self.form(e, "seed", "Seed", "Positive number, 0 to clear", user=u)
            )
            controls.button("Remove", self.confirm(e, "remove", f"Remove <@{u}>?", user=u))
            await send(j, f"<@{u}> · {u}", controls)

        if e.waiting():
            v.member("Seed or remove an unassigned trainer", edit)
        await show(i, registration(e), v)

    async def reviews(self, i, e, page=0):
        keys = sorted(
            e.valid(), key=lambda k: (not e.groups[k]["pending"], k not in e.current(), int(k))
        )
        if not keys:
            return await send(i, "No published groups.")

        async def inspect(j, k):
            g = e.groups[k]
            v = Panel()
            text = coordination(e, k, review=True)
            if g["pending"]:
                result = g["pending"]
                text += f"\nSubmitted by <@{result['actor']}>"
                if result.get("evidence"):
                    text += "\n" + result["evidence"]
                if result["reason"]:
                    text += "\n" + result["reason"]
                v.button("Approve", partial(self.mutate, e=e, action="approve", group=k))
                v.button("Reject", self.form(e, "reject", "Feedback", "Explain the issue", group=k))
            elif g["approved"] and (
                k in e.current()
                or e.can_correct_heat(g)
                or (g["stage"].startswith("Q") and not e.tie)
                or (e.stage == "Awaiting tiebreaker" and g["stage"] == e.tie["origin"])
            ):
                v.button("Correct", self.exceptional(e, "correct", group=k))
            elif k in e.current():
                v.button("Coordinate", partial(self.group_panel, e=e, k=k))
                if g.get("partial"):
                    v.button(
                        "Undo last race", self.exceptional(e, "undo_race", group=k), danger=True
                    )
                v.button("Override score", self.exceptional(e, "override", group=k), danger=True)
                if g.get("fillers") and (g["n"] != 1 or e.tie["origin"] == "Q3"):

                    async def refill(q, member):
                        async def target(m, new):
                            await self.exceptional(
                                e, "refill", group=k, old=str(member.id), user=str(new.id)
                            )(m)

                        await send(
                            q,
                            "Choose an assigned trainer outside this group without another filler duty.",
                            Panel().member("New filler", target),
                        )

                    v.member("Replace a filler", refill)
            await show(j, text.splitlines(), v if v.children else None)

        v = Panel().choose(
            "Choose a group",
            [
                (k, f"#{k} • {e.groups[k]['stage']} • {status(e.groups[k])}")
                for k in keys[page : page + 25]
            ],
            inspect,
        )
        if page:
            v.button("Previous", partial(self.reviews, e=e, page=page - 25))
        if page + 25 < len(keys):
            v.button("Next", partial(self.reviews, e=e, page=page + 25))
        await send(i, "Review submissions or intervene in a group.", v)

    @cm.command(name="rules", description="View Champions Meeting rules and scoring")
    async def rules(self, interaction: discord.Interaction):
        await send(interaction, RULES)

    @cm.command(name="create", description="Open CM registration for 24 hours")
    @app_commands.checks.has_permissions(administrator=True)
    async def create(
        self,
        interaction: discord.Interaction,
        name: str,
        channel: discord.TextChannel,
    ):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            require(channel.guild.id == interaction.guild_id, "Select a channel in this server.")
            perms = channel.permissions_for(interaction.guild.me)
            require(
                perms.view_channel and perms.send_messages and perms.read_message_history,
                "Grant View Channel, Send Messages and Read Message History.",
            )
            e = Event(
                interaction.guild_id,
                channel.id,
                name,
                str(interaction.user.id),
            )
            await self.store.create(e, administrator(interaction))
            await self.dashboard(interaction, e)
        except Invalid as exc:
            await send(interaction, str(exc))

    @cm.command(name="submit", description="Submit your group's results")
    async def submit(self, interaction: discord.Interaction):
        await self.open(interaction, "submit")

    @cm.command(name="history", description="Browse completed Champions Meetings")
    async def history(self, interaction: discord.Interaction, tournament: str | None = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        events = await self.store.history(interaction.guild_id, tournament)
        if tournament and events:
            return await show(interaction, board(events[0]))
        await show(
            interaction,
            [f"**{clean(e.name)}** • <@{e.champion}> • {len(e.active)} trainers" for e in events],
        )

    @history.autocomplete("tournament")
    async def completed(self, interaction: discord.Interaction, current: str):
        rows = await self.store.db.fetch(
            """SELECT id,snapshot->>'name' AS name FROM cm_tournaments
            WHERE guild_id=$1 AND state='Completed' AND strpos(lower(snapshot->>'name'),lower($2))>0
            ORDER BY updated_at DESC LIMIT 25""",
            interaction.guild_id,
            current,
        )
        return [app_commands.Choice(name=r["name"], value=str(r["id"])) for r in rows]

    @cm.command(name="profile", description="View a trainer's CM record")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        stats = statistics(await self.store.history(interaction.guild_id))
        u = str((member or interaction.user).id)
        if u not in stats:
            return await send(interaction, "No completed tournaments.")
        s = stats[u]
        rate = f"{s['wins'] / s['known']:.1%}" if s["known"] else "unknown"
        lines = [
            f"**{clean(s['name'])}** • {s['events']} tournaments • Best #{s['best']}",
            f"Championships {s['titles']} • Podiums {s['podiums']} • Finals {s['finals']}",
            f"Qualification {s['qualification']} pt • {s['wins']} wins in {s['known']} known races ({rate})",
            f"Filler groups · {s['fillers']} (excluded from competitive results)",
            "**Opponents by groups shared**",
        ]
        await show(interaction, lines + [f"<@{v}> × {n}" for v, n in s["opponents"].most_common()])

    @cm.command(name="leaderboard", description="All-time CM leaderboard for this server")
    async def leaderboard(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.show_leaderboard(interaction)

    async def show_leaderboard(self, interaction):
        stats = statistics(await self.store.history(interaction.guild_id))
        values = {
            u: tuple(s[k] for k in ("titles", "podiums", "finals", "qualification"))
            for u, s in stats.items()
        }
        await show(
            interaction,
            ["**Titles • Podiums • Finals • Qualification points**"]
            + [
                f"{rank}. {clean(stats[u]['name'])} · " + " · ".join(map(str, values[u]))
                for rank, u in ranked(values)
            ],
        )

    @cm.command(name="manage", description="Open the organizer dashboard")
    @app_commands.checks.has_permissions(administrator=True)
    async def manage(self, interaction: discord.Interaction):
        await self.open(interaction, "manage")

    @cm.command(name="join", description="Register for the CM")
    async def join(self, interaction: discord.Interaction):
        await self.open(interaction, "join")

    @cm.command(name="leave", description="Withdraw before assignment")
    async def leave(self, interaction: discord.Interaction):
        await self.open(interaction, "leave")

    @cm.command(name="status", description="Show your tournament progress")
    async def status(self, interaction: discord.Interaction):
        await self.open(interaction, "status")

    @cm.command(name="group", description="View your group and coordination link")
    async def group(self, interaction: discord.Interaction):
        await self.open(interaction, "group")

    @cm.command(name="rooms", description="Manage your group’s rooms")
    async def rooms(self, interaction: discord.Interaction):
        await self.open(interaction, "rooms")

    @cm.command(name="standings", description="View live scores")
    async def standings(self, interaction: discord.Interaction):
        await self.open(interaction, "standings")
