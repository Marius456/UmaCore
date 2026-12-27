import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from types import SimpleNamespace
import discord
from bot.commands.cm.cog import ChampionsMeeting
from bot.commands.cm.delivery import Delivery
from bot.commands.cm.render import (
    pages,
    board,
    registration,
    draft_lines,
    coordination,
    round_notice,
)
from bot.commands.cm.views import race_picker
from uuid import UUID, uuid4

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


class Rules(unittest.TestCase):
    def test_round_notices(self):
        e = event(4)
        draw(e)
        self.assertIsNone(round_notice(e))
        finish(e)
        text, view = round_notice(e)
        self.assertEqual(view, "manage_round")
        self.assertNotIn("<@99>", text)
        for expected in ("1/1", "3/3", "Registration open", "2 more trainers"):
            self.assertIn(expected, text)
        self.assertNotIn("Round 1 Complete", text)
        e.apply("join", "5", name="Late")
        self.assertIn("1 more trainer to form", round_notice(e)[0])
        self.assertIn("assign fillers automatically", round_notice(e)[0])
        e.apply("join", "6", name="Sixth")
        self.assertIsNone(round_notice(e))
        admin(e, "override", group="2", value="7 5 0", reason="Verified")
        self.assertIn("Close registration", round_notice(e)[0])
        admin(e, "close")
        admin(e, "draw")
        text, view = round_notice(e)
        self.assertEqual(view, "auto_round")
        for expected in ("Round 1 Complete", "2/2", "6/6", "Round 2 matchmaking prepared"):
            self.assertIn(expected, text)
        admin(e, "publish")
        self.assertIsNone(round_notice(e))

    def test_group_result_ranks_and_correction(self):
        e = event(3)
        draw(e)
        for u, name in zip(e.groups["1"]["users"], ("Secretariat", "Mariartis", "Dragon")):
            e.players[u]["name"] = name
        e.apply("rooms", "1", group="1", value="zzzz aaaa qqqq")
        e.apply("submit", "1", group="1", value="9 1 2")
        self.assertIn("9 points", coordination(e, "1"))
        self.assertIn("Dragon — **2 points**", coordination(e, "1", review=True))
        card = coordination(e, "1")
        self.assertEqual(
            card.splitlines()[2:],
            [
                "**#1** · Secretariat — **9 points**",
                "**#2** · Dragon — **2 points**",
                "**#3** · Mariartis — **1 point**",
            ],
        )
        for hidden in ("9 1 2", "zzzz", "Room 1", "Decide who"):
            self.assertNotIn(hidden, card)
        admin(e, "correct", group="1", value="6 3 3", reason="Review")
        self.assertIn("9 points", coordination(e, "1"))
        self.assertNotIn("6 points", coordination(e, "1"))
        self.assertIn("6 points", coordination(e, "1", review=True))
        admin(e, "approve", group="1")
        card = coordination(e, "1")
        self.assertEqual(card.count("**#2**"), 2)
        self.assertIn("**#2** · Dragon — **3 points**", card)

    def test_detailed_results_and_tiebreak_finish(self):
        e = event(3)
        admin(e, "close")
        finish(e, "counts 2 1 0 / 1 2 0 / 0 0 3")
        self.assertIn("**#3** · Trainer 3 — **0 points**", coordination(e, "1"))
        self.assertIn("1st × 2, 2nd × 1, 3rd × 0", coordination(e, "1"))
        for _ in range(2):
            draw(e)
            finish(e)
        draw(e)
        finish(e, "races 123 213 123 213 312")
        self.assertIn("1st / 2nd / 1st / 2nd / 2nd", coordination(e, "4"))
        admin(e, "correct", group="4", value="9 9 2", reason="Review")
        admin(e, "approve", group="4")
        draw(e)
        finish(e, "races 213")
        card = coordination(e, "5")
        self.assertIn("**#1** · Trainer 2", card)
        self.assertNotIn("points", card)

    def test_restart_pause_and_corrections(self):
        from dataclasses import asdict

        with patch("services.cm.event.time", return_value=1000):
            e = event(6)
            draw(e)
            finish(e)
            self.assertFalse(e.advance_at)
            admin(e, "close")
            admin(e, "draw")
            self.assertEqual(e.advance_at, 1300)
            with self.assertRaises(Invalid):
                admin(e, "publish", automatic=True)
            with self.assertRaises(Invalid):
                e.apply("pause", "1")
            admin(e, "pause")
            self.assertFalse(e.advance_at)
            self.assertEqual(round_notice(e)[1], "paused_round")
        with patch("services.cm.event.time", return_value=1700):
            e = Event(**asdict(e))
            self.assertTrue(e.paused)
            with self.assertRaises(Invalid):
                admin(e, "publish", automatic=True)
            admin(e, "resume")
            self.assertEqual(e.advance_at, 2000)
            admin(e, "correct", group="1", value="7 5 0", reason="Fix")
            self.assertFalse(e.advance_at)
            self.assertFalse(e.draft)
            admin(e, "approve", group="1")
            admin(e, "draw")
        with patch("services.cm.event.time", return_value=2001):
            admin(e, "publish", automatic=True)
            self.assertEqual(e.stage, "Q2")
            self.assertFalse(e.advance_at)
            with self.assertRaises(Invalid):
                admin(e, "publish", automatic=True)

    def test_partial_final_guards_and_totals_only(self):
        e = event(3)
        admin(e, "close")
        for _ in range(3):
            finish(e)
            draw(e)
        for user, order in [("4", "123"), ("1", "112")]:
            with self.assertRaises(Invalid):
                e.apply("submit", user, group="4", race=1, value="races " + order)
        e.apply("submit", "1", group="4", race=1, value="races 123")
        self.assertIn("1/5 races saved", coordination(e, "4"))
        self.assertIn("10/14", " ".join(board(e)))
        self.assertEqual(e.table(True)[0]["3"], [0, None, None, None, None])
        with self.assertRaises(Invalid):
            e.apply("submit", "2", group="4", race=1, value="races 312")
        with self.assertRaises(Invalid):
            finish(e, "7 7 6")
        with self.assertRaises(Invalid):
            e.apply("undo_race", "1", group="4", value="wrong order")
        admin(e, "undo_race", group="4", value="wrong order")
        self.assertEqual(sum(e.table(True)[1].values()), 0)
        finish(e, "7 7 6")
        draw(e)
        lines = " ".join(board(e, section="final"))
        self.assertIn("Totals only", lines)
        self.assertNotIn("R1 R2", lines)
        self.assertIn("Tiebreaker • Group", lines)

    def test_automatic_championship_and_correction(self):
        e = event(3)
        admin(e, "close")
        for _ in range(3):
            finish(e)
            admin(e, "draw")
            with patch("services.cm.event.time", return_value=e.advance_at):
                admin(e, "publish", automatic=True)
        finish(e, "9 9 2")
        admin(e, "draw")
        self.assertEqual(e.draft["fillers"], ["3"])
        with patch("services.cm.event.time", return_value=e.advance_at):
            admin(e, "publish", automatic=True)
        with self.assertRaises(Invalid):
            finish(e, "races 21")
        e.apply("rooms", "3", group="5", value="00077")
        e.apply("submit", "3", group="5", value="races 321")
        self.assertEqual(e.selected(True), ["2"])
        self.assertEqual(e.table(True)[1], {"1": 9, "2": 9, "3": 2})
        self.assertEqual(e.next_action(), "complete")
        admin(e, "correct", group="5", value="races 312", reason="Wrong order")
        self.assertFalse(e.advance_at)
        admin(e, "approve", group="5")
        self.assertEqual(e.selected(True), ["1"])
        with patch("services.cm.event.time", return_value=e.advance_at):
            admin(e, "complete", automatic=True)
        self.assertEqual(e.champion, "1")
        self.assertFalse(e.advance_at)
        self.assertIn("Champion · <@1>", " ".join(board(e, summary=True)))

    def test_qualification_filler_wins_do_not_advance(self):
        e = event(4)
        admin(e, "close")
        for _ in range(2):
            finish(e, "4 4 4")
            draw(e)
        for k, g in list(e.current().items()):
            e.apply("submit", g["users"][0], group=k, value="0 9 3" if g["fillers"] else "7 5 0")
        standings = e.table()
        contenders = e.tie["remaining"][:]
        self.assertEqual(len(contenders), 2)
        admin(e, "draw")
        filler = e.draft["fillers"][0]
        self.assertNotIn(filler, contenders)
        with patch("services.cm.event.time", return_value=e.advance_at):
            admin(e, "publish", automatic=True)
        k = next(iter(e.current()))
        e.apply("submit", filler, group=k, value="races 321")
        self.assertEqual(e.table(), standings)
        self.assertEqual(e.decisions["Q"]["winners"], [contenders[1]])
        self.assertNotIn(contenders[0], e.selected(False))
        admin(e, "draw")
        self.assertEqual(e.draft["stage"], "Final")
        self.assertTrue(e.advance_at)

    def test_qualification_tie_filler_and_manual_heat(self):
        e = event(6)
        admin(e, "close")
        for n in range(3):
            if n:
                draw(e)
            finish(e, "4 4 4")
        self.assertFalse(e.advance_at)
        self.assertIsNone(e.next_action())
        admin(e, "draw", heat=["1", "2", "3"])
        self.assertFalse(e.advance_at)
        admin(e, "publish")
        finish(e, "races 123")
        self.assertEqual(len(e.tie["remaining"]), 5)
        with self.assertRaises(Invalid):
            score("ab", 1, "races 12")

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
        admin(e, "correct", group="2", value="6 3 3", reason="Fix")
        admin(e, "approve", group="2")
        self.assertEqual(sum(e.table()[1].values()), 24)
        self.assertEqual(e.table()[1]["4"], 6)
        admin(e, "close")
        draw(e)
        with self.assertRaises(Invalid):
            e.apply("join", "7", name="X")

    def test_filler_rounds_and_completion(self):
        for size in (4, 5, 7, 8, 10, 11, 13, 14, 16, 17):
            with self.subTest(size=size):
                e = event(size)
                admin(e, "close")
                for stage in ("Q1", "Q2", "Q3"):
                    if stage != "Q1":
                        admin(e, "draw")
                        self.assertIn("Filler", " ".join(draft_lines(e)))
                        self.assertEqual(e.draft["mode"], "exact" if size <= 15 else "best effort")
                        admin(e, "publish")
                    self.assertEqual(e.stage, stage)
                    scoring, fillers = [], []
                    for k, g in reversed(list(e.current().items())):
                        self.assertEqual(len(set(g["users"])), 3)
                        fillers.extend(g["fillers"])
                        scoring.extend(u for u in g["users"] if u not in g["fillers"])
                        if g["fillers"]:
                            self.assertIn("Filler", coordination(e, k))
                            e.apply("rooms", g["fillers"][0], group=k, value="0001")
                        e.apply("submit", g["users"][-1], group=k, value="races 312 312 312")
                        if g["fillers"]:
                            for u in g["fillers"]:
                                self.assertIsNone(e.table()[0][u][int(stage[-1]) - 1])
                    self.assertCountEqual(scoring, e.active)
                    self.assertEqual(len(fillers), (-size) % 3)
                    self.assertEqual(len(fillers), len(set(fillers)))
                self.assertEqual(sum(e.table()[1].values()), 3 * (12 * (size // 3) + 3))
                while e.tie:
                    e.prepare(e.tie["remaining"][:3])
                    admin(e, "publish")
                    self.assertEqual(len(next(iter(e.current().values()))["users"]), 3)
                    finish(e, "races " + "123"[: len(next(iter(e.current().values()))["users"])])
                draw(e)
                self.assertFalse(next(iter(e.current().values()))["fillers"])
                finish(e, "races 123 123 123 123 123")
                admin(e, "complete")
                stats = statistics([e])
                self.assertEqual(
                    sum(s["fillers"] for s in stats.values()),
                    3 * ((-size) % 3)
                    + sum(len(g["fillers"]) for g in e.valid().values() if g["n"] == 1),
                )
                self.assertEqual(sum(s["wins"] for s in stats.values()), 9 * (size // 3) + 5)
                for u, record in stats.items():
                    self.assertEqual(record["known"], 14 if u in e.table(True)[1] else 9)
                self.assertIn(
                    f"{9 * ((size + 2) // 3) + 5}/{9 * ((size + 2) // 3) + 5}", " ".join(board(e))
                )

    def test_fillers_seeds_rotation_and_swaps(self):
        e = event(7)
        e.history = {str(i): [i, 0] for i in range(1, 8)}
        draw(e)
        finish(e)
        old = e.table()[1]
        admin(e, "close")
        extra = e.groups["3"]
        self.assertEqual(extra["users"][0], "4")
        self.assertIn("1", extra["fillers"])
        self.assertEqual(e.table()[1], old)
        self.assertEqual(max(e.opponents().values()), 1)
        e.apply("submit", extra["fillers"][0], group="3", value="7 5 0")
        admin(e, "correct", group="3", value="0 3 9", reason="Fix")
        admin(e, "approve", group="3")
        self.assertEqual(e.table()[1], old)
        admin(e, "draw")
        a = e.draft["fillers"][0]
        b = e.draft["groups"][-1][0]
        admin(e, "swap", pair=[a, b])
        self.assertIn(b, e.draft["fillers"])
        admin(e, "publish")
        self.assertIn(b, list(e.current().values())[-1]["fillers"])
        points = dict.fromkeys("1234567", 0)
        groups, _ = swiss(points, {}, {"1": 1, "2": 1}, {"3": 1}, {"4": 1})
        self.assertTrue(set(groups[-1][1:]).isdisjoint("124"))
        self.assertNotEqual(groups[-1][0], "3")
        self.assertEqual(groups, swiss(points, {}, {"1": 1, "2": 1}, {"3": 1}, {"4": 1})[0])

    def test_seeded_newcomers_and_filler_balance(self):
        e = event(11)
        e.history = {str(i): [i, 0] for i in range(1, 10)}
        admin(e, "close")
        self.assertTrue(
            all(sum(u not in e.history for u in g["users"]) <= 1 for g in e.current().values())
        )
        e = event(10)
        e.history = {str(i): [i, 0] for i in range(1, 11)}
        admin(e, "close")
        g = e.groups["4"]
        self.assertLessEqual(abs(sum(map(int, g["users"])) - 16.5), 1)
        self.assertTrue(set(g["fillers"]).intersection({"1", "2", "3"}))

    def test_closing_registration_is_permanent(self):
        for size in (4, 5, 6):
            e = event(size)
            draw(e)
            self.assertFalse(e.registration_locked)
            admin(e, "close")
            self.assertTrue(e.registration_locked)
            self.assertFalse(e.opened)
            for action in ("open", "join", "add", "replace", "rename"):
                with self.assertRaises(Invalid):
                    admin(e, action, user="80", name="Late", old="3", group="1", value="Test")
            self.assertEqual(len(e.active), size)
            self.assertEqual(len(e.current()), 2)
            finish(e)
            self.assertTrue(e.ready())
        e = event(3)
        with self.assertRaises(Invalid):
            admin(e, "rename", user="1", value="Nickname")
        for name in ("", "  ", "First\nLast", "x" * 61):
            with self.assertRaises(Invalid):
                e.apply("join", "4", name=name)

    def test_filler_reassignment_and_protection(self):
        with self.assertRaises(Invalid):
            admin(event(2), "close")
        e = event(5)
        e.past_fillers = {"1": 1}
        admin(e, "close")
        g = e.groups["2"]
        self.assertEqual(g["fillers"], ["2"])
        e.apply("rooms", "2", group="2", value="0007")
        args = dict(group="2", old="2", user="1", value="Unavailable")
        with self.assertRaises(Invalid):
            e.apply("refill", "2", **args)
        with self.assertRaises(Invalid):
            admin(e, "refill", **dict(args, user=g["users"][0]))
        admin(e, "refill", **args)
        self.assertFalse(g["rooms"])
        self.assertEqual(g["fillers"], ["1"])
        with self.assertRaises(Invalid):
            e.apply("submit", "2", group="2", value="9 3 0")
        e.apply("submit", "1", group="2", value="9 3 0")
        with self.assertRaises(Invalid):
            admin(e, "refill", group="2", old="1", user="2", value="Late")
        with self.assertRaises(Invalid):
            admin(e, "replace", group="1", old="1", user="7", name="New", value="Late")

    def test_full_tournament(self):
        e = event()
        admin(e, "close")
        for stage in ("Q1", "Q2", "Q3"):
            if stage != "Q1":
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
        for round_index in range(3):
            if round_index:
                draw(e)
            finish(e, "4 4 4")
        self.assertTrue(e.tie)
        self.assertIn("Choose the next tiebreaker heat", round_notice(e)[0])
        while e.tie:
            e.prepare(e.tie["remaining"][:3])
            admin(e, "publish")
            finish(e, "races 123")
        self.assertEqual(set(e.table()[1].values()), {12})
        draw(e)
        finish(e, "9 9 2")
        self.assertTrue(e.tie)
        draw(e)
        finish(e, "races 213")
        admin(e, "complete")
        self.assertEqual(e.champion, e.decisions["F"]["tied"][1])
        self.assertIsNone(round_notice(e))

    def test_automatic_round_one_and_late_groups(self):
        for size in (0, 1, 2, 3, 4, 5, 6, 12):
            with self.subTest(size=size):
                e = event(size)
                self.assertFalse(e.groups)
                with self.assertRaises(Invalid):
                    admin(e, "start_q1")
                e.deadline = 1
                admin(e, "start_q1")
                self.assertEqual(len(e.groups), size // 3)
                self.assertEqual(len(e.waiting()), size % 3)
                self.assertTrue(e.opened)
                self.assertIn("Late registration", registration(e)[0])
                with self.assertRaises(Invalid):
                    admin(e, "start_q1")
                for uid in range(size + 1, size + 8):
                    e.apply("join", str(uid), name=str(uid))
                    self.assertEqual(len(e.groups), uid // 3)
                    self.assertEqual(len(e.waiting()), uid % 3)
                    self.assertEqual(
                        len({u for g in e.current().values() for u in g["users"]}), 3 * (uid // 3)
                    )

    def test_late_join_keeps_finished_groups_and_blocks_round_two(self):
        e = event(4)
        e.deadline = 1
        e.apply("join", "5", name="Fifth")
        self.assertEqual(set(e.waiting()), {"4", "5"})
        finish(e)
        result = e.groups["1"]["approved"]
        e.apply("join", "6", name="Sixth")
        self.assertIs(e.groups["1"]["approved"], result)
        self.assertEqual(set(e.groups["2"]["users"]), {"4", "5", "6"})
        self.assertIn("Round 1 Group 2", " ".join(registration(e)))
        admin(e, "override", group="2", value="7 5 0", reason="Verified")
        self.assertFalse(e.ready())
        with self.assertRaises(Invalid):
            admin(e, "draw")
        admin(e, "close")
        self.assertTrue(e.ready())
        admin(e, "draw")
        self.assertEqual(e.stage, "Q1")
        self.assertEqual(e.draft["stage"], "Q2")
        with self.assertRaises(Invalid):
            admin(e, "open")
        self.assertEqual(e.draft["stage"], "Q2")

    def test_deadlines_and_rejections(self):
        e = event(3)
        e.deadline = 1
        admin(e, "close")
        with self.assertRaises(Invalid):
            e.apply("join", "4", name="Late")
        e.apply("submit", "1", group="1", value="7 5 0")
        # Simulate a submission awaiting review from an older deployment.
        g = e.groups["1"]
        g["pending"], g["approved"] = g["approved"], None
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
        for round_index in range(3):
            if round_index:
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

    def entrant(self, uid):
        i = self.interaction(uid)
        i.user = MagicMock(spec=discord.Member)
        i.user.id = uid
        i.user.guild.id = 11
        i.user.bot = False
        i.user.display_name = "Discord alias"
        return i

    async def test_server_trainer_name_or_private_registration(self):
        self.cog.store.db.fetchval.return_value = "registration:0"
        with (
            patch("bot.commands.cm.cog.UserLink.get_by_discord_id", new_callable=AsyncMock) as link,
            patch("bot.commands.cm.cog.Member.get_by_id", new_callable=AsyncMock) as member,
            patch("bot.commands.cm.cog.Club.get_by_id", new_callable=AsyncMock) as club,
        ):
            link.return_value = SimpleNamespace(member_id=10)
            member.return_value = SimpleNamespace(member_id=10, trainer_name="In Game", club_id=9)
            club.return_value = MagicMock()
            club.return_value.belongs_to_guild.return_value = True
            i = self.entrant(4)
            await self.cog.join.callback(self.cog, i)
            i.response.send_modal.assert_not_called()
            self.assertEqual(self.e.players["4"]["name"], "In Game")
            self.assertEqual(self.e.players["4"]["member"], "10")
            club.return_value.belongs_to_guild.return_value = False
            j = self.entrant(5)
            await self.cog.public("registration").children[0].callback(j)
            form = j.response.send_modal.call_args.args[0]
            self.assertNotIn("5", self.e.players)
            self.assertEqual(len(form.children), 1)
            form.children[0]._value = "  Trainer Five "
            await form.on_submit(self.entrant(5))
            self.assertEqual(self.e.players["5"]["name"], "Trainer Five")
            self.assertIsNone(self.e.players["5"]["member"])
            link.return_value = None
            k = self.entrant(6)
            await self.cog.join.callback(self.cog, k)
            pending = k.response.send_modal.call_args.args[0]
            pending.children[0]._value = "Late"
            admin(self.e, "close")
            await pending.on_submit(self.entrant(6))
            self.assertNotIn("6", self.e.players)

    async def test_locked_roster_controls(self):
        e = event(4)
        admin(e, "close")
        i = self.interaction()
        await self.cog.roster(i, e)
        msg = i.response.send_message.call_args
        self.assertIn("permanently locked", msg.args[0])
        self.assertNotIn("view", msg.kwargs)
        buttons = self.cog.public("locked_registration").children
        self.assertEqual([x.label for x in buttons], ["My Status", "View Rules"])
        self.cog.store.active.return_value = e
        self.cog.store.db.fetchval.return_value = "registration:0"
        j = self.interaction()
        await buttons[1].callback(j)
        self.assertEqual(j.followup.send.call_args.args[0], RULES)

    async def test_filler_assignment_picker(self):
        e = event(4)
        admin(e, "close")
        self.cog.store.active.return_value = e
        self.cog.store.db.fetchval.return_value = "group:2"
        for op in ("submit", "rooms", "group"):
            i = self.interaction(1)
            await self.cog.open(i, op)
            msg = i.response.send_message if op == "submit" else i.followup.send
            choices = msg.call_args.kwargs["view"].children
            self.assertEqual([x.label for x in choices], ["Group 1 · Scoring", "Group 2 · Filler"])
            j = self.interaction(1)
            await choices[1].callback(j)
            if op == "submit":
                form = j.response.send_modal.call_args.args[0]
                self.assertIn("Filler", form.children[1].to_component_dict()["label"])
            else:
                self.assertIn("Group 2", j.response.send_message.call_args.args[0])
        i = self.interaction(1)
        await self.button.callback(i)
        self.assertIn("Group 2", i.response.send_modal.call_args.args[0].title)

    async def test_same_modal_and_duplicate_protection(self):
        slash, button = self.interaction(), self.interaction()
        self.assertEqual(self.cog.submit.parameters, [])
        self.assertEqual(self.cog.group.parameters, [])
        await self.cog.submit.callback(self.cog, slash)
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
        result = self.e.groups["1"]["approved"]
        self.assertEqual(result["points"], {"1": 7, "2": 5, "3": 0})
        self.assertNotIn("evidence", result)
        self.assertIsNone(self.e.groups["1"]["pending"])
        duplicate = await self.fill(form, "0", "5", "7")
        self.assertIn("Check current result status", duplicate.followup.send.call_args.args[0])
        self.assertIs(self.e.groups["1"]["approved"], result)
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
        message = i.response.send_message.call_args
        for race, order in enumerate(("132", "132", "213", "213", "213"), 1):
            self.assertIn(f"Grand Final · Race {race} of 5", message.args[0])
            selector = message.kwargs["view"].children[0]
            self.assertEqual(len(selector.options), 6)
            selector._values = [order]
            j = self.interaction()
            await selector.callback(j)
            message = j.followup.send.call_args
            self.assertEqual(sum(self.e.table(True)[1].values()), race * 4)
            if race < 5:
                self.assertFalse(self.e.advance_at)
                self.assertFalse(self.e.ready())
            if race == 2:
                self.cog.store.db.fetchval.return_value = "group:4"
                i = self.interaction(1)
                await self.button.callback(i)
                message = i.response.send_message.call_args
        self.assertEqual(self.e.table(True)[0]["1"], [3, 3, 1, 1, 1])
        self.assertIn("complete", message.args[0])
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
            self.assertEqual(len(selector.options), 6)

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
        self.assertEqual(self.e.groups["1"]["approved"]["points"]["1"], 7)


class DiscordTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_board_follows_group_publication(self):
        e = event(6)
        admin(e, "close")
        cog = ChampionsMeeting(MagicMock())
        worker = cog.delivery
        worker.db = AsyncMock()
        channel = MagicMock(id=22)
        first = MagicMock(id=71, edit=AsyncMock())
        second = MagicMock(id=72, edit=AsyncMock())
        channel.send = AsyncMock(side_effect=[first, second])
        channel.get_partial_message.side_effect = {71: first, 72: second}.__getitem__
        channel.fetch_message = AsyncMock(side_effect={71: first, 72: second}.__getitem__)
        refs = {}
        finish(e)
        admin(e, "draw")
        await worker.panel_pages(e, refs, channel, "board", board(e))
        admin(e, "publish")
        await worker.panel_pages(e, refs, channel, "board", board(e))
        self.assertEqual(channel.send.await_count, 2)
        self.assertIn("Qualification Round 2", channel.send.call_args.args[0])
        self.assertIn("Standings snapshot", first.edit.call_args.kwargs["content"])
        self.assertNotIn("⏱", first.edit.call_args.kwargs["content"])
        self.assertIsNone(first.edit.call_args.kwargs["view"])
        self.assertEqual(channel.send.call_args.kwargs["allowed_mentions"].users, [])
        k, g = next(iter(e.current().items()))
        e.apply("submit", g["users"][0], group=k, value="7 5 0")
        await worker.panel_pages(e, refs, channel, "board", board(e))
        self.assertIn("Groups 1/2", second.edit.call_args.kwargs["content"])
        self.assertTrue(second.edit.call_args.kwargs["view"].is_persistent())
        await worker.panel_pages(e, refs, channel, "board", board(e))
        self.assertEqual(channel.send.await_count, 2)
        first.edit.assert_awaited_once()

    async def test_round_notice_delivery_and_controls(self):
        cog = ChampionsMeeting(MagicMock())
        delivery = cog.delivery
        delivery.db = cog.store.db = AsyncMock()
        e = event(3)
        draw(e)
        finish(e)
        cog.store.active = AsyncMock(return_value=e)
        cog.store.db.fetchval.return_value = "ready:1"
        channel = MagicMock(id=22)
        message = MagicMock(id=456, edit=AsyncMock())
        channel.send = AsyncMock(return_value=message)
        channel.fetch_message = AsyncMock(return_value=message)
        channel.get_partial_message.return_value = message
        refs = {}
        await delivery.round_update(e, refs, channel)
        kwargs = channel.send.call_args.kwargs
        self.assertEqual(kwargs["allowed_mentions"].users, [])
        manage = kwargs["view"].children[0]
        self.assertEqual(manage.label, "Manage Tournament")
        i = SimpleNamespace(
            guild_id=11,
            channel_id=22,
            message=message,
            user=SimpleNamespace(id=99),
            permissions=SimpleNamespace(administrator=True),
            response=AsyncMock(),
            followup=AsyncMock(),
        )
        i.response.is_done = lambda: True
        await manage.callback(i)
        self.assertIn(
            "Participants", [b.label for b in i.followup.send.call_args.kwargs["view"].children]
        )
        admin(e, "close")
        admin(e, "draw")
        await delivery.round_update(e, refs, channel)
        channel.send.assert_awaited_once()
        edit = message.edit.call_args.kwargs
        self.assertEqual(edit["allowed_mentions"].users, [])
        self.assertTrue(edit["view"].is_persistent())
        standings, pause, start = edit["view"].children
        self.assertEqual([pause.label, start.label], ["Pause Progression", "Start Now"])
        self.assertIn(f"<t:{e.advance_at}:R>", edit["content"])
        i.permissions.administrator = False
        for button in (pause, start):
            await button.callback(i)
            self.assertIn("Administrator permission required", i.followup.send.call_args.args[0])
        await standings.callback(i)
        self.assertTrue(i.followup.send.call_args.kwargs["ephemeral"])
        self.assertIn("Qualification • R1", i.followup.send.call_args.args[0])
        message.author.id = cog.bot.user.id
        message.content = edit["content"]
        message.delete = AsyncMock()
        admin(e, "publish")
        await delivery.round_update(e, refs, channel)
        message.delete.assert_awaited_once()
        await delivery.round_update(e, refs, channel)
        message.delete.assert_awaited_once()
        await pause.callback(i)
        self.assertIn("notice has changed", i.followup.send.call_args.args[0])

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
        e.prepare()
        self.assertTrue({"Publish", "Swap two trainers", "Regenerate"} <= await controls())
        admin(e, "close")
        for round_index in range(3):
            if round_index:
                draw(e)
            finish(e, "4 4 4")
        self.assertIn("Arrange heat • select three trainers", await controls())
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
            e.apply("join", "1", name="Late")
            self.assertEqual(e.stage, "Q1")
            self.assertEqual(len(e.waiting()), 1)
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

    async def test_thread_card_and_existing_starter_recovery(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                bot = MagicMock()
                worker = ChampionsMeeting(bot).delivery
                worker.db = AsyncMock()
                e = event(3)
                draw(e)
                card = MagicMock(id=99, edit=AsyncMock())
                thread = MagicMock(
                    id=88,
                    archived=False,
                    send=AsyncMock(return_value=card),
                    fetch_message=AsyncMock(return_value=card),
                    edit=AsyncMock(),
                )
                starter = MagicMock(
                    id=88, create_thread=AsyncMock(return_value=thread), edit=AsyncMock()
                )
                channel = MagicMock(
                    id=42,
                    send=AsyncMock(return_value=starter),
                    fetch_message=AsyncMock(return_value=starter),
                )
                refs = {}
                bot.get_channel.return_value = thread if existing else None
                if existing:
                    refs["group:1"] = dict(
                        channel=42, message=88, thread=88, content="group|old card"
                    )
                await worker.group(e, refs, channel, "1", e.groups["1"])
                if existing:
                    channel.send.assert_not_awaited()
                    self.assertIn("Opening thread", starter.edit.call_args.kwargs["content"])
                    self.assertIsNone(starter.edit.call_args.kwargs["view"])
                else:
                    channel.send.assert_awaited_once()
                    self.assertIn("Opening thread", channel.send.call_args.args[0])
                    self.assertIsNone(channel.send.call_args.kwargs["view"])
                thread.send.assert_awaited_once()
                self.assertEqual(refs["group:1"]["channel"], thread.id)
                self.assertEqual(refs["group:1"]["thread"], thread.id)
                self.assertTrue(thread.send.call_args.kwargs["view"].is_persistent())
                self.assertEqual(thread.send.call_args.kwargs["allowed_mentions"].users, [])
                bot.get_channel.return_value = thread
                finish(e)
                await worker.group(e, refs, channel, "1", e.groups["1"])
                self.assertIn("Group results", card.edit.call_args.kwargs["content"])
                self.assertIsNone(card.edit.call_args.kwargs["view"])
                thread.send.assert_awaited_once()
                admin(e, "cancel", value="Test")
                await worker.group(e, refs, channel, "1", e.groups["1"])
                thread.edit.assert_awaited_once_with(archived=True)

    async def test_only_one_card_without_threads(self):
        bot = MagicMock()
        bot.get_channel.return_value = None
        worker = ChampionsMeeting(bot).delivery
        worker.db = AsyncMock()
        e = event(3)
        draw(e)
        refs = {}
        card = MagicMock(
            id=81,
            edit=AsyncMock(),
            create_thread=AsyncMock(side_effect=discord.Forbidden(MagicMock(), "denied")),
        )
        channel = MagicMock(
            id=42,
            send=AsyncMock(return_value=card),
            fetch_message=AsyncMock(return_value=card),
        )
        await worker.group(e, refs, channel, "1", e.groups["1"])
        self.assertEqual(
            [u.id for u in channel.send.call_args.kwargs["allowed_mentions"].users], [1, 2, 3]
        )
        self.assertTrue(card.edit.call_args.kwargs["view"].is_persistent())
        worker.check = False
        await worker.group(e, refs, channel, "1", e.groups["1"])
        channel.send.assert_awaited_once()
        self.assertEqual(set(refs), {"group:1"})
        self.assertEqual(refs["group:1"]["channel"], channel.id)
        self.assertEqual(card.edit.call_args.kwargs["allowed_mentions"].users, [])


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
            await db.execute("""ALTER TABLE cm_group_members DROP CONSTRAINT cm_filler_stage,
                ADD CHECK (NOT is_filler OR stage IN ('Q1','Q2','Q3'))""")
            await db.execute(CM_SCHEMA)
            await db.execute(CM_SCHEMA)
            s = Store(db)
            e = await s.create(event(0), True)
            for u in "123456":
                e = await s.change(e, u, False, "join", name=u)
            e = await s.change(e, "99", True, "close")
            with self.assertRaises(Invalid):
                await s.active(999)
            # Restore the previous primary key on populated rows and upgrade in place.
            await db.execute("""
                ALTER TABLE cm_group_members DROP COLUMN is_filler;
                ALTER TABLE cm_group_members ADD PRIMARY KEY(event,stage,uid);
            """)
            await db.execute(CM_SCHEMA)
            self.assertEqual(
                await db.fetchval(
                    "SELECT count(*) FROM cm_group_members WHERE event=$1 AND NOT is_filler",
                    UUID(e.id),
                ),
                6,
            )
            stale = e
            with self.assertRaises(Invalid):
                await s.change(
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
            e = await s.change(e, "1", False, "rooms", group="1", value="0002")
            with self.assertRaisesRegex(Invalid, "Stale"):
                await s.change(stale, "1", False, "submit", group="1", value="7 5 0")

            async def submit():
                return await s.change(e, "1", False, "submit", group="1", value="9 3 0")

            results = await asyncio.gather(submit(), submit(), return_exceptions=True)
            self.assertEqual(sum(isinstance(r, Invalid) for r in results), 1, results)
            e = await Store(db).active(11)

            self.assertEqual(
                await db.fetchval(
                    "SELECT count(*) FROM cm_result_submissions WHERE status='approved' AND reviewer IS NULL"
                ),
                1,
            )
            self.assertEqual(await db.fetchval("SELECT sum(qualification) FROM cm_standings"), 12)
            e = await s.active(11)
            e = await s.change(e, "99", True, "correct", group="1", value="6 3 3", reason="Audit")

            async def approve():
                return await s.change(e, "99", True, "approve", group="1")

            results = await asyncio.gather(approve(), approve(), return_exceptions=True)
            self.assertEqual(sum(isinstance(r, Invalid) for r in results), 1, results)
            e = await s.active(11)
            self.assertEqual(await db.fetchval("SELECT count(*) FROM cm_result_submissions"), 2)
            entrant = e.groups["2"]["users"][0]
            e = await s.change(e, entrant, False, "rooms", group="2", value="002 003")
            e = await s.change(e, entrant, False, "submit", group="2", value="races 123 213 123")
            channel = MagicMock(id=22, guild=SimpleNamespace(id=11))
            channel.send = AsyncMock(return_value=MagicMock(id=111, edit=AsyncMock()))
            channel.fetch_message = AsyncMock(return_value=channel.send.return_value)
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
            self.assertEqual(await db.fetchval("SELECT count(*) FROM cm_messages"), 5)
            self.assertEqual(await db.fetchval("SELECT count(*) FROM cm_race_results"), 3)
            with self.assertRaises(Invalid):
                await s.change(event(), "99", True, "publish")
            channel.send.return_value.edit = AsyncMock()
            channel.get_partial_message.return_value = channel.send.return_value
            channel.fetch_message = AsyncMock(return_value=channel.send.return_value)
            channel.get_partial_message.return_value = channel.send.return_value

            async def expire(state):
                self.assertGreater(state.advance_at, 0)
                await db.execute(
                    """UPDATE cm_tournaments SET snapshot=jsonb_set(snapshot,'{advance_at}','1')
                    WHERE id=$1""",
                    UUID(state.id),
                )
                worker = Delivery(cog)
                worker.check = False
                await worker.tick()

            # An idle worker must pick up a due countdown with an empty delivery queue.
            e = await s.change(e, "99", True, "pause")
            await Delivery(cog).tick()
            e = await Store(db).active(11)
            self.assertTrue(e.paused)
            self.assertFalse(e.advance_at)
            e = await s.change(e, "99", True, "resume")
            await Delivery(cog).tick()
            self.assertEqual(await db.fetchval("SELECT count(*) FROM cm_delivery_queue"), 0)
            for stage in ("Q2", "Q3", "Final", "TB1"):
                await expire(e)
                e = await s.active(11)
                if e.stage.startswith("TB") and e.tie["origin"] == "Q3":
                    g = next(iter(e.current().values()))
                    e = await s.change(
                        e,
                        g["users"][0],
                        False,
                        "submit",
                        group=next(iter(e.current())),
                        value="races 123",
                    )
                    await Delivery(cog).tick()
                    await expire(await s.active(11))
                    e = await s.active(11)
                if stage == "TB1":
                    self.assertTrue(e.stage.startswith("TB"))
                    self.assertEqual(e.tie["origin"], "Final")
                    self.assertEqual(
                        await db.fetchval(
                            "SELECT count(*) FROM cm_group_members WHERE event=$1 AND stage=$2 AND is_filler",
                            UUID(e.id),
                            e.stage,
                        ),
                        1,
                    )
                else:
                    self.assertEqual(e.stage, stage)
                for k, g in list(e.current().items()):
                    if g["n"] == 5:
                        for race, order in enumerate(("132", "132", "213", "213", "213"), 1):
                            old = e
                            await s.change(
                                e,
                                g["users"][0],
                                False,
                                "submit",
                                group=k,
                                race=race,
                                value="races " + order,
                            )
                            e = await s.active(11)
                            self.assertEqual(sum(e.table(True)[1].values()), race * 4)
                            with self.assertRaises(Invalid):
                                await s.change(
                                    old,
                                    g["users"][1],
                                    False,
                                    "submit",
                                    group=k,
                                    race=race,
                                    value="races 321",
                                )
                        continue
                    raw = {1: "races 321", 3: "counts 2 1 0 1 2 0 0 0 3"}[g["n"]]
                    e = await s.change(e, g["users"][0], False, "submit", group=k, value=raw)
                await Delivery(cog).tick()
                e = await s.active(11)
            await expire(e)
            e = (await s.history(11))[0]
            self.assertEqual(e.champion, e.decisions["F"]["tied"][1])
            self.assertEqual(
                await db.fetchval("SELECT count(*) FROM cm_messages WHERE kind='summary'"), 1
            )
            self.assertEqual((await s.history(11))[0].champion, e.champion)
            self.assertEqual(await s.history(22), [])
            new = await s.create(event(0), True)
            self.assertEqual(new.history[e.champion][0], 1)
            for u in "1234":
                new = await s.change(new, u, False, "join", name=u)
            # Simulate the deadline passing while the worker is offline.
            event_id = UUID(new.id)
            await db.execute(
                """UPDATE cm_tournaments SET snapshot=jsonb_set(snapshot,'{deadline}','1')
                                WHERE id=$1""",
                event_id,
            )
            worker = Delivery(cog)
            await worker.deliver(event_id)
            new = await s.active(11)
            self.assertEqual(new.stage, "Q1")
            self.assertTrue(new.opened)
            self.assertEqual(len(new.groups), 1)
            waiting = set(new.waiting())
            await asyncio.gather(*(s.change(new, u, False, "join", name=u) for u in "56"))
            new = await Store(db).active(11)
            self.assertEqual(set(new.groups["2"]["users"]), waiting | {"5", "6"})
            self.assertEqual(
                await db.fetchval("SELECT count(*) FROM cm_group_members WHERE event=$1", event_id),
                6,
            )
            channel.send.return_value.edit = AsyncMock()
            channel.get_partial_message.return_value = channel.send.return_value
            channel.fetch_message = AsyncMock(return_value=channel.send.return_value)
            await Delivery(cog).deliver(event_id)
            self.assertIn("Qualification Round 1", channel.send.call_args.args[0])
            self.assertIn("Groups 0/2", channel.send.call_args.args[0])
            self.assertIn("Group 2", channel.send.await_args_list[-2].args[0])
            sent = channel.send.await_count
            await db.execute(
                """INSERT INTO cm_delivery_queue(event,revision,notice)
                                VALUES($1,$2,'{}')""",
                event_id,
                new.rev,
            )
            await Delivery(cog).deliver(event_id)
            self.assertEqual(channel.send.await_count, sent)
            self.assertEqual(
                await db.fetchval(
                    """SELECT count(*) FROM cm_messages WHERE event=$1
                                              AND kind LIKE 'group:%'""",
                    event_id,
                ),
                2,
            )
            new = await s.change(new, "8", False, "join", name="Late")
            before_lock = new
            new = await s.change(new, "99", True, "close")
            with self.assertRaises(Invalid):
                await s.change(before_lock, "99", True, "add", user="9", name="Late")
            with self.assertRaisesRegex(Invalid, "permanently locked"):
                await s.change(before_lock, "9", False, "join", name="Late")
            restored = await Store(db).active(11)
            with self.assertRaises(Invalid):
                await s.change(restored, "99", True, "open")
            self.assertEqual(len(restored.active), 7)
            await db.execute(CM_SCHEMA)
            new = await Store(db).active(11)
            self.assertEqual(
                await db.fetchval(
                    "SELECT count(*) FROM cm_group_members WHERE event=$1 AND is_filler", event_id
                ),
                2,
            )
            filler = new.groups["3"]["fillers"][0]
            new = await s.change(new, filler, False, "submit", group="3", value="0 9 3")
            self.assertEqual(
                await db.fetchval(
                    "SELECT sum(qualification) FROM cm_standings WHERE event=$1", event_id
                ),
                0,
            )
            for k in ("1", "2"):
                new = await s.change(
                    new, new.groups[k]["users"][0], False, "submit", group=k, value="7 5 0"
                )
            for _ in range(2):
                new = await s.change(new, "99", True, "draw")
                new = await s.change(new, "99", True, "publish")
                for k, g in new.current().items():
                    new = await s.change(
                        new, g["users"][0], False, "submit", group=k, value="7 5 0"
                    )
            while new.tie:
                heat = new.tie["remaining"][:3]
                new = await s.change(new, "99", True, "draw", heat=heat)
                new = await s.change(new, "99", True, "publish")
                new = await s.change(
                    new,
                    heat[0],
                    False,
                    "submit",
                    group=next(iter(new.current())),
                    value="races 123",
                )
            new = await s.change(new, "99", True, "draw")
            new = await s.change(new, "99", True, "publish")
            key = next(iter(new.current()))
            new = await s.change(
                new, new.groups[key]["users"][0], False, "submit", group=key, value="15 5 0"
            )
            new = await s.change(new, "99", True, "complete")
            following = await Store(db).create(event(0), True)
            self.assertEqual(
                sum(following.past_fillers.values()),
                sum(
                    len(g["fillers"])
                    for event in await s.history(11)
                    for g in event.valid().values()
                ),
            )
            await s.change(following, "99", True, "cancel", value="Test")
        finally:
            await db.execute(f"DROP SCHEMA {schema} CASCADE")
            await db.disconnect()
