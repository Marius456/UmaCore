# Champions Meeting

Each server can run one CM at a time. Anyone in the server with a human Discord account can enter. Only Discord administrators can manage the event. The bot tracks assignments, rooms and results. Trainers create the races in Uma Musume themselves.

## For participants

1. Use **Register** on the announcement or `/cm join`. If you used `/link_trainer` for a club in this server, CM uses that trainer’s in-game name automatically. Otherwise, enter your in-game name in the private registration form. Your registered name stays fixed for the event. You can use **Withdraw** or `/cm leave` while registration is open and you have no published assignment.
2. Check `/cm status` or `/cm group`. Open the coordination link to your group card. The bot mentions the group in the tournament channel and posts the controls in a message inside the thread. When threads are unavailable, the controls stay on the main-channel card. Each trainer brings three Umas. Anyone in your group can create any of the rooms.
3. Optionally select **Add Room IDs** or `/cm rooms`. Enter one or more IDs separated by spaces or commas. **Update Room IDs** replaces the whole list. **Notify Opponents** pings the others once per changed list. Rooms and threads are visible to other users with channel access.
4. In qualification, after all three races, select **Submit Results** on the group card or use `/cm submit`. A private form opens with your group's trainer names. Enter each trainer's total points, including any zeros, and press **Submit**. Only one person needs to submit. If the group takes time to load, choose **Open scores** when prompted.
5. Valid results count immediately. Check the group card and contact an administrator if the scores are wrong. Duplicate submissions are blocked.

### Racing twice as a filler

When the field is uneven, the bot may give you one extra **🔄 Filler** group in a qualification round. Use the same three Umas in both groups and race to win. You can finish the groups in either order. Only your **Scoring** assignment counts toward qualification, wins and win rate. Your profile tracks filler appearances separately and includes everyone you raced in opponent history.

Use `/cm group`, `/cm rooms` or `/cm submit` to choose between assignments. Buttons on a group card always target that group. Anyone in the group can share rooms or submit all three scores, including the fillers’ scores. For example, if you score 7 as a filler and 3 in your scoring group, your standings show 3. Your opponents keep their actual placements.

### Reporting scores

Each trainer's best-finishing Uma determines trainer order. Each race awards 3, 1 and 0 points. The group total must be 12 for qualification or 20 for the final. For example, Kin enters `7` beside Secretariat, `5` beside Rick Boogs and `0` beside Kin. In a tiebreaker, select the finishing order of all three trainers, including any filler. A filler can finish first without winning the tie. Report mistakes promptly to an administrator during the five-minute countdown.

In the **Grand Final**, choose **Submit Results** or use `/cm submit` after each race. Select the trainers in finishing order from first to third. Each selection immediately saves all three scores, updates the standings and opens the next race. You can close the menu and any finalist can resume with the same button. Race five completes the final and triggers the championship or tiebreaker countdown.

If you only have final totals or placement counts, use **Submit totals or counts** in `/cm group` before entering any individual races. The scoreboard shows totals only because the exact order of each race is unknown.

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
| **Pause Progression** or **Resume Progression** | Hold automatic transitions or start a fresh five-minute countdown when ready |
| **Start Now** or **Complete Now** | Skip the remaining countdown for the next stage or championship |
| **Matchmaking Details** | Inspect the scheduled groups and repeat encounters |
| **Arrange heat** | Select three competing trainers when more than three are tied |
| **Cancel CM** | Give a reason and confirm cancellation |

Round 1 spreads returning trainers by their most recent completed CM placement and qualification score. Newcomers are unranked. Seed 1 has highest priority. Enter 0 to clear a manual seed. **Next deadline** applies to the next published batch. Before the first draw you can prepare and adjust a draft. The bot uses the current draft at the 24-hour mark if the roster has not changed. **Publish** starts Round 1 early. Late registration still needs to be closed by an administrator before Round 2.

With four entrants, three start racing and one waits. When two more join, the bot publishes Group 2 automatically. This repeats for every three waiting trainers, even after earlier groups finish. If fewer than three register initially, the first group starts when the third trainer joins. Published groups and results stay intact.

Use **Participants → Close registration** to stop late entries. Closing requires at least three entrants and publishes any remaining groups. For one waiting trainer, the bot picks two fillers. For two waiting trainers, it picks one. It avoids pairing fillers from the same group where possible and balances seeds and newcomer representation. It never changes an existing group to make room. **Closing registration is permanent**, even when everyone fits into groups of three. Administrators cannot reopen the roster, rename participants or substitute an unregistered member. While registration is open, administrators can add members with a matching trainer link. Other members register themselves using `/cm join`. Before Round 2, close registration and finish every group, including the extra group.

