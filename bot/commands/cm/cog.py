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
    return dict(name=member.display_name)


PUBLIC = {
    "registration": [
        ("Register", "join"),
        ("Withdraw", "leave"),
        ("My Status", "status"),
        ("View Rules", "rules"),
    ],
    "board": [("My Group", "group"), ("Standings", "standings"), ("Manage", "manage")],
    "manage_round": [("Manage Tournament", "manage")],
    "review_round": [("Review Matchmaking", "manage"), ("View Standings", "standings")],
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
            if action in ("add", "join", "replace"):
                member = kw.pop("target", i.user)
                kw.update(await trainer(member, e.guild), user=str(member.id))
            if action == "deadline":
                kw["deadline"] = timestamp(kw.pop("value"))
            if action == "swap":
                kw["pair"] = kw.pop("value").split()
                require(len(kw["pair"]) == 2, "Enter two Discord IDs.")
            if action == "draw" and "value" in kw:
                kw["heat"] = kw.pop("value").split()
            new = await self.store.change(e, str(i.user.id), administrator(i), action, **kw)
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
                "rename",
                "seed",
                "close",
                "open",
                "deadline",
                "publish",
                "approve",
                "reject",
                "reopen",
                "override",
                "replace",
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
                fields.insert(0, ("Result", "7 5 0 or races 123 213 123"))
            await i.response.send_modal(Form(action.title(), fields, submit))

        return launch

    async def context_for(self, i, source):
        e = await self.store.active(i.guild_id)
        group = None
        if source:
            key = await self.store.db.fetchval(
                """SELECT kind FROM cm_messages
                WHERE event=$1 AND channel=$2 AND message=$3""",
                UUID(e.id),
                i.channel_id,
                i.message.id,
            )
            if source in ("manage_round", "review_round"):
                notice = round_notice(e)
                require(
                    key == f"ready:{len(e.groups)}" and notice and notice[1] == source,
                    "This notice has changed. Use the latest tournament message.",
                )
            else:
                require(key and key.startswith(source + ":"), "This control has expired.")
            if source == "group":
                group = key.split(":")[1]
                require(group in e.current(), "That round has ended.")
        return e, group

    async def open(self, i, op, source=None):
        room_modal = source == "group" and op in ("rooms", "append")
        if not room_modal and op != "submit":
            await i.response.defer(ephemeral=True, thinking=True)
        try:
            if op == "submit":
                # A modal needs the initial Discord response. Defer only on a slow lookup.
                lookup = asyncio.create_task(self.context_for(i, source))
                _, pending = await asyncio.wait({lookup}, timeout=MODAL_LOOKUP_SECONDS)
                if pending:
                    await i.response.defer(ephemeral=True, thinking=True)
                e, group = await lookup
            else:
                e, group = await self.context_for(i, source)
            actor = str(i.user.id)
            if op in ("join", "leave"):
                return await self.mutate(i, e, op)
            if op == "standings":
                return await show(i, board(e))
            if op == "rules":
                return await send(i, e.rules)
            own = next((k for k, g in e.current().items() if actor in g["users"]), None)
            if op == "status":
                lines = progress(e)
                if actor in e.active:
                    lines.append(f"Registered · {e.table()[1][actor]} qualification points")
                    if own:
                        lines.append(coordination(e, own))
                else:
                    lines.append("You are not registered.")
                return await show(i, lines)
            if op in ("group", "rooms", "append", "submit", "notify"):
                k = group or own
                require(k and (k == own or administrator(i)), "No matching current group.")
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
            await self.dashboard(i, e)
        except Invalid as exc:
            await send(i, str(exc))
        except asyncio.TimeoutError:
            await send(i, "The request timed out. Check your group before retrying.")

    async def score_entry(self, i, e, k):
        g = e.groups[k]
        require(not g["pending"], "A submission is awaiting review.")
        require(not g["approved"], "This group's results are already recorded.")

        async def submit(j, value):
            await self.mutate(j, e, "submit", group=k, value=value)

        if g["n"] == 1:
            return await race_picker(i, [e.players[u]["name"] for u in g["users"]], 1, submit)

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
                await race_picker(j, [e.players[u]["name"] for u in g["users"]], g["n"], submit)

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
            if g["n"] != 1:
                v.button("Submit totals or counts", summary)
        text = coordination(e, k)
        ref = await self.store.db.fetchrow(
            "SELECT channel,message FROM cm_messages WHERE event=$1 AND kind=$2",
            UUID(e.id),
            "group:" + k,
        )
        if ref:
            text += f"\n[Coordination](https://discord.com/channels/{e.guild}/{ref['channel']}/{ref['message']})"
        await send(i, text, v if v.children else None)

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

            v.member("Arrange heat • select two or three trainers", heat, minimum=2, maximum=3)
        elif e.stage == "Final" and e.ready() and e.selected(True):
            v.button("Complete", self.confirm(e, "complete", f"Champion <@{e.selected(True)[0]}>"))
        else:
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
        if e.draft:
            lines.extend(draft_lines(e))
            if len(e.draft["groups"]) > 1:

                async def swap(j, value):
                    await self.mutate(j, e, "swap", value=value)

                v.member("Swap two trainers", swap, minimum=2, maximum=2)
            v.button(
                "Publish", self.confirm(e, "publish", "Publish these groups and notify trainers?")
            )
        lines.extend(f"#{k} · Group {g['number']} · {status(g)}" for k, g in e.current().items())
        v.button("Cancel CM", self.exceptional(e, "cancel"), danger=True)
        await show(i, lines, v)

    async def roster(self, i, e):
        v = Panel()
        if e.stage in ("Registration", "Q1"):
            if e.opened and e.stage == "Registration":
                v.button(
                    "Close registration",
                    self.confirm(
                        e,
                        "close",
                        "Close registration now and publish all complete Round 1 groups?",
                    ),
                )
            elif e.opened:
                v.button("Close registration", partial(self.mutate, e=e, action="close"))
            else:
                v.button("Reopen registration", partial(self.mutate, e=e, action="open"))

            async def add(j, member):
                await self.mutate(j, e, "add", target=member)

            v.member("Add a server member", add)

        async def edit(j, member):
            u = str(member.id)
            if u not in e.active:
                return await send(j, "Not registered.")
            controls = Panel().button(
                "Rename", self.form(e, "rename", "Display name", "Tournament only", user=u)
            )
            if u in e.waiting():
                controls.button(
                    "Seed", self.form(e, "seed", "Seed", "Positive number, 0 to clear", user=u)
                )
                controls.button("Remove", self.confirm(e, "remove", f"Remove <@{u}>?", user=u))
            await send(j, f"<@{u}> · {u}", controls)

        v.member("Edit participant", edit)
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
                or (g["stage"].startswith("Q") and not e.tie)
                or (e.stage == "Awaiting tiebreaker" and g["stage"] == e.tie["origin"])
            ):
                v.button("Correct", self.exceptional(e, "correct", group=k))
            elif k in e.current():
                v.button("Coordinate", partial(self.group_panel, e=e, k=k))
                v.button("Override score", self.exceptional(e, "override", group=k), danger=True)
                if e.stage == "Q1":

                    async def replace(q, member):
                        async def target(m, new):
                            await self.exceptional(
                                e, "replace", group=k, old=str(member.id), target=new
                            )(m)

                        await send(
                            q,
                            "Select an unregistered replacement.",
                            Panel().member("Replacement", target),
                        )

                    v.member("Replace a Q1 participant", replace)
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
            "**Opponents by groups shared**",
        ]
        await show(interaction, lines + [f"<@{v}> × {n}" for v, n in s["opponents"].most_common()])

    @cm.command(name="leaderboard", description="All-time CM leaderboard for this server")
    async def leaderboard(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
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
