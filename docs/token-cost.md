# Cutting token cost without changing the model

Run `uv run coldchain cost`. It prices one simulated day, adding one saving at a time.

| Step | Cost | Total saved |
| --- | --- | --- |
| Baseline: timestamp first, 8 chunks, long answers | $7.12 | |
| Static first, dynamic last | $5.04 | 29% |
| Rerank, keep up to 3 chunks | $4.36 | 39% |
| Short JSON with a token cap | $1.04 | 85% |
| Reuse answers to repeated questions | $0.91 | 87% |
| Batch API for overnight reports | $0.74 | 90% |

**Read this as a method, not a promise.** The prompts and the retrieval are real. The traffic is invented, tokens are estimated at four characters each, and the baseline makes every mistake at once. Prices are Claude Sonnet 5.6 list prices from [Anthropic's price page](https://platform.claude.com/docs/en/about-claude/pricing), read on 2026-12-23. Change `Day` and `Rates` to match your own system.

## 1. Static first, dynamic last

A prompt cache matches from the first token. A timestamp at the top changes every request, so nothing after it can match.

```text
Never hits                        Hits
----------                        ----
Current time: 14:03:07            Rules               \
Rules                             Vocabulary           | cached
Vocabulary                        Worked examples     /
Worked examples                   --- cache point ---
Passages and question             Current time: 14:03:07
                                  Passages and question
```

The broken version costs **more** than no cache, because each call pays the higher price for a cache write. Code: [`cost/prompt.py`](../src/coldchain_agent/cost/prompt.py). Two more traps:

- Every model has a minimum length for caching. Below it, nothing is cached and there is no error. For current Claude models on Bedrock it ranges from 512 to 4,096 tokens.
- `inputTokens` does not include cached tokens. A dashboard that reads only that field shows savings that are not real.

## 2. Send fewer, better chunks

See [RAG](rag.md).

## 3. Short JSON with a token cap

Output costs five times as much as input here, so this is the largest saving. The model returns three small fields instead of paragraphs. A cap alone is risky, because a cut-off answer can look complete. The code checks the stop reason and rejects cut-off replies.

## 4. Reuse answers

Only for documents, never for live metrics. The match is exact on purpose: a "similar enough" match can answer a question about vaccines with the rule for dairy.

## 5. Batch what nobody is waiting for

Reports that are read the next morning can go through batch inference, at half the price. `uv run coldchain reports` writes the input file, and [`cost/batch.py`](../src/coldchain_agent/cost/batch.py) submits it and matches results by id, because the output order is not guaranteed.

## 6. Fine-tuning, last

A tuned model does not need long rules and examples in each prompt. `uv run coldchain finetune-data` writes a training file and refuses to include evaluation questions. It comes last for two reasons:

- Caching already makes a long prompt cheap, so there is less left to save. `break_even()` compares the two.
- When I checked in December 2026, Bedrock's fine-tuning list had Amazon Nova, Meta Llama and Claude 3 Haiku, but no current Claude model. Tuning may mean changing model.
