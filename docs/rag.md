# RAG: retrieve wide, rerank, send little

Run `uv run coldchain rag`.

```mermaid
flowchart LR
    Q[Question] --> F[Audience filter]
    F --> B[Keyword search] & T[Fuzzy search]
    B & T --> U[Merge: top 20] --> R[Rerank] --> C[Drop weak and duplicate<br/>stay in token budget] --> M[Up to 3 chunks]
```

The first stage is cheap and must not miss the answer. The second reads each candidate next to the question and is allowed to be strict.

## Results on 14 held-out questions

| | Finds the answer | Useful share of chunks | Tokens sent | Says no when it should |
| --- | --- | --- | --- | --- |
| Top 8, no rerank | 92% | 11% | 319 | 0% |
| Top 3, no rerank | 92% | 31% | 121 | 0% |
| Top 20, rerank, keep up to 3 | 83% | 62% | 51 | 100% |

**What this says.** The offline reranker doubles the useful share compared with a plain top 3, and it returns nothing for off-topic questions instead of inviting a made-up answer. In exchange it finds the answer for 10 of 12 questions instead of 11. It compares words, so it gives up on questions that use different ones.

**What I would do about it.** Use a trained reranker. Two are included: `CrossEncoderReranker`, a small open model that runs on a laptop, and `BedrockReranker`, which calls the Bedrock Rerank API.

```bash
uv sync --extra rerank
uv run coldchain rag --reranker cross-encoder   # downloads about 80 MB the first time
```

With 14 questions, one answer moves the score by eight points. Treat small differences as noise.

## Choices that mattered

- **Chunks follow headings**, so each one is a complete rule.
- **The document title is part of every chunk.** Otherwise the "Temperature range" sections for vaccines, seafood and dairy look nearly the same.
- **The audience filter runs before the search**, so a restricted document can't push out an allowed one or reveal that it exists.
- **Questions are split into tuning and held-out sets.** Thresholds were set on the first set only. An earlier held-out set was moved into tuning after it showed a weakness, and a new one was written.
