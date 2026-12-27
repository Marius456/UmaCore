import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from types import SimpleNamespace
import discord
from bot.commands.cm.cog import ChampionsMeeting
from bot.commands.cm.delivery import Delivery
from bot.commands.cm.render import pages, board, registration, draft_lines
from bot.commands.cm.views import race_picker
from uuid import uuid4

from config.cm_schema import CM_SCHEMA
from config.database import Database
from models.cm import Store
from services.cm.event import Event, RULES
from services.cm.history import statistics
from services.cm.matching import seeded, swiss
from services.cm.scoring import Invalid, POSSIBLE, ranked, score


def event(n=12):
    e = Event(11, 22, "CM22", "99")
    for i in range(1, n + 1):
        e.apply("join", str(i), name=f"Trainer {i}")
    return e


def admin(e, action, **kw):
    e.apply(action, "99", True, **kw)


def draw(e):
    admin(e, "draw")
    admin(e, "publish")


def finish(e, raw="9 3 0"):
    for k, g in list(e.current().items()):
        e.apply("submit", g["users"][0], group=k, value=raw)
        admin(e, "approve", group=k)


class Rules(unittest.TestCase):
    def test_scoring(self):
        for n, size in [(3, 52), (5, 156)]:
            self.assertEqual(len(POSSIBLE[n][0]), size)
            for a in range(4 * n + 1):
                for b in range(4 * n + 1 - a):
                    p = (a, b, 4 * n - a - b)
                    raw = " ".join(map(str, p))
                    if p in POSSIBLE[n][0]:
                        self.assertIsNone(score("abc", n, raw)["counts"])
                    else:
                        with self.assertRaises(Invalid):
                            score("abc", n, raw)
        self.assertEqual(score("abc", 3, "counts 2 1 0 / 1 2 0 / 0 0 3")["points"]["a"], 7)
        for raw in ("-1 4 9", "6 6 1", "counts 3 0 0 3 0 0 0 0 3", "races 112 123 321"):
            with self.assertRaises(Invalid):
                score("abc", 3, raw)
        self.assertEqual(list(ranked(dict(a=2, b=2, c=1))), [(1, "a"), (1, "b"), (3, "c")])

    def test_draw(self):
        e = event()
        history = {str(i): [i, -9] for i in range(1, 7)}
        admin(e, "seed", user="12", value="1")
        groups = seeded(e.players, history)
        self.assertEqual(groups[0][0], "12")
        self.assertEqual(len({g[0] for g in groups} & set(history)), 3)
        admin(e, "draw")
        a, b = [g[0] for g in e.draft["groups"][:2]]
        admin(e, "swap", pair=[a, b])
        self.assertEqual(e.draft["groups"][1][0], a)
        admin(e, "publish")
        prior = e.opponents()
        groups, mode = swiss(e.table()[1], prior)
        self.assertEqual(mode, "exact")
        self.assertTrue(
            all(not prior[tuple(sorted((u, v)))] for g in groups for u in g for v in g if u != v)
        )
        small = event(3)
        draw(small)
        self.assertEqual(len(small.opponents()), 3)
        self.assertEqual(swiss(small.table()[1], small.opponents())[0], [["1", "2", "3"]])
        points = event(18).table()[1]
        self.assertEqual(swiss(points, {}), swiss(points, {}))

    def test_registration_rooms_and_corrections(self):
        e = event(4)
        with self.assertRaises(Invalid):
            e.apply("join", "1", name="Clone")
        draw(e)
        e.apply("leave", "4")
        finish(e)
        for i in "456":
            e.apply("join", i, name=i)
        draw(e)
        self.assertTrue(e.groups["1"]["approved"])
        with self.assertRaises(Invalid):
            e.apply("rooms", "1", group="2", value="12")
        with self.assertRaises(Invalid):
            e.apply("submit", "1", group="2", value="7 5 0")
        e.apply("rooms", "4", group="2", value="001 002")
        e.apply("rooms", "5", group="2", value="003")
        self.assertEqual(e.groups["2"]["rooms"], ["003"])
        e.apply("submit", "6", group="2", value="7 5 0")
        with self.assertRaises(Invalid):
            e.apply("submit", "4", group="2", value="7 5 0")
        with self.assertRaises(Invalid):
            e.apply("approve", "4", group="2")
        admin(e, "approve", group="2")
        admin(e, "correct", group="2", value="6 3 3", reason="Fix")
        admin(e, "approve", group="2")
        self.assertEqual(sum(e.table()[1].values()), 24)
        self.assertEqual(e.table()[1]["4"], 6)
        admin(e, "close")
        draw(e)
        with self.assertRaises(Invalid):
            e.apply("join", "7", name="X")

    def test_full_tournament(self):
        e = event()
        admin(e, "close")
        for stage in ("Q1", "Q2", "Q3"):
            draw(e)
            self.assertEqual(e.stage, stage)
            self.assertEqual(len(e.current()), 4)
            self.assertEqual(len({u for g in e.current().values() for u in g["users"]}), 12)
            finish(e, "races 123 123 123")
        self.assertEqual(sum(e.table()[1].values()), 144)
        while e.tie:
            e.prepare(e.tie["remaining"][:3])
            admin(e, "publish")
            finish(e, "races " + "123"[: len(next(iter(e.current().values()))["users"])])
        draw(e)
        self.assertEqual(sum(e.table(True)[1].values()), 0)
        finish(e, "races 213 123 123 123 321")
        admin(e, "complete")
        self.assertEqual(sum(e.table(True)[1].values()), 20)
        self.assertEqual(sum(g["n"] for g in e.groups.values() if g["n"] > 1), 41)
        self.assertEqual(statistics([e])[e.champion]["known"], 14)

    def test_ties(self):
        e = event(6)
        admin(e, "close")
        for _ in range(3):
            draw(e)
            finish(e, "4 4 4")
        self.assertTrue(e.tie)
        while e.tie:
            e.prepare(e.tie["remaining"][:3])
            admin(e, "publish")
            finish(e, "races 123")
        self.assertEqual(set(e.table()[1].values()), {12})
        draw(e)
        finish(e, "9 9 2")
        self.assertTrue(e.tie)
        draw(e)
        finish(e, "races 21")
        admin(e, "complete")
        self.assertEqual(e.champion, e.decisions["F"]["tied"][1])

    def test_deadlines_and_rejections(self):
        e = event(3)
        e.deadline = 1
        with self.assertRaises(Invalid):
            e.apply("join", "4", name="Late")
        admin(e, "close")
        draw(e)
        e.apply("submit", "1", group="1", value="7 5 0")
        with self.assertRaises(Invalid):
            admin(e, "draw")
        admin(e, "reject", group="1", value="Incorrect")
        self.assertEqual(e.table()[0]["1"], [None] * 3)
        finish(e)
        self.assertEqual(e.table()[0]["3"], [0, None, None])
        self.assertEqual(set(e.guarantees().values()), {"Finalist"})
        admin(e, "draw")
        self.assertIn("unavoidable", " ".join(draft_lines(e)))

    def test_finalist_change_and_recovery(self):
        e = event(6)
        admin(e, "close")
        for _ in range(3):
            draw(e)
            finish(e)
        while e.tie:
            draw(e)
            finish(e, "races " + "123"[: len(next(iter(e.current().values()))["users"])])
        draw(e)
        finalists = set(e.table(True)[1])
        for k in ("1", "2", "3", "4", "5", "6"):
            admin(e, "correct", group=k, value="0 3 9", reason="Fix")
            admin(e, "approve", group=k)
            if e.conflict:
                break
        self.assertTrue(e.conflict)
        self.assertEqual(set(e.table(True)[1]), finalists)
        admin(e, "reopen", value="Redraw final")
        self.assertFalse(e.valid("Final"))


class ScoreEntryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = ChampionsMeeting(MagicMock())
        self.e = event(3)
        self.names = ["Secretariat", "Rick Boogs", "Kin"]
        for u, name in zip(self.e.players, self.names):
            self.e.players[u]["name"] = name
        draw(self.e)
        self.cog.store = MagicMock()
        self.cog.store.active = AsyncMock(return_value=self.e)
        self.cog.store.db.fetchval = AsyncMock(return_value="group:1")
        self.cog.store.db.fetchrow = AsyncMock(return_value=None)

        async def change(e, actor, admin, action, **data):
            e.apply(action, actor, admin, **data)
            return e

        self.cog.store.change = AsyncMock(side_effect=change)
        self.button = next(
            b for b in self.cog.public("group").children if b.label == "Submit Results"
        )

    def interaction(self, user=3):
        response = AsyncMock()
        response.is_done = lambda: response.defer.await_count > 0
        return SimpleNamespace(
            guild_id=11,
            channel_id=22,
            message=SimpleNamespace(id=123),
            user=SimpleNamespace(id=user, bot=False),
            permissions=SimpleNamespace(administrator=False),
            response=response,
            followup=AsyncMock(),
        )

    async def fill(self, form, *values):
        for field, value in zip(form.children, values, strict=True):
            field._value = value
        i = self.interaction()
        await form.on_submit(i)
        return i

    async def test_same_modal_and_duplicate_protection(self):
        slash, button = self.interaction(), self.interaction()
        image = SimpleNamespace(content_type="image/png", url="https://example.org/proof.png")
        await self.cog.submit.callback(self.cog, slash, image)
        await self.button.callback(button)
        for i in (slash, button):
            i.response.defer.assert_not_awaited()
            form = i.response.send_modal.call_args.args[0]
            self.assertEqual(form.title, "CM22 • Round 1 • Group 1")
            self.assertEqual([x.to_component_dict()["label"] for x in form.children], self.names)
            self.assertTrue(
                all(
                    x.required and not x.value and x.style == discord.TextStyle.short
                    for x in form.children
                )
            )
        await self.fill(slash.response.send_modal.call_args.args[0], "7", "5", "0")
        result = self.e.groups["1"]["pending"]
        self.assertEqual(result["points"], {"1": 7, "2": 5, "3": 0})
        self.assertEqual(result["evidence"], image.url)
        self.assertIsNone(self.e.groups["1"]["approved"])
        duplicate = await self.fill(form, "0", "5", "7")
        self.assertIn("awaiting review", duplicate.followup.send.call_args.args[0])
        self.assertIs(self.e.groups["1"]["pending"], result)
        for action in ("pending", "approved"):
            if action == "approved":
                admin(self.e, "approve", group="1")
            i = self.interaction()
            await self.button.callback(i)
            i.response.send_modal.assert_not_awaited()
            self.assertTrue(i.response.send_message.call_args.kwargs["ephemeral"])

    async def test_invalid_scores_and_wrong_group(self):
        for user, key in [(44, "group:1"), (3, "group:99"), (3, None)]:
            i = self.interaction(user)
            self.cog.store.db.fetchval.return_value = key
            await self.button.callback(i)
            i.response.send_modal.assert_not_awaited()
            self.assertTrue(i.response.send_message.call_args.kwargs["ephemeral"])
        i = self.interaction()
        await self.cog.submit.callback(self.cog, i)
        form = i.response.send_modal.call_args.args[0]
        for fields in [
            ("", "5", "7"),
            ("-1", "4", "9"),
            ("1.5", "3", "7"),
            ("7 5", "0", ""),
            ("7", "5", "1"),
            ("8", "4", "0"),
        ]:
            reply = await self.fill(form, *fields)
            sent = reply.followup.send if reply.response.is_done() else reply.response.send_message
            self.assertTrue(sent.call_args.kwargs["ephemeral"])
            self.assertIsNone(self.e.groups["1"]["pending"])

    async def test_final_and_tiebreaker(self):
        admin(self.e, "close")
        for _ in range(3):
            finish(self.e)
            draw(self.e)
        i = self.interaction()
        await self.cog.submit.callback(self.cog, i)
        form = i.response.send_modal.call_args.args[0]
        self.assertIn("Grand Final", form.title)
        await self.fill(form, "9", "9", "2")
        admin(self.e, "approve", group="4")
        draw(self.e)
        for use_button in (False, True):
            i = self.interaction(1)
            if use_button:
                self.cog.store.db.fetchval.return_value = "group:5"
                await self.button.callback(i)
            else:
                await self.cog.submit.callback(self.cog, i)
            i.response.send_modal.assert_not_awaited()
            selector = i.response.send_message.call_args.kwargs["view"].children[0]
            self.assertEqual(len(selector.options), 2)

    async def test_slow_lookup_and_duplicate_names(self):
        self.e.name = "x" * 60
        for p in self.e.players.values():
            p["name"] = "a" * 60

        async def slow(guild):
            await asyncio.sleep(0.01)
            return self.e

        self.cog.store.active.side_effect = slow
        i = self.interaction()
        with patch("bot.commands.cm.cog.MODAL_LOOKUP_SECONDS", 0):
            await self.button.callback(i)
        i.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        button = i.followup.send.call_args.kwargs["view"].children[0]
        self.assertEqual(button.label, "Open scores")
        j = self.interaction()
        await button.callback(j)
        form = j.response.send_modal.call_args.args[0]
        self.assertLessEqual(len(form.title), 45)
        labels = [x.to_component_dict()["label"] for x in form.children]
        self.assertEqual(len(set(labels)), 3)
        self.assertTrue(all(len(name) <= 45 for name in labels))

    async def test_alternate_methods_in_group(self):
        i = self.interaction()
        await self.cog.group.callback(self.cog, i)
        buttons = {b.label: b for b in i.followup.send.call_args.kwargs["view"].children}
        self.assertIn("Race orders", buttons)
        j = self.interaction()
        await buttons["Submit totals or counts"].callback(j)
        await self.fill(j.response.send_modal.call_args.args[0], "counts 2 1 0 / 1 2 0 / 0 0 3")
        self.assertEqual(self.e.groups["1"]["pending"]["points"]["1"], 7)


class DiscordTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_commands_and_dashboard(self):
        cog = ChampionsMeeting(MagicMock())
        self.assertEqual({cmd.name for cmd in cog.cm.commands if cmd.checks}, {"create", "manage"})
        self.assertEqual(len(cog.cm.commands), 13)
        e = event(6)
        i = SimpleNamespace(
            guild_id=e.guild,
            permissions=SimpleNamespace(administrator=True),
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()),
        )

        async def controls():
            await cog.dashboard(i, e)
            view = i.response.send_message.call_args.kwargs["view"]
            return {getattr(item, "label", None) or item.placeholder for item in view.children}

        self.assertTrue(
            {"Participants", "Groups & results", "Refresh", "Prepare draw", "Cancel CM"}
            <= await controls()
        )
        admin(e, "close")
        e.prepare()
        self.assertTrue({"Publish", "Swap two trainers", "Regenerate"} <= await controls())
        for _ in range(3):
            draw(e)
            finish(e, "4 4 4")
        self.assertIn("Arrange heat • select two or three trainers", await controls())
        i.permissions.administrator = False
        await cog.dashboard(i, e)
        self.assertNotIn("view", i.response.send_message.call_args.kwargs)

    async def test_creation_defaults_and_player_rules(self):
        cog = ChampionsMeeting(MagicMock())
        self.assertEqual([p.name for p in cog.create.parameters], ["name", "channel"])
        with patch("services.cm.event.time", return_value=1000):
            e = event(0)
        self.assertEqual(e.deadline, 87400)
        self.assertIn(RULES, registration(e))
        self.assertFalse(e.settings)
        with patch("services.cm.event.time", return_value=e.deadline):
            with self.assertRaises(Invalid):
                e.apply("join", "1", name="Late")
        i = SimpleNamespace(
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock())
        )
        await cog.rules.callback(cog, i)
        self.assertEqual(i.response.send_message.call_args.args, (RULES,))
        self.assertTrue(i.response.send_message.call_args.kwargs["ephemeral"])

    async def test_persistent_and_private_controls(self):
        cog = ChampionsMeeting(MagicMock())
        await cog.cog_load()
        self.assertTrue(all(v.is_persistent() for v in cog.views))
        ids = [b.custom_id for v in cog.views for b in v.children]
        self.assertEqual(len(ids), len(set(ids)))
        e = event(120)
        e.prepare()
        for lines in (board(e), registration(e), draft_lines(e)):
            self.assertTrue(all(len(p) < 2000 for p in pages(lines)))
        i = SimpleNamespace(
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()),
            permissions=SimpleNamespace(administrator=True),
            guild_id=e.guild,
        )
        await cog.dashboard(i, e)
        submit = AsyncMock()
        await race_picker(i, ["A", "B", "C"], 1, submit)
        select = i.response.send_message.call_args.kwargs["view"].children[0]
        self.assertEqual(len(select.options), 6)
        select._values = ["231"]
        await select.callback(i)
        submit.assert_awaited_once_with(i, "races 231")
        cog.cog_unload()

    async def test_threads_notifications_and_fallback(self):
        bot = MagicMock()
        bot.get_channel.return_value = None
        cog = ChampionsMeeting(bot)
        delivery = cog.delivery
        delivery.db = AsyncMock()
        channel = MagicMock(id=42)
        thread = MagicMock(id=88, archived=False)
        thread.send = AsyncMock(return_value=MagicMock(id=555))
        starter = MagicMock(id=88, create_thread=AsyncMock(return_value=thread))
        channel.send = AsyncMock(return_value=starter)
        e = event(3)
        draw(e)
        refs = {}
        await delivery.group(e, refs, channel, "1", e.groups["1"])
        self.assertEqual(refs["group:1"]["thread"], 88)
        self.assertEqual(
            [x.id for x in channel.send.call_args.kwargs["allowed_mentions"].users], [1, 2, 3]
        )
        bot.get_channel.return_value = thread
        thread.edit = AsyncMock()
        thread.fetch_message = AsyncMock(return_value=MagicMock(edit=AsyncMock()))
        admin(e, "cancel", value="Test")
        await delivery.group(e, refs, channel, "1", e.groups["1"])
        thread.edit.assert_awaited_once_with(archived=True)
        e = event(3)
        draw(e)
        bot.get_channel.return_value = None
        bot.fetch_channel = AsyncMock(side_effect=discord.NotFound(MagicMock(), "gone"))
        starter.create_thread.side_effect = discord.Forbidden(MagicMock(), "denied")
        channel.fetch_message = AsyncMock(side_effect=discord.NotFound(MagicMock(), "gone"))
        await delivery.group(e, refs, channel, "1", e.groups["1"])
        self.assertEqual(refs["group:1"]["channel"], 42)


