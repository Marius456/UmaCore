# Champions Meeting

Each server can run one CM at a time. Anyone in the server with a human Discord account can enter. Only Discord administrators can manage the event. The bot tracks assignments, rooms and results. Trainers create the races in Uma Musume themselves.

## For participants

1. Use **Register** on the announcement or `/cm join`. An optional `/link_trainer` link to a club in this server supplies your name. Otherwise CM uses your Discord display name. You can use **Withdraw** or `/cm leave` while registration is open and you have no published assignment.
2. Check `/cm status` or `/cm group`. Open the coordination link and agree who will create the rooms. Each trainer brings three Umas. Anyone in your group can create any of the rooms.
3. Optionally select **Add Room IDs** or `/cm rooms`. Enter one or more IDs separated by spaces or commas. **Update Room IDs** replaces the whole list. **Notify Opponents** pings the others once per changed list. Rooms and threads are visible to other users with channel access.
4. After the races, select **Submit Results** on the group card or use `/cm submit` with an optional screenshot. A private form opens with your group's trainer names. Enter each trainer's total points, including any zeros, and press **Submit**. Only one person needs to submit. If the group takes time to load, choose **Open scores** when prompted.
5. Check the card for approval or rejection feedback. If rejected, correct the results and resubmit. An administrator can correct an approved score.

### Reporting scores

Each trainer's best-finishing Uma determines trainer order. Each race awards 3, 1 and 0 points. The group total must be 12 for qualification or 20 for the final. For example, Kin enters `7` beside Secretariat, `5` beside Rick Boogs and `0` beside Kin. In a tiebreaker, select the finishing order instead.

For detailed results, open `/cm group` with an optional screenshot. **Race orders** lets you select a finish for each race. **Submit totals or counts** accepts either of these examples for a three-race group.

| Input | Meaning |
| --- | --- |
| `7 5 0` | Total points for slots 1, 2 and 3 |
| `counts 2 1 0 / 1 2 0 / 0 0 3` | Wins, seconds and thirds for each trainer in slot order |

The bot rejects impossible combinations, even if they add up correctly. Aggregate points leave placement statistics unknown. Counts leave individual race columns unknown. A dash in the standings means an unavailable value. Zero is a score.

Use `/cm standings` for current scores, `/cm history` to select a completed event, `/cm profile` for a trainer's results and opponents, and `/cm leaderboard` for the server leaderboard. Win rates include only qualification and final races with known placements. The leaderboard sorts by titles, podiums, finals and qualification points.

## For administrators

### Create and seed

Give the bot **View Channel**, **Send Messages** and **Read Message History** in a shared text channel. For public group threads, also grant **Create Public Threads**, **Send Messages in Threads** and **Manage Threads**. Ensure entrants can see the channel and participate in its threads. Groups can use the main channel if thread creation fails.

Run `/cm create name:CM23 channel:#test`. Registration closes automatically 24 hours after creation. The announcement includes the standard rules and a deadline shown in each participant's local time. Anyone can use `/cm rules` even between tournaments. The announcement and live standings appear after a background update.

Open `/cm manage` for all organizer actions after creation. The dashboard shows controls for the current stage. Choose **Refresh** to load recent registrations, submissions and proposed groups.

| Dashboard control | Actions |
| --- | --- |
| **Participants** | Add a member, edit a name, remove an unassigned entrant, seed or close registration |
| **Prepare draw** or **Regenerate** | Review proposed groups and swap trainers before publication |
| **Groups & results** | Review submissions, correct scores and assist groups |
| **Publish** or **Complete** | Confirm the next stage or the championship result |
| **Arrange heat** | Select eligible trainers when more than three are tied |
| **Cancel CM** | Give a reason and confirm cancellation |

Round 1 spreads returning trainers by their most recent completed CM placement and qualification score. Newcomers are unranked. Seed 1 has highest priority. Enter 0 to clear a manual seed. **Next deadline** applies to the next published batch. Review the draft, swap participants if needed and confirm **Publish**. Nothing advances solely because a deadline passes.

Registration can stay open through Round 1. Publish additional complete groups from unassigned entrants. For an unscored published Round 1 group, **Groups & results** allows a confirmed replacement with an unregistered member. Add or remove unassigned entrants to resolve leftovers, then close registration. The registration deadline closes self-service registration automatically.

### Approve and advance

Review pending groups in **Groups & results**. Compare the submitted slot order and evidence before approving. Reject with feedback when necessary. **Correct** creates a replacement pending review. **Override score** records an exceptional validated result for a missing group with a reason and explicit confirmation. For manual race entry use `races 123 213 123`, where each number is a trainer slot and each block is a finish order.

Rounds 2 and 3 use cumulative qualification points. The draw first minimizes prior encounters and then squared point differences. Up to 15 entrants the search is exact. Larger draws use deterministic best-effort optimization and flag repeats. Check the draft before confirming it. Each round consists of three races per group, distributing 12 points. Approved groups count toward progress. The creator receives a channel mention when the round is ready for review.

Corrections recalculate totals without changing published Swiss assignments. If qualification changes invalidate a published final, review and explicitly void the affected final before redrawing. Voided groups remain recorded. Resolve disputes before completing an event.

### Ties and finals

A tie across the third-place cutoff or for first in the final requires a one-race tiebreaker. When more than three trainers contend, select two or three eligible members for each heat. Last place leaves contention. Repeat until the remaining trainers can race together. Review and approve the finish order to award the available places. Tiebreakers leave accumulated points unchanged.

Confirm the final draft for three trainers. They coordinate five races worth 20 points in total, starting from zero. Approve the result and any championship tiebreaker, then confirm **Complete**. The bot posts the outcome and preserves the event for history and seeding.

## Deployment and recovery

Back up PostgreSQL before deploying. Normal startup adds the `cm_` tables and indexes through `Database.initialize_schema()` and syncs slash commands. No new runtime packages or external migration commands are required. The database role needs schema creation privileges. Existing user links and club records are unchanged.

State, submitted results, screenshot URLs, room revisions, organizer actions and Discord message references persist in PostgreSQL. Discord attachment URLs may expire. Save important evidence separately. The worker retries delivery and reconciles active messages on reconnect. After a restart, reopen private menus with the corresponding slash command. If the tournament channel becomes inaccessible, restore permissions and check the bot logs.

For development run `ruff check .` and `pytest -q`. Set `CM_TEST_DATABASE_URL` to a **disposable PostgreSQL database** to include the transaction test. It creates and drops a uniquely named test schema.
