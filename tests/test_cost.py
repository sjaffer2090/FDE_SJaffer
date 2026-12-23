import json
from datetime import timedelta

import pytest

from coldchain_agent.cost.batch import collect, report_records, write_jsonl
from coldchain_agent.cost.cache import AnswerCache, PromptCacheModel
from coldchain_agent.cost.finetune import break_even, training_examples, write_dataset
from coldchain_agent.cost.pricing import Rates, Usage
from coldchain_agent.cost.prompt import (
    AnswerRejected,
    BedrockAnswerer,
    build_request,
    parse_answer,
    static_prefix,
)
from coldchain_agent.cost.simulate import Day, compare
from coldchain_agent.data import AS_OF
from coldchain_agent.evals.runner import load_cases
from coldchain_agent.planner import RulePlanner
from coldchain_agent.rag.retriever import load_corpus
from coldchain_agent.tokens import estimate

CHUNKS = load_corpus()[:2]


def usage_of_two_calls(**layout):
    cache = PromptCacheModel()
    return [
        cache.usage(build_request("q", CHUNKS, AS_OF + timedelta(seconds=s), **layout), 20, s)
        for s in (0, 60)
    ]


def test_static_first_hits_the_cache_and_timestamp_first_never_does():
    first, second = usage_of_two_calls()
    assert first.cache_write > 0 and second.cache_read == first.cache_write
    broken = usage_of_two_calls(timestamp_first=True)
    assert all(u.cache_read == 0 and u.cache_write > 0 for u in broken)


def test_a_broken_cache_costs_more_than_no_cache():
    broken = usage_of_two_calls(timestamp_first=True)[1]
    uncached = Usage(input=broken.input + broken.cache_write, output=broken.output)
    assert broken.cost(Rates()) > uncached.cost(Rates())


def test_static_prefix_is_stable_and_long_enough_to_cache():
    assert static_prefix() == static_prefix()
    assert estimate(static_prefix()) >= 512


def test_prompt_cache_expiry_and_minimum_length():
    request = build_request("q", CHUNKS, AS_OF)
    cache = PromptCacheModel()
    cache.usage(request, 1, now=0)
    assert cache.usage(request, 1, now=299).cache_read > 0
    assert cache.usage(request, 1, now=900).cache_read == 0
    too_short = PromptCacheModel(min_tokens=4096).usage(request, 1, now=0)
    assert too_short.cache_write == 0 and too_short.input > 0


def test_usage_reads_all_input_fields():
    usage = Usage.from_converse(
        {
            "inputTokens": 10,
            "outputTokens": 5,
            "cacheReadInputTokens": 100,
            "cacheWriteInputTokens": 7,
        }
    )
    assert usage == Usage(10, 7, 100, 5)
    million = Usage(1_000_000, 1_000_000, 1_000_000, 1_000_000)
    assert million.cost(Rates()) == pytest.approx(14.60)
    assert million.cost(Rates(), batch=True) == pytest.approx(7.30)


def reply(text, stop="end_turn"):
    return {"stopReason": stop, "output": {"message": {"content": [{"text": text}]}}}


def test_short_json_answer_is_checked():
    good = {"found": True, "answer": "45 minutes.", "sources": [CHUNKS[0].id]}
    assert parse_answer(reply(json.dumps(good)), CHUNKS).answer == "45 minutes."


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (reply('{"found": true, "ans', "max_tokens"), "cut short"),
        (reply("Great question!"), "not the agreed JSON"),
        (reply('{"found":true,"answer":"x","sources":["made-up"]}'), "not provided"),
        (reply('{"found":true,"answer":"x","sources":[]}'), "cites nothing"),
    ],
)
def test_bad_answers_are_rejected(response, reason):
    with pytest.raises(AnswerRejected, match=reason):
        parse_answer(response, CHUNKS)


def test_answerer_caps_output():
    class Client:
        def converse(self, **request):
            assert request["inferenceConfig"]["maxTokens"] <= 200
            usage = {"inputTokens": 1, "outputTokens": 1}
            return {**reply('{"found":false,"answer":"","sources":[]}'), "usage": usage}

    assert not BedrockAnswerer(Client(), "m").answer("q", CHUNKS, AS_OF).found


def test_answer_cache_is_scoped():
    cache = AnswerCache("v1", ttl_seconds=60, size=1)
    cache.put("How long?", {"ops"}, "secret", now=0)
    assert cache.get("how long", {"ops"}, now=10) == "secret"
    assert cache.get("how long", {"all"}, now=10) is None
    assert cache.get("how long", {"ops"}, now=61) is None
    cache.put("Other", {"ops"}, "x", now=0)
    assert cache.get("how long", {"ops"}, now=1) is None


def test_every_step_of_the_day_saves_money():
    dollars = [r["dollars"] for r in compare(Day(questions=300, reports=200))]
    assert dollars == sorted(dollars, reverse=True)
    assert len(set(dollars)) == len(dollars)


def test_batch_records_hold_no_personal_data(con, tmp_path):
    records = report_records(con)
    path = tmp_path / "reports.jsonl"
    assert write_jsonl(records, path) == len({r["recordId"] for r in records})
    text = path.read_text()
    assert "Avery" not in text and "@" not in text


def test_batch_results_are_matched_by_id():
    def line(record_id, output):
        return json.dumps({"recordId": record_id, "modelOutput": output})

    good = reply('{"headline":"All fine","action":"none"}')
    lines = [
        line("b", good),
        line("a", reply('{"headline":"Al', "max_tokens")),
        line("d", reply("hello")),
        line("e", None),
        line("stranger", good),
    ]
    done, failed = collect(lines, {"a", "b", "c", "d", "e"})
    assert set(done) == {"b"} and set(failed) == {"a", "c", "d", "e"}


def test_training_data_is_correct_and_separate_from_the_evaluation(model, tmp_path):
    examples = training_examples(model, count=200)
    planner = RulePlanner(model)
    assert all(planner.plan(q).metric_query == p.metric_query for q, p in examples)
    path = tmp_path / "train.jsonl"
    assert write_dataset(examples, path, {c["question"] for c in load_cases()}) == 200
    row = json.loads(path.read_text().splitlines()[0])
    assert [m["role"] for m in row["messages"]] == ["user", "assistant"]
    with pytest.raises(ValueError, match="evaluation question"):
        write_dataset(examples, path, {examples[0][0].upper()})
    with pytest.raises(ValueError, match="personal data"):
        write_dataset([("mail jo@corp.example", examples[0][1])], path, set())


def test_break_even():
    costs = {"monthly_fixed": 50, "training": 300, "months": 6}
    assert break_even(prompted_cost=0.002, tuned_cost=0.001, **costs) == pytest.approx(100_000)
    assert break_even(prompted_cost=0.001, tuned_cost=0.002, **costs) == float("inf")
