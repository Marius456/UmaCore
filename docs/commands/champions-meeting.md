# Champions Meeting

Each server can run one CM at a time. Anyone in the server with a human Discord account can enter. Only Discord administrators can manage the event. The bot tracks assignments, rooms and results. Trainers create the races in Uma Musume themselves.

## For participants

1. Use **Register** on the announcement or `/cm join`. If you used `/link_trainer` for a club in this server, CM uses that trainer’s in-game name automatically. Otherwise, enter your in-game name in the private registration form. Your registered name stays fixed for the event. You can use **Withdraw** or `/cm leave` while registration is open and you have no published assignment.
2. Check `/cm status` or `/cm group`. Open the coordination link and agree who will create the rooms. Each trainer brings three Umas. Anyone in your group can create any of the rooms.
3. Optionally select **Add Room IDs** or `/cm rooms`. Enter one or more IDs separated by spaces or commas. **Update Room IDs** replaces the whole list. **Notify Opponents** pings the others once per changed list. Rooms and threads are visible to other users with channel access.
4. After the races, select **Submit Results** on the group card or use `/cm submit`. A private form opens with your group's trainer names. Enter each trainer's total points, including any zeros, and press **Submit**. Only one person needs to submit. If the group takes time to load, choose **Open scores** when prompted.
5. Valid results count immediately. Check the group card and contact an administrator if the scores are wrong. Duplicate submissions are blocked.

### Racing twice as a filler

When the field is uneven, the bot may give you one extra **🔄 Filler** group in a qualification round. Use the same three Umas in both groups and race to win. You can finish the groups in either order. Only your **Scoring** assignment counts toward qualification, wins and win rate. Your profile tracks filler appearances separately and includes everyone you raced in opponent history.

Use `/cm group`, `/cm rooms` or `/cm submit` to choose between assignments. Buttons inside a group thread always target that group. Anyone in the group can share rooms or submit all three scores, including the fillers’ scores. For example, if you score 7 as a filler and 3 in your scoring group, your standings show 3. Your opponents keep their actual placements.

### Reporting scores

Each trainer's best-finishing Uma determines trainer order. Each race awards 3, 1 and 0 points. The group total must be 12 for qualification or 20 for the final. For example, Kin enters `7` beside Secretariat, `5` beside Rick Boogs and `0` beside Kin. In a tiebreaker, select the finishing order instead.

For detailed results, open `/cm group`. **Race orders** lets you select a finish for each race. **Submit totals or counts** accepts either of these examples for a three-race group.

| Input | Meaning |
| --- | --- |
| `7 5 0` | Total points for slots 1, 2 and 3 |
| `counts 2 1 0 / 1 2 0 / 0 0 3` | Wins, seconds and thirds for each trainer in slot order |

The bot rejects impossible combinations, even if they add up correctly. Aggregate points leave placement statistics unknown. Counts leave individual race columns unknown. A dash in the standings means an unavailable value. Zero is a score.

Use `/cm standings` for current scores, `/cm history` to select a completed event, `/cm profile` for a trainer's results and opponents, and `/cm leaderboard` for the server leaderboard. Win rates include only qualification and final races with known placements. The leaderboard sorts by titles, podiums, finals and qualification points.

## For administrators

### Create and seed

Give the bot **View Channel**, **Send Messages** and **Read Message History** in a shared text channel. For public group threads, also grant **Create Public Threads**, **Send Messages in Threads** and **Manage Threads**. Ensure entrants can see the channel and participate in its threads. Groups can use the main channel if thread creation fails.

Run `/cm create name:CM23 channel:#test`. After 24 hours the bot automatically publishes every complete Round 1 group, mentions the trainers and opens coordination threads where available. Late registration stays open until an administrator closes it. Anyone can use `/cm rules` even between tournaments.

Open `/cm manage` for all organizer actions after creation. The dashboard shows controls for the current stage. Choose **Refresh** to load recent registrations, submissions and proposed groups.

| Dashboard control | Actions |
| --- | --- |
| **Participants** | Add a linked member, remove or seed an unassigned entrant, or close registration permanently |
| **Prepare draw** or **Regenerate** | Review proposed groups and swap trainers before publication |
| **Groups & results** | Review submissions, correct scores and assist groups |
| **Publish** or **Complete** | Confirm the next stage or the championship result |
| **Arrange heat** | Select eligible trainers when more than three are tied |
| **Cancel CM** | Give a reason and confirm cancellation |

