# Threat model

**What we protect:** driver and contact details, the correctness of answers, and the telemetry that decides if a vaccine load is safe.

**Who we expect:** a curious employee, someone who can type into a free-text field that the agent later reads, someone with a stolen sensor, and a model that is simply wrong.

## Mapped to the OWASP Top 10 for Agentic Applications (2026)

| Risk | What stops it here | Proof |
| --- | --- | --- |
| ASI01 Agent goal hijack | The planner can only return a typed plan. Free text from the warehouse never reaches it. A pattern screen adds an early warning. | `test_injected_note_never_reaches_the_answer`, attack cases in `cases.yaml` |
| ASI02 Tool misuse | Read-only tools, also for outside assistants over MCP. One SELECT over known tables. | `test_unsafe_sql_is_refused`, `test_tools_only_read_and_none_can_approve` |
| ASI03 Identity and privilege abuse | The role comes from the deployment, not the request. Rules run in code after planning. | `test_agentcore_app_over_http`, `test_a_compromised_planner_cannot_bypass_policy` |
| ASI04 Supply chain | Locked dependencies, `pip-audit`, pinned GitHub Actions. | CI |
| ASI05 Unexpected code execution | No code interpreter, shell or generated code. | By design |
| ASI06 Memory and context poisoning | No long-term memory. Suspicious document chunks are dropped. The answer cache is split by audience and corpus version. | `test_poisoned_and_duplicate_chunks_are_dropped`, `test_answer_cache_is_scoped` |
| ASI07 Insecure inter-agent communication | The incident team passes typed findings, never free text from outside. A bad lead can't loop or invent an agent. All agents share one process, so there is no network link to secure. | `test_a_hostile_note_is_withheld_and_changes_nothing`, `test_a_bad_lead_cannot_loop_or_invent_a_colleague` |
| ASI08 Cascading failures | Each failure ends in a refusal. Tables with bad metadata are withheld. | `test_untrusted_metadata_blocks_the_metric` |
| ASI09 Human-agent trust exploitation | Document reviewers see why a field is in doubt. Answers show the definition, the SQL and the lineage. The approver sees the exact query. | `test_answer_carries_its_evidence` |
| ASI10 Rogue agents | No write access and no way to start other work. Every run is in a sealed log. | `test_audit_log_detects_edit_removal_and_reorder` |

## What this does not solve

- **Rewording gets past the pattern screen.** Two attacks in the test set are written to do that, and access rules stop them instead. Treat the screen as a tripwire.
- **Cutting the end off the audit log** is only visible if the latest seal is also stored somewhere else.
- **Aggregates can still identify a person** when a group is very small. A minimum group size would be the next control to add.
- **A wrong value on paper** gets through if nothing else records the same fact.
- **A connected assistant** sends what it reads to its own model provider.
- **A stolen sensor** can sign false readings until its key is revoked. The behaviour check narrows that window but does not close it.
- **The master telemetry key** is a single point of failure. In production it belongs in an HSM or a managed key service.
