"""Transactional CM aggregate, append-only submissions and reporting projections."""

import asyncio
from dataclasses import asdict
from time import time
from uuid import UUID

from config.database import db
from services.cm.event import Event, END, ADMIN
from services.cm.history import places
from services.cm.scoring import require


class Store:
    def __init__(self, database=db):
        self.db = database

    async def active(self, guild):
        row = await self.db.fetchval(
            """SELECT snapshot FROM cm_tournaments
            WHERE guild_id=$1 AND state NOT IN ('Completed','Cancelled')""",
            guild,
        )
        require(row, "No active CM in this server.")
        return Event(**row)

    async def history(self, guild, event=None):
        rows = await self.db.fetch(
            """SELECT snapshot FROM cm_tournaments
            WHERE guild_id=$1 AND state='Completed' AND ($2::text IS NULL OR id::text=$2)
            ORDER BY updated_at DESC""",
            guild,
            event,
        )
        return [Event(**r["snapshot"]) for r in rows]

    async def create(self, e, admin):
        require(admin and e.guild, "Administrator permission required.")
        require(
            e.deadline > time()
            and e.name.strip()
            and len(e.name) <= 60
            and 0 < len(e.rules) <= 1000
            and len(e.settings) <= 400,
            "Check the tournament name (1–60 characters) and registration deadline.",
        )
        async with self.db.transaction() as c:
            await c.execute("SELECT pg_advisory_xact_lock($1::bigint)", e.guild)
            history = await c.fetch(
                """SELECT DISTINCT ON (s.uid) s.uid,placement,qualification
                FROM cm_standings s JOIN cm_tournaments t ON t.id=s.event
                WHERE guild_id=$1 AND state='Completed' ORDER BY s.uid, updated_at DESC""",
                e.guild,
            )
            e.history = {str(r["uid"]): [r["placement"], -r["qualification"]] for r in history}
            duties = await c.fetch(
                """SELECT m.uid,count(*) AS duties FROM cm_group_members m
                JOIN cm_tournaments t ON t.id=m.event
                WHERE t.guild_id=$1 AND t.state='Completed' AND m.is_filler GROUP BY m.uid""",
                e.guild,
            )
            e.past_fillers = {str(r["uid"]): r["duties"] for r in duties}
            e.created_at = int(time())
            inserted = await c.fetchval(
                """INSERT INTO cm_tournaments
                (id,guild_id,state,revision,snapshot) VALUES($1,$2,$3,0,$4)
                ON CONFLICT DO NOTHING RETURNING id""",
                UUID(e.id),
                e.guild,
                e.stage,
                asdict(e),
            )
            require(inserted, "There is already an active CM.")
            await self.log(c, e, e.organizer, "create", {})
        return e

    async def change(self, e, actor, admin, action, **data):
        require(action not in ADMIN or admin, "Administrator permission required.")
        if action == "draw":
            # Never keep a connection or row lock while optimizing.
            draft = Event(**asdict(e))
            await asyncio.to_thread(draft.prepare, data.get("heat"))
        async with self.db.transaction() as c:
            row = await c.fetchval(
                """SELECT snapshot FROM cm_tournaments
                WHERE id=$1 AND guild_id=$2 FOR UPDATE""",
                UUID(e.id),
                e.guild,
            )
            require(row and row["stage"] not in END, "Tournament closed or missing.")
            state = Event(**row)
            before = Event(**asdict(state))
            if action not in ("join", "leave"):
                # Independent group updates may interleave, but their own versions must match.
                k = data.get("group")
                independent = action in ("rooms", "append", "submit", "notify", "approve", "reject")
                require(
                    state.rev == e.rev
                    or (
                        independent
                        and state.stage == e.stage
                        and state.groups.get(k) == e.groups.get(k)
                    ),
                    "Stale controls. Refresh and retry.",
                )
            if action == "draw":
                state.draft = draft.draft
                state.sync_timer()
            else:
                state.apply(action, actor, admin, **data)
            state.rev += 1
            await c.execute(
                """UPDATE cm_tournaments SET snapshot=$2,revision=$3,state=$4,
                             updated_at=now() WHERE id=$1""",
                UUID(e.id),
                asdict(state),
                state.rev,
                state.stage,
            )
            await self.project(c, before, state, actor, action, data)
            if action != "publish" and len(state.groups) > len(before.groups):
                data["auto_published_q1"] = [k for k in state.groups if k not in before.groups]
            await self.log(c, state, actor, action, data)
            return state

    async def log(self, c, e, actor, action, data):
        await c.execute(
            "INSERT INTO cm_audit_log(event,revision,actor,action,details) VALUES($1,$2,$3,$4,$5)",
            UUID(e.id),
            e.rev,
            int(actor),
            action,
            data,
        )
        await c.execute(
            "INSERT INTO cm_delivery_queue(event,revision,notice) VALUES($1,$2,$3)",
            UUID(e.id),
            e.rev,
            dict(action=action, actor=actor, group=data.get("group"), user=data.get("user")),
        )

    async def project(self, c, old, e, actor, action, data):
        id = UUID(e.id)
        await c.executemany(
            """INSERT INTO cm_participants VALUES($1,$2,$3)
            ON CONFLICT(event,uid) DO UPDATE SET profile=excluded.profile""",
            [(id, int(u), p) for u, p in e.players.items() if old.players.get(u) != p],
        )
        stages = {g["stage"] for g in e.groups.values()}
        if e.draft:
            stages.add(e.draft["stage"])
        await c.execute("DELETE FROM cm_rounds WHERE event=$1 AND status='draft'", id)
        for stage in stages:
            draft = e.draft if e.draft.get("stage") == stage else None
            status = (
                "draft"
                if draft and not any(g["stage"] == stage for g in e.groups.values())
                else "published"
                if stage == e.stage
                else "finalized"
            )
            await c.execute(
                """INSERT INTO cm_rounds VALUES($1,$2,$3,$4)
                ON CONFLICT(event,stage) DO UPDATE SET status=$3,draft=$4""",
                id,
                stage,
                status,
                draft,
            )
        for k, g in e.groups.items():
            before = old.groups.get(k, {})
            if g == before:
                continue
            num = int(k)
            approved = g["approved"]
            await c.execute(
                """INSERT INTO cm_groups VALUES($1,$2,$3,$4,$5)
                ON CONFLICT(event,num) DO UPDATE SET metadata=$4,approved=$5""",
                id,
                num,
                g["stage"],
                {a: b for a, b in g.items() if a not in ("approved", "pending")},
                UUID(approved["id"]) if approved else None,
            )
            if g["users"] != before.get("users") or g.get("void"):
                await c.execute("DELETE FROM cm_group_members WHERE event=$1 AND num=$2", id, num)
                if not g.get("void"):
                    await c.executemany(
                        "INSERT INTO cm_group_members(event,num,stage,uid,slot,is_filler) VALUES($1,$2,$3,$4,$5,$6)",
                        [
                            (id, num, g["stage"], int(u), i, u in g.get("fillers", []))
                            for i, u in enumerate(g["users"], 1)
                        ],
                    )
            if g["rooms"] != before.get("rooms", []):
                await c.execute(
                    """INSERT INTO cm_rooms(event,num,revision,actor,rooms)
                    VALUES($1,$2,$3,$4,$5)""",
                    id,
                    num,
                    e.rev,
                    int(actor),
                    g["rooms"],
                )
            if k != data.get("group") or g.get("partial"):
                continue
            if action in ("submit", "correct", "override"):
                result = g["pending"] or approved
                sid = UUID(result["id"])
                await c.execute(
                    """INSERT INTO cm_result_submissions
                    (id,event,num,submitted_by,payload,status) VALUES($1,$2,$3,$4,$5,'pending')""",
                    sid,
                    id,
                    num,
                    int(actor),
                    result,
                )
                await c.executemany(
                    "INSERT INTO cm_result_scores VALUES($1,$2,$3,$4)",
                    [
                        (sid, int(u), p, (result["counts"] or {}).get(u))
                        for u, p in result["points"].items()
                    ],
                )
                await c.executemany(
                    "INSERT INTO cm_race_results VALUES($1,$2,$3)",
                    [
                        (sid, i, list(map(int, order)))
                        for i, order in enumerate(result["orders"], 1)
                    ],
                )
            if action in ("submit", "approve", "reject", "override"):
                await c.execute(
                    """UPDATE cm_result_submissions SET status=$3,reviewer=$4
                    WHERE event=$1 AND num=$2 AND status='pending'""",
                    id,
                    num,
                    "rejected" if action == "reject" else "approved",
                    None if action == "submit" else int(actor),
                )
        if old.tie != e.tie or old.decisions != e.decisions:
            await c.execute(
                "INSERT INTO cm_tiebreakers VALUES($1,$2,$3)",
                id,
                e.rev,
                dict(active=e.tie, decisions=e.decisions),
            )
        if action not in (
            "join",
            "add",
            "remove",
            "leave",
            "submit",
            "undo_race",
            "approve",
            "override",
            "publish",
            "reopen",
            "complete",
        ):
            return
        placement = places(e)
        final = e.table(True)[1]
        await c.execute("DELETE FROM cm_standings WHERE event=$1", id)
        await c.executemany(
            "INSERT INTO cm_standings VALUES($1,$2,$3,$4,$5)",
            [(id, int(u), p, final.get(u), placement[u]) for u, p in e.table()[1].items()],
        )
