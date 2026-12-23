# Handover runbook

For the person who runs the system after the engagement ends.

## Every day (2 minutes)

Open the dashboard. Look at three numbers: share answered, slowest answers, cost per 1,000 questions. If one has moved by more than a quarter since last week, use the table below.

## Every week (20 minutes)

1. Read the refused questions in the audit log. Repeated ones are requests for a new metric.
2. Run `uv run coldchain metadata` on the current catalog.
3. Add each wrong answer that someone reported to the test set, before you fix it.

## Every quarter

- Run the control review, and have someone from another team sign it off.
- Rotate the audit key and the telemetry master key.
- Practise a restore. The control review shows CP-9 as "not assessed" until this has been done.

## When something is wrong

| What you see | Look at | Usual cause | Fix |
| --- | --- | --- | --- |
| "Metadata review is blocking ..." | `coldchain metadata` | A new column without a tag, or no owner | Add it to the catalog, then review again |
| A number looks wrong | The evidence with the answer | The user meant another metric | Improve the description or synonyms, and add a test |
| Everything is refused | Table freshness | The nightly load failed | Fix the load. The refusal is correct. |
| Cost jumped | Share of input from cache | Something that changes was added near the top of the prompt | Move it below the cache point |
| Errors mention the audit store | S3 access of the pod role | A policy or key change | Restore access. The agent stops on purpose when it can't log. |
| One sensor is rejected often | The rejection reason | Clock drift if stale. Possible attack if the signature is bad. | Resync, or revoke the key |

## Add a metric

Follow `.cortex/skills/semantic-model-change/SKILL.md`. It takes about an hour, most of it spent agreeing on the definition.

## Roll back

`helm rollback analyst` returns to the last version. No data has to be undone, because the agent never writes to the warehouse.

## Who to call

| For | Contact |
| --- | --- |
| Metric definitions | Operations director |
| Access and personal data | Security team |
| Platform | Data engineer |
| Suspected attack | Security team first, then stop the release with `kubectl scale --replicas=0` |
