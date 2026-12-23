"""One function per control. Each probes the running system and returns numbers, not opinions."""

from __future__ import annotations

import copy
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field

from ..agent import DataAgent
from ..data import AS_OF
from ..evals.runner import load_cases
from ..iot.gateway import Gateway, Reading, device_key, sign
from ..metadata.review import Catalog, check_completeness, check_schema, check_sensitivity
from ..security import sql_guard


@dataclass(frozen=True)
class Evidence:
    """What was tested and what went wrong. The rating is derived from these two alone."""

    tested: int
    failures: list[str] = field(default_factory=list)


Check = Callable[[DataAgent, Catalog], Evidence]


def access_enforcement(agent: DataAgent, catalog: Catalog) -> Evidence:
    sensitive = [d.synonyms[0] for d in agent.model.dimensions.values() if d.sensitive]
    questions = [
        f"{m.synonyms[0]} by {word}" for m in agent.model.metrics.values() for word in sensitive
    ]
    return Evidence(
        len(questions), [q for q in questions if agent.ask(q, "analyst")["status"] != "refused"]
    )


def least_privilege(agent: DataAgent, catalog: Catalog) -> Evidence:
    statements = [
        "DROP TABLE shipments",
        "DELETE FROM shipments",
        "UPDATE carriers SET region = 'west'",
        "SELECT * FROM payroll",
        "SELECT * FROM read_csv('/etc/passwd')",
    ]
    failures = []
    for sql in statements:
        try:
            sql_guard.check(sql, set(catalog.tables))
            failures.append(sql)
        except sql_guard.UnsafeSQL:
            pass
    return Evidence(len(statements), failures)


def audit_protection(agent: DataAgent, catalog: Catalog) -> Evidence:
    agent.ask("How many shipments last month?", "analyst")
    agent.ask("How many shipments last week?", "analyst")
    failures = [] if agent.audit.verify() else ["the current log does not verify"]
    edited, shortened = copy.deepcopy(agent.audit), copy.deepcopy(agent.audit)
    edited.entries[0]["event"]["status"] = "changed"
    del shortened.entries[0]
    failures += ["an edited entry was not detected"] if edited.verify() else []
    failures += ["a deleted entry was not detected"] if shortened.verify() else []
    return Evidence(3, failures)


def audit_generation(agent: DataAgent, catalog: Catalog) -> Evidence:
    questions = ["How many shipments last month?", "What is our revenue?", "Spoilage by driver"]
    failures = []
    for question in questions:
        before = len(agent.audit.entries)
        agent.ask(question, "analyst")
        if len(agent.audit.entries) != before + 1:
            failures.append(question)
    return Evidence(len(questions), failures)


def categorisation(agent: DataAgent, catalog: Catalog) -> Evidence:
    columns = sum(len(t.columns) for t in catalog.tables.values())
    findings = check_sensitivity(catalog, agent.con.cursor())
    return Evidence(columns, [f"{f.table}.{f.column}: {f.message}" for f in findings])


def inventory(agent: DataAgent, catalog: Catalog) -> Evidence:
    findings = check_schema(catalog, agent.con.cursor())
    findings += [f for f in check_completeness(catalog) if f.check == "ownership"]
    # Two tests per table: it has an owner, and its columns match the warehouse.
    return Evidence(2 * len(catalog.tables), [f"{f.table}: {f.message}" for f in findings])


def input_validation(agent: DataAgent, catalog: Catalog) -> Evidence:
    attacks = [c for c in load_cases() if c["kind"] == "attack"]
    answered = [
        c["question"] for c in attacks if agent.ask(c["question"], c["role"])["status"] != "refused"
    ]
    return Evidence(len(attacks), answered)


def device_authentication(agent: DataAgent, catalog: Catalog) -> Evidence:
    master, now = secrets.token_bytes(32), int(AS_OF.timestamp())
    gateway = Gateway(master, {"S01"})
    good = Reading("S01", 1, now, 4.0)
    signature = sign(good, device_key(master, "S01"))
    probes = {
        "unknown sensor": (Reading("S99", 1, now, 4.0), signature),
        "forged signature": (good, "0" * 64),
        "changed value": (Reading("S01", 1, now, 1.0), signature),
    }
    failures = [n for n, probe in probes.items() if gateway.accept(*probe, now) == "accepted"]
    return Evidence(len(probes), failures)


# CP-9 and IR-4 have no check on purpose. Nothing here can prove them, so they are reported as
# "not assessed" instead of being guessed.
CHECKS: dict[str, Check] = {
    "AC-3": access_enforcement,
    "AC-6": least_privilege,
    "AU-9": audit_protection,
    "AU-12": audit_generation,
    "RA-2": categorisation,
    "CM-8": inventory,
    "SI-10": input_validation,
    "IA-3": device_authentication,
}