Round 1 spreads returning trainers by their most recent completed CM placement and qualification score. Newcomers are unranked. Seed 1 has highest priority. Enter 0 to clear a manual seed. **Next deadline** applies to the next published batch. Before the first draw you can prepare and adjust a draft. The bot uses the current draft at the 24-hour mark if the roster has not changed. **Publish** starts Round 1 early. Later rounds still need organizer confirmation.

With four entrants, three start racing and one waits. When two more join, the bot publishes Group 2 automatically. This repeats for every three waiting trainers, even after earlier groups finish. If fewer than three register initially, the first group starts when the third trainer joins. Published groups and results stay intact.

Use **Participants → Close registration** to stop late entries. Closing requires at least three entrants and publishes any remaining groups. For one waiting trainer, the bot picks two fillers. For two waiting trainers, it picks one. It avoids pairing fillers from the same group where possible and balances seeds and newcomer representation. It never changes an existing group to make room. **Closing registration is permanent**, even when everyone fits into groups of three. Administrators cannot reopen the roster, rename participants or substitute an unregistered member. While registration is open, administrators can add members with a matching trainer link. Other members register themselves using `/cm join`. Before Round 2, close registration and finish every group, including the extra group.

Use **Groups & results → Replace a filler** for an unscored group. Choose the current filler, a registered trainer with a scoring assignment outside this group and no other filler duty, then give a reason and confirm. The bot clears the affected room IDs and announces the new lineup. Changing a filler within the existing roster keeps registration locked.

### Approve and advance

New player submissions require no approval. Use **Groups & results** for disputes and any submissions still pending from before the update. **Correct** creates a replacement pending review. **Override score** records an exceptional validated result for a missing group with a reason and explicit confirmation. For manual race entry use `races 123 213 123`, where each number is a trainer slot and each block is a finish order.

Rounds 2 and 3 use cumulative qualification points. The bot chooses the extra group and its fillers together with the other groups. It minimizes repeat encounters (including filler races), then favors fewer previous filler duties this CM, then minimizes squared point differences. Further ties favor rotating the scoring slots in the extra group and fewer filler duties in completed server tournaments. Each trainer has exactly one scoring group and at most one filler group per round. Swapping trainers in a draft exchanges all their assignments. Up to 15 entrants the search is exact. Larger draws use deterministic best-effort optimization and flag repeats. Check the draft before confirming it. Each round consists of three races per group, distributing 12 points before filler scores are excluded. Finals and tiebreakers never use fillers.

When all assigned groups have recorded results, the bot mentions the tournament creator and shows group and race counts. If registration is open or anyone is waiting, use **Manage Tournament** to review the roster. The notice updates as trainers join.

Once the next draw is ready, **Review Matchmaking** opens the administrator dashboard with the proposed groups. Publishing still requires confirmation. Anyone can use **View Standings** to see the latest scores privately. The bot removes outdated buttons when a new group starts or scores need another review.

Corrections recalculate totals without changing published Swiss assignments. If qualification changes invalidate a published final, review and explicitly void the affected final before redrawing. Voided groups remain recorded. Resolve disputes before completing an event.

### Ties and finals

A tie across the third-place cutoff or for first in the final requires a one-race tiebreaker. When more than three trainers contend, select two or three eligible members for each heat. Last place leaves contention. Repeat until the remaining trainers can race together. The submitted finish order determines advancement immediately. Tiebreakers leave accumulated points unchanged.

Confirm the final draft for three trainers. They coordinate five races worth 20 points in total, starting from zero. After the result and any championship tiebreaker, confirm **Complete**. The bot posts the outcome and preserves the event for history and seeding.

## Deployment and recovery

Back up PostgreSQL before deploying. Normal startup adds the `cm_` tables and indexes through `Database.initialize_schema()` and syncs slash commands. No new runtime packages or external migration commands are required. The database role needs permission to alter `cm_group_members`. Startup adds `is_filler` to its primary key and preserves existing assignments as scoring slots. On recovery, closed Round 1 events with at least three entrants and waiting trainers automatically publish the missing groups. Existing user links and club records are unchanged.

State, submitted results, room revisions, organizer actions and Discord message references persist in PostgreSQL. The worker retries delivery and reconciles active messages on reconnect. After a restart, reopen private menus with the corresponding slash command. If the tournament channel becomes inaccessible, restore permissions and check the bot logs.

For development run `ruff check .` and `pytest -q`. Set `CM_TEST_DATABASE_URL` to a **disposable PostgreSQL database** to include the transaction test. It creates and drops a uniquely named test schema.