Use **Groups & results → Replace a filler** for an unscored group. Choose the current filler, a registered trainer with a scoring assignment outside this group and no other filler duty, then give a reason and confirm. The bot clears the affected room IDs and announces the new lineup. Changing a filler within the existing roster keeps registration locked.

### Automatic progression and corrections

New player submissions require no approval. Use **Groups & results** for disputes and any submissions still pending from before the update. **Correct** creates a replacement pending review. **Override score** records an exceptional validated result for a missing group with a reason and explicit confirmation. For manual race entry use `races 123 213 123`, where each number is a trainer slot and each block is a finish order.

Rounds 2 and 3 use cumulative qualification points. The bot chooses the extra group and its fillers together with the other groups. It minimizes repeat encounters (including filler races), then favors fewer previous filler duties this CM, then minimizes squared point differences. Further ties favor rotating the scoring slots in the extra group and fewer filler duties in completed server tournaments. Each trainer has exactly one scoring group and at most one filler group per round. Swapping trainers in a draft exchanges all their assignments. Up to 15 entrants the search is exact. Larger draws use deterministic best-effort optimization and flag repeats. Each round consists of three races per group, distributing 12 points before filler scores are excluded. The five-race grand final always has three scoring finalists.

After registration closes and all groups finish, the bot prepares the next draw, posts a Discord countdown and starts the next stage automatically after five minutes. It announces the groups, mentions the trainers and opens coordination threads. Missing results, pending corrections and unresolved finalist changes block advancement. A correction cancels the previous countdown. The next valid draw or result receives a fresh five minutes.

After publishing groups, the bot posts the live leaderboard below the group cards. Scores update there in place until the next publication. Earlier boards remain as snapshots. **View Standings** is available to everyone. Administrators can use **Start Now** to publish immediately or **Pause Progression** to keep the current stage open. While paused, use `/cm manage` to review results, regenerate or swap groups and publish manually. A pause stays in effect across rounds until **Resume Progression**. It does not stop registration, automatic Round 1 grouping or result submission. Countdown deadlines and pauses survive restarts. An overdue transition runs on the next worker check.

During an unfinished final, use **Groups & results** → **Undo last race** with a reason to remove the most recent finish. After all five races, use **Correct** with the full set of orders, for example `races 132 132 213 213 213`. Corrections recalculate totals without changing published Swiss assignments. If qualification changes invalidate a published final, review and explicitly void the affected final before redrawing. Voided groups remain recorded. Resolve disputes before completing an event.

### Ties and finals

A tie across the qualification cutoff or for the championship triggers a separate one-race tiebreaker. Two or three contenders start automatically after the countdown. Three contenders race each other. For two contenders, the bot adds one filler so every race has three trainers. A qualification filler comes from outside the tie, favoring fewer filler duties this CM, a similar score, fewer shared encounters and fewer historical filler duties. The third finalist fills a championship tiebreaker. Only the contenders’ relative order decides advancement. Scores stay unchanged.

For more than three tied trainers, an administrator must use **Arrange heat** to select three contenders and publish their heat. Last place leaves contention. Repeat until the remaining trainers qualify or the bot can arrange the deciding race automatically.

The three finalists start at zero and contest five races worth 20 points in total. The bot announces the provisional champion and allows five minutes for corrections after the deciding result. **Complete Now** lets an administrator confirm early. The results announcement links to final standings, qualification standings and the all-time leaderboard.

## Deployment and recovery

Back up PostgreSQL before deploying. Normal startup adds the `cm_` tables and indexes through `Database.initialize_schema()` and syncs slash commands. No new runtime packages or external migration commands are required. The database role needs permission to alter `cm_group_members`. Startup upgrades the filler constraint to allow tiebreaker assignments, preserving existing scores. Active tournaments use automatic progression by default. An existing ready draw gets a fresh countdown if it has no saved timer. On recovery, closed Round 1 events with at least three entrants and waiting trainers automatically publish the missing groups. Existing user links and club records are unchanged.

State, submitted results, room revisions, organizer actions and Discord message references persist in PostgreSQL. The worker retries delivery and reconciles active messages on reconnect. After a restart, reopen private menus with the corresponding slash command. If the tournament channel becomes inaccessible, restore permissions and check the bot logs.

For development run `ruff check .` and `pytest -q`. Set `CM_TEST_DATABASE_URL` to a **disposable PostgreSQL database** to include the transaction test. It creates and drops a uniquely named test schema.
