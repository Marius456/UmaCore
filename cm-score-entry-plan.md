# CM score entry

Kin should be able to report Group 1's scores with `/cm submit` by entering three numbers. He should see whose score goes in each field without looking up the group order.

## In scope

- Find the submitting player's current group automatically.
- Open the same private popup directly from `/cm submit` and the group card's **Submit Results** button. Label each required score field with the trainer's tournament name.
- Keep race orders and placement counts available through `/cm group`.
- Send the scores for organizer review without asking the player to choose a group or type names.

## Example

Kin runs `/cm submit`. The three fields start empty. Kin fills them in and presses **Submit**.

| Group 1 trainer | Example points |
| --- | ---: |
| Secretariat | 7 |
| Rick Boogs | 5 |
| Kin | 0 |

## Agreed behavior

- Reuse the [current group lookup and submission flow](bot/commands/cm/cog.py) and [score validation](services/cm/scoring.py). Map each input to its trainer ID and recheck the assignment before saving.
- Both `/cm submit` and `/cm group` take no arguments. Record valid results immediately and block duplicates. Tiebreakers use the finishing order because they award no points.
- If Discord's [initial response deadline](https://docs.discord.com/developers/interactions/receiving-and-responding#create-interaction-response) is close, acknowledge privately and offer an **Open scores** button once the group loads.

## Verification

- Both entry points show the same three empty fields without a method picker. Long or identical names remain distinguishable by group slot.
- Verify that 7, 5 and 0 produce one recorded qualification result for the correct trainers. Reject missing, negative, non-integer or impossible scores with private feedback.
- Test five-race final totals, tiebreaker finishes, alternate formats and slow lookups. Block duplicate submissions, stale forms and unauthorized access to other groups.
