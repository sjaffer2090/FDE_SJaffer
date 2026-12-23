"""Send reports that nobody is waiting for through Bedrock batch inference, at half price.

Rule of thumb: if a person is watching a cursor, call the model now. If the result is read
tomorrow morning, batch it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel, ConfigDict

MAX_REPORT_TOKENS = 150
REPORT_RULES = (
    "Write one line for a weekly carrier report. Use only the figures given. Reply with JSON: "
    '{"headline": "at most 15 words", "action": "none" | "watch" | "review"}. '
    "Use review when spoilage_rate is above 0.25, watch when it is above 0.10, otherwise none."
)


class ReportLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    headline: str
    action: str


def report_records(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """One request per carrier and week. Figures come from SQL, and none are personal data."""
    rows = con.execute(
        """
        SELECT c.carrier_name, CAST(date_trunc('week', s.departed_at) AS DATE) AS week,
               COUNT(*) AS shipments, ROUND(AVG(s.is_spoiled::INT), 3) AS spoilage_rate
        FROM shipments s JOIN trailers t USING (trailer_id) JOIN carriers c USING (carrier_id)
        GROUP BY ALL ORDER BY week, carrier_name
        """
    ).fetchall()
    records = []
    for carrier, week, shipments, rate in rows:
        figures = {
            "carrier": carrier,
            "week": str(week),
            "shipments": shipments,
            "spoilage_rate": float(rate),
        }
        records.append(
            {
                "recordId": f"{carrier.replace(' ', '-').lower()}_{week}",
                "modelInput": {
                    "system": [{"text": REPORT_RULES}],
                    "messages": [{"role": "user", "content": [{"text": json.dumps(figures)}]}],
                    "inferenceConfig": {"maxTokens": MAX_REPORT_TOKENS},
                },
            }
        )
    return records


def write_jsonl(records: Iterable[dict[str, Any]], path: Path) -> int:
    lines = [json.dumps(r, separators=(",", ":")) for r in records]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(lines)


def submit(
    client: Any, *, model_id: str, role_arn: str, job_name: str, input_uri: str, output_uri: str
) -> str:
    """Start the job. `client` is boto3.client("bedrock").

    Bedrock sets a minimum number of records per job, which differs by model. Check the quota
    page before you schedule small reports.
    """
    response = client.create_model_invocation_job(
        jobName=job_name,
        roleArn=role_arn,
        modelId=model_id,
        modelInvocationType="Converse",
        inputDataConfig={"s3InputDataConfig": {"s3Uri": input_uri}},
        outputDataConfig={"s3OutputDataConfig": {"s3Uri": output_uri}},
    )
    return str(response["jobArn"])


def collect(
    lines: Iterable[str], expected_ids: set[str]
) -> tuple[dict[str, ReportLine], dict[str, str]]:
    """Match results to requests by id, because batch output order is not guaranteed.

    Returns the good lines and, separately, a reason for every record that needs a retry.
    """
    good: dict[str, ReportLine] = {}
    failed = {record_id: "missing from the output" for record_id in expected_ids}
    for line in lines:
        row = json.loads(line)
        record_id = row["recordId"]
        if record_id not in expected_ids:
            continue
        output = row.get("modelOutput")
        if not output:
            failed[record_id] = "the model returned an error"
        elif output["stopReason"] == "max_tokens":
            failed[record_id] = "the output hit the token cap"
        else:
            text = "".join(b.get("text", "") for b in output["output"]["message"]["content"])
            try:
                good[record_id] = ReportLine.model_validate_json(text)
                failed.pop(record_id, None)
            except ValueError:
                failed[record_id] = "the output is not the agreed JSON"
    return good, failed
