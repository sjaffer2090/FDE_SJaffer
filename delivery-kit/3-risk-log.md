# Risk log and weekly update

## Risk log

Score = chance (1 to 3) x harm (1 to 3). Anything at 6 or above is discussed every week.

| Risk | Chance | Harm | Score | What we do | Owner | We act when |
| --- | --- | --- | --- | --- | --- | --- |
| Teams can't agree on "spoiled" | 3 | 3 | 9 | Settle it in week 1, before any code | Sponsor | No signature by day 5 |
| A confident wrong answer causes a bad delivery | 2 | 3 | 6 | Show the definition with each answer. Release of a load stays with the quality desk. | FDE | Any wrong answer reported |
| Data access is late | 3 | 2 | 6 | Build on synthetic data meanwhile | Data engineer | Day 3 |
| Personal data leaks through a free-text field | 2 | 3 | 6 | Withhold suspicious notes, redact the rest | FDE | Any finding in a test |
| Model cost runs away | 2 | 2 | 4 | Monthly limit, cost per question on the dashboard | FDE | 70% of the limit |
| Dispatchers don't use it | 2 | 3 | 6 | Two dispatchers join the design from week 1 | Sponsor | Fewer than 5 of 10 active in week 6 |
| The one data engineer leaves | 1 | 3 | 3 | Pair from week 2, keep the runbook current | Sponsor | Notice given |

## Weekly update

Five lines, sent on Friday. It must be readable on a phone.

> **Status: amber.** Agent answers 24 of 30 test questions. The target is 24.
> **Done:** access rules live, security review passed.
> **Next:** pilot with two dispatchers on Tuesday.
> **Blocked:** we need a deputy approver. The sponsor to name one by Monday.
> **Decision needed:** should returned loads count as spoiled? I suggest yes.

Status rules: **green** means on track. **Amber** means that the date or scope is at risk and there is a plan. **Red** means that we need a decision this week.
