"""Reconcile editable Discord messages from committed CM snapshots."""

import asyncio
import logging
from time import time
from uuid import UUID

import discord

from services.cm.event import END, Event
from services.cm.scoring import Invalid
from .render import (
    board,
    clean,
    coordination,
    label,
    pages,
    registration,
    round_notice,
    trainer_mention,
)

log = logging.getLogger(__name__)


def mentions(users):
    return discord.AllowedMentions(
        everyone=False,
        roles=False,
        replied_user=False,
        users=[discord.Object(id=int(u)) for u in users],
    )


class Delivery:
    def __init__(self, cog):
        self.cog = cog
        self.bot = cog.bot
        self.store = cog.store
        self.db = self.store.db
        self.check = True

    async def tick(self):
        # Leases allow a failed send or interrupted restart to be retried.
        if self.check:
            await self.db.execute("""INSERT INTO cm_delivery_queue(event,revision,notice)
                SELECT id,revision,'{}'::jsonb FROM cm_tournaments
                WHERE state NOT IN ('Completed','Cancelled') ON CONFLICT DO NOTHING""")
        await self.db.execute("""INSERT INTO cm_delivery_queue(event,revision,notice)
            SELECT id,revision,'{}'::jsonb FROM cm_tournaments WHERE
            (state='Registration' AND (snapshot->>'opened')::boolean
            AND (snapshot->>'deadline')::bigint <= extract(epoch from now()))
            OR (state NOT IN ('Completed','Cancelled')
                AND (snapshot->>'advance_at')::bigint BETWEEN 1 AND extract(epoch from now()))
            ON CONFLICT DO NOTHING""")
        rows = await self.db.fetch("""SELECT DISTINCT event FROM cm_delivery_queue
                                  WHERE retry_at<=now()""")
        for row in rows:
            try:
                await self.deliver(row["event"])
            except (Invalid, discord.HTTPException, asyncio.TimeoutError):
                log.warning("CM delivery deferred for %s", row["event"], exc_info=True)
            except Exception:
                log.exception("CM recovery failed for %s", row["event"])
        self.check = False

    async def deliver(self, id):
        work = await self.db.fetch(
            """UPDATE cm_delivery_queue SET retry_at=now()+interval '60 seconds'
            WHERE event=$1 AND retry_at<=now() RETURNING revision,notice""",
            id,
        )
        if not work:
            return
        e = Event(**await self.db.fetchval("SELECT snapshot FROM cm_tournaments WHERE id=$1", id))
        if e.stage == "Registration" and (not e.opened or time() >= e.deadline):
            # Older versions closed registration at the deadline without drawing.
            # Respect a manual close when recovering those tournaments.
            late = e.opened or bool(
                await self.db.fetchval(
                    """SELECT (details->>'automatic')::boolean FROM cm_audit_log
                   WHERE event=$1 AND action='close' ORDER BY revision DESC LIMIT 1""",
                    id,
                )
            )
            e = await self.store.change(
                e, e.organizer, True, "start_q1", automatic=True, late_registration=late
            )
        elif e.stage == "Q1" and not e.opened and e.waiting() and len(e.active) >= 3:
            # Closed uneven rosters persisted before automatic fillers.
            e = await self.store.change(e, e.organizer, True, "close", automatic=True)
        elif e.stage == "Q1" and len(e.waiting()) >= 3:
            # Recover complete late trios left unassigned by an older version.
            if not e.draft:
                e = await self.store.change(e, e.organizer, True, "draw", automatic=True)
            e = await self.store.change(e, e.organizer, True, "publish", automatic=True)
        if e.stage.startswith("TB"):
            g = next(iter(e.current().values()))
            if len(g["users"]) == 2 and not g["approved"] and not g["pending"]:
                e = await self.store.change(e, e.organizer, True, "fill_tie", automatic=True)
        tied = e.stage == "Awaiting tiebreaker"
        legacy_heat = tied and e.draft and len(e.draft["groups"][0]) == 2
        if (
            not e.conflict
            and (not e.draft or legacy_heat)
            and (
                (e.stage in ("Q1", "Q2", "Q3") and e.ready())
                or (
                    tied
                    and len(e.tie["remaining"]) <= 3
                    and not any(g["pending"] for g in e.valid().values())
                )
            )
        ):
            e = await self.store.change(e, e.organizer, True, "draw", automatic=True)
        action = e.next_action()
        if action and not e.paused:
            if not e.advance_at:
                e = await self.store.change(e, e.organizer, True, "schedule", automatic=True)
            elif time() >= e.advance_at:
                e = await self.store.change(e, e.organizer, True, action, automatic=True)
        channel = self.bot.get_channel(e.channel) or await self.bot.fetch_channel(e.channel)
        if channel.guild.id != e.guild:
            raise Invalid("Wrong server.")
        refs = {
            r["kind"]: dict(r)
            for r in await self.db.fetch("SELECT * FROM cm_messages WHERE event=$1", id)
        }
        closed = e.stage in END
        for kind, lines in (("registration", registration(e)), ("board", board(e))):
            parts = list(pages(lines))
            for i, content in enumerate(parts):
                controls = kind if i == 0 and not closed else None
                if controls == "registration" and e.registration_locked:
                    controls = "locked_registration"
                await self.put(e, refs, channel, f"{kind}:{i}", content, controls)
            for key in list(refs):
                if key.startswith(kind + ":") and int(key.split(":")[1]) >= len(parts):
                    await self.put(e, refs, channel, key, "See the updated first page.")
        for k, g in e.groups.items():
            await self.group(e, refs, channel, k, g)
        for item in work:
            notice = item["notice"]
            k = notice.get("group")
            if (
                notice.get("action") == "refill"
                and k in e.current()
                and notice.get("user") in e.groups[k].get("fillers", [])
            ):
                g = e.groups[k]
                await self.put(
                    e,
                    refs,
                    channel,
                    f"refill:{item['revision']}",
                    f"Updated Group {g['number']} · "
                    + " ".join(trainer_mention(g, u) for u in g["users"]),
                    users=g["users"],
                )
            if notice.get("action") == "notify" and k in e.current() and e.groups[k]["notified"]:
                users = [u for u in e.groups[k]["users"] if u != notice["actor"]]
                dest = self.bot.get_channel(refs["group:" + k]["channel"]) or channel
                await self.put(
                    e,
                    refs,
                    dest,
                    f"notify:{item['revision']}",
                    "Rooms ready · " + " ".join(f"<@{u}>" for u in users),
                    users=users,
                )
        await self.round_update(e, refs, channel)
        if closed:
            lines = board(e, summary=True)
            await self.put(
                e,
                refs,
                channel,
                "summary",
                "\n".join(lines)[:1900],
                controls="summary" if e.champion else None,
                users=[e.champion] if e.champion else [],
            )
        await self.db.execute(
            "DELETE FROM cm_delivery_queue WHERE event=$1 AND revision=ANY($2::bigint[])",
            id,
            [r["revision"] for r in work],
        )

    async def round_update(self, e, refs, channel):
        notice = round_notice(e)
        key = f"ready:{len(e.groups)}"
        if notice:
            text, controls = notice
            await self.put(e, refs, channel, key, text, controls, users=[e.organizer])
        # Retire outdated prompts when a late group starts, a correction is
        # pending or the tournament advances. Never recreate a deleted old prompt.
        for old_key, ref in refs.items():
            if not old_key.startswith("ready:") or (old_key == key and notice):
                continue
            if ref["content"] == "|retired":
                continue
            if e.stage in END:
                reason = f"Tournament {e.stage.lower()}."
            elif old_key == key:
                reason = "Results under review."
            else:
                reason = "New groups published."
            try:
                await channel.get_partial_message(ref["message"]).edit(
                    content=f"**{clean(e.name)}** · {reason} See the live standings.",
                    view=None,
                    allowed_mentions=mentions([]),
                )
            except discord.NotFound:
                pass
            await self.db.execute(
                "UPDATE cm_messages SET content='|retired' WHERE event=$1 AND kind=$2",
                UUID(e.id),
                old_key,
            )
            ref["content"] = "|retired"

    async def put(self, e, refs, channel, key, text, controls=None, users=(), thread=None):
        ref = refs.get(key)
        view = self.cog.public(controls) if controls else None
        # Include the presence of controls in the fingerprint for closure edits.
        content = (controls or "") + "|" + text
        message = None
        if ref and ref["channel"] == channel.id:
            if not self.check and ref["content"] == content and ref["thread"] == thread:
                return channel.get_partial_message(ref["message"])
            try:
                message = await channel.fetch_message(ref["message"])
                if ref["content"] != content or message.content != text.strip() or self.check:
                    await message.edit(content=text, view=view, allowed_mentions=mentions([]))
            except discord.NotFound:
                message = None
        if not message:
            message = await channel.send(text, view=view, allowed_mentions=mentions(users))
        await self.db.execute(
            """INSERT INTO cm_messages(event,kind,channel,message,thread,content)
            VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(event,kind) DO UPDATE SET
            channel=$3,message=$4,thread=$5,content=$6""",
            UUID(e.id),
            key,
            channel.id,
            message.id,
            thread,
            content,
        )
        refs[key] = dict(channel=channel.id, message=message.id, thread=thread, content=content)
        return message

    async def group(self, e, refs, channel, k, g):
        key = "group:" + k
        active = k in e.current()
        old = refs.get(key, {})
        thread = None
        if old.get("thread"):
            try:
                thread = self.bot.get_channel(old["thread"]) or await self.bot.fetch_channel(
                    old["thread"]
                )
            except (discord.NotFound, discord.Forbidden):
                pass
        if not active:
            if not old:
                return
            if not thread or not thread.archived:
                dest = thread or channel
                text = coordination(e, k) + "\nClosed"
                if old["channel"] == dest.id and old.get("content") != "|" + text:
                    try:
                        await self.put(e, refs, dest, key, text, thread=old["thread"])
                    except (discord.Forbidden, discord.NotFound):
                        log.warning("Cannot close CM group card %s", k)
            if thread and not thread.archived:
                try:
                    await thread.edit(archived=True)
                except discord.Forbidden:
                    log.warning("Cannot archive CM thread %s", thread.id)
            return
        controls = None if g["approved"] or g["pending"] else "group"
        title = f"{clean(e.name)} • {label(g['stage'])} • Group {g['number']}"
        if g["n"] == 1:
            title += " · " + ("Championship" if e.tie["origin"] == "Final" else "Qualification")
        starter = await self.put(
            e,
            refs,
            channel,
            "announce:" + k,
            title + " · " + " ".join(trainer_mention(g, u) for u in g["users"]),
            users=g["users"],
        )
        if not thread and active and (not old or old.get("thread") or self.check):
            try:
                thread = self.bot.get_channel(starter.id)
                if not thread:
                    thread = await starter.create_thread(name=title[:100])
            except (discord.HTTPException, AttributeError):
                thread = None
        if thread:
            try:
                if thread.archived:
                    await thread.edit(archived=False)
                await self.put(
                    e,
                    refs,
                    thread,
                    key,
                    coordination(e, k),
                    controls,
                    users=g["users"] if controls else (),
                    thread=thread.id,
                )
                return
            except discord.HTTPException:
                log.warning("Using CM channel fallback for group %s", k)
        await self.put(e, refs, channel, key, coordination(e, k), controls)