@unittest.skipUnless(
    os.getenv("CM_TEST_DATABASE_URL"), "Set CM_TEST_DATABASE_URL for isolated PostgreSQL"
)
class Storage(unittest.IsolatedAsyncioTestCase):
    async def test_transactions(self):
        db = Database(os.environ["CM_TEST_DATABASE_URL"])
        await db.connect()
        schema = "cmtest_" + uuid4().hex
        try:
            await db.execute(f"CREATE SCHEMA {schema}")
            db.pool.set_connect_args(dsn=db.url, server_settings={"search_path": schema})
            await db.pool.expire_connections()
            await db.execute(CM_SCHEMA)
            await db.execute(CM_SCHEMA)
            s = Store(db)
            e = await s.create(event(0), True)
            for u in "123456":
                e = await s.change(e, u, False, "join", name=u)
            for a in ("close", "draw", "publish"):
                e = await s.change(e, "99", True, a)
            with self.assertRaises(Invalid):
                await s.active(999)
            stale = e
            e = await s.change(
                e,
                "99",
                True,
                "replace",
                group="1",
                old=e.groups["1"]["users"][1],
                user="7",
                name="Replacement",
                value="Trainer unavailable",
            )
            with self.assertRaisesRegex(Invalid, "Stale"):
                await s.change(stale, "1", False, "submit", group="1", value="7 5 0")

            async def submit():
                return await s.change(e, "1", False, "submit", group="1", value="9 3 0")

            results = await asyncio.gather(submit(), submit(), return_exceptions=True)
            self.assertEqual(sum(isinstance(r, Invalid) for r in results), 1, results)
            e = await Store(db).active(11)

            async def approve():
                return await s.change(e, "99", True, "approve", group="1")

            results = await asyncio.gather(approve(), approve(), return_exceptions=True)
            self.assertEqual(sum(isinstance(r, Invalid) for r in results), 1, results)
            self.assertEqual(await db.fetchval("SELECT sum(qualification) FROM cm_standings"), 12)
            e = await s.active(11)
            e = await s.change(e, "99", True, "correct", group="1", value="6 3 3", reason="Audit")
            e = await s.change(e, "99", True, "approve", group="1")
            self.assertEqual(await db.fetchval("SELECT count(*) FROM cm_result_submissions"), 2)
            entrant = e.groups["2"]["users"][0]
            e = await s.change(e, entrant, False, "rooms", group="2", value="002 003")
            e = await s.change(e, entrant, False, "submit", group="2", value="races 123 213 123")
            e = await s.change(e, "99", True, "approve", group="2")
            channel = MagicMock(id=22, guild=SimpleNamespace(id=11))
            channel.send = AsyncMock(return_value=MagicMock(id=111))
            channel.send.return_value.create_thread = AsyncMock(
                side_effect=discord.Forbidden(MagicMock(), "denied")
            )
            bot = MagicMock()
            bot.get_channel.side_effect = lambda n: channel if n == 22 else None
            cog = ChampionsMeeting(bot)
            cog.store = s
            await Delivery(cog).tick()
            e = await s.active(11)
            self.assertEqual(e.draft["stage"], "Q2")
            self.assertEqual(await db.fetchval("SELECT count(*) FROM cm_messages"), 7)
            self.assertEqual(await db.fetchval("SELECT count(*) FROM cm_race_results"), 3)
            with self.assertRaises(Invalid):
                await s.change(event(), "99", True, "publish")
            for _ in range(10):
                if e.stage == "Final":
                    break
                if not e.draft:
                    e = await s.change(e, "99", True, "draw", heat=e.tie.get("remaining", [])[:3])
                e = await s.change(e, "99", True, "publish")
                for k, g in list(e.current().items()):
                    raw = {
                        1: "races " + "123"[: len(g["users"])],
                        3: "counts 2 1 0 1 2 0 0 0 3",
                        5: "15 5 0",
                    }[g["n"]]
                    e = await s.change(e, g["users"][0], False, "submit", group=k, value=raw)
                    e = await s.change(e, "99", True, "approve", group=k)
            e = await s.change(e, "99", True, "complete")
            self.assertEqual((await s.history(11))[0].champion, e.champion)
            self.assertEqual(await s.history(22), [])
            new = await s.create(event(0), True)
            self.assertEqual(new.history[e.champion][0], 1)
            await s.change(new, "99", True, "cancel", value="Test")
        finally:
            await db.execute(f"DROP SCHEMA {schema} CASCADE")
            await db.disconnect()
