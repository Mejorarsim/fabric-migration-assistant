# Synapse to Fabric migration assistant

Ask a question about moving from Azure Synapse to Microsoft Fabric and get an answer drawn only from public Microsoft documentation, with the sections it used shown underneath.

## Why I built this

At Central Co-op I worked on moving an enterprise warehouse from Azure Synapse to Microsoft Fabric. Half the job was finding the right answer in documentation that was changing under us: what maps to what, what has no equivalent yet, what breaks quietly. This is the tool I wanted during that migration. It is a personal project built on public Microsoft documentation only. It contains no Central Co-op data, code or configuration.

## How it works

1. **Ingest.** Sparse clone the public docs repositories and keep each page's title, product, URL and last updated date.
2. **Chunk.** Split each page along its headings, so every chunk carries its heading path.
3. **Index.** Store each chunk in PostgreSQL as a full text entry and, with pgvector, as an embedding.
4. **Retrieve.** Run keyword search and vector search side by side and merge the two lists with reciprocal rank fusion.
5. **Rerank.** Rescore the merged candidates against the question with a cross encoder and keep the best five.
6. **Answer.** The model answers only from those five chunks, cites each one it used, and refuses when they do not contain the answer.

The corpus is 1,613 pages in 16,771 chunks: the Fabric data warehouse, Data Factory, data engineering, OneLake and fundamentals docs, plus the Azure Synapse Analytics docs.

## Results

Measured on 2 January 2027. Every number below comes from the two files in `evals/published/`, and all four retrieval setups ran against the same documentation snapshot.

| Item | Value |
| --- | --- |
| Documentation snapshot, Fabric | `b9387e5cc787745a46b0d718bacaf0c26f819c46`, 31 December 2026 |
| Documentation snapshot, Synapse | `4ced94ace7adc73f88d09e8d092fbb8a3bdab421`, 1 January 2027 |
| Code version, retrieval run | commit `a6edeee` |
| Code version, answer run | commit `00dbb4a` (adds a configurable temperature; retrieval code unchanged) |
| Embedding model | `BAAI/bge-small-en-v1.5` |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| Answer and judge model | `gpt-6-luna`, at its default temperature |
| Test set | 30 questions: 26 answerable, 4 unanswerable |

### Retrieval: hit@5 on 26 answerable questions

A hit means a chunk from a labelled page is in the top 5. MRR is the mean reciprocal rank of the first such chunk. The four unanswerable questions are not part of these scores.

| Setup | Hit@5 | Hits of 26 | MRR | Median seconds |
| --- | --- | --- | --- | --- |
| Keyword search only | 0.500 | 13 | 0.391 | 0.148 |
| Vector search only | 0.769 | 20 | 0.672 | 0.027 |
| Keyword and vector merged | 0.769 | 20 | 0.598 | 0.159 |
| Merged and reranked | 0.808 | 21 | 0.591 | 2.738 |

What the table does and does not show:

- Vector search is the real gain. It found the right page for seven more questions than keyword search and ranked it highest on average.
- Merging keyword and vector results did not beat vector alone. Hit@5 is the same and MRR is lower, so the merge pushed the right page down the list on some questions.
- Reranking found one more question than vector alone, at roughly 100 times the median latency, and its MRR is below vector's.
- With 26 questions, one question is worth 3.8 points of hit@5. The gaps between vector, merged and reranked are within noise. Even keyword against vector, where vector recovered nine questions and lost two, gives an exact McNemar p of about 0.065. I am not claiming any setup is better in general, only reporting what happened on this set.

The keyword row matches the baseline I published earlier (0.500 and 0.391), so the comparison is like for like.

### Where retrieval fails

Three questions were missed by all four setups, with the labelled page outside the top ten each time:

- "How do I query a table as it looked yesterday?" never reaches the time travel page. I expected vector search to close this gap and it did not.
- "What replaces resource classes for managing concurrency in a Fabric warehouse?" keeps returning the Synapse resource classes page, which shares the question's wording, and not the Fabric workload management page that answers it.
- "How do I read from a Synapse dedicated SQL pool in a Fabric copy activity?" returns the migration methods page and not the connector page.

Vector search did recover "What replaces mssparkutils in Fabric notebooks?", which keyword search missed because the question and the NotebookUtils page share almost no words. In the other direction, keyword search found two questions that vector search missed.

### Answers: merged and reranked retrieval, `gpt-6-luna`

| Measure | Result |
| --- | --- |
| Answerable questions answered | 23 of 26 |
| Answerable questions refused | 3 of 26 |
| Refusal on four unanswerable questions | 4 of 4 |
| Model judged groundedness, by claim | 0.989 (173 of 175 claims) |
| Model judged groundedness, by answer | 21 of 23 answers fully supported |
| Judge outputs that could not be read | 0 |
| Median seconds per question | 4.726 |
| Mean cost per generated answer | $0.00021 |

How to read these:

- **The refusals.** Two of the three refused questions are ones where retrieval never supplied the right page, so refusing was the correct behaviour and the fault sits with retrieval. The third, "How do I see which queries are running right now in the warehouse?", was refused even though a labelled page was in the top 5. That one is a failure at the answer stage.
- **Groundedness.** The judge is the same model that wrote the answers, so this is a model marking its own work, not a human assessment. It checks whether each claim is supported by the retrieved text. It does not check whether the answer addresses the question. The by claim figure is also weighted towards long answers: two answers supply 62 of the 175 claims.
- **Answered despite a retrieval miss.** Three questions that count as retrieval misses still received fully supported answers from other pages. One of them, loading files with a single statement, was answered correctly with `COPY INTO`. Some page labels in the test set are stricter than they should be, so hit@5 understates retrieval on those questions. I have left the labels as they were when the run started.
- **Cost.** The figure uses list prices of $0.10 input and $0.50 output per million tokens and covers answer generation only. Judge calls are not included, and it is not a billing figure.

### Manual review

I read all 30 rows. I checked three answers against the live Microsoft documentation: constraint enforcement in Fabric Data Warehouse, migrating tables that use IDENTITY, and backup and restore for a dedicated SQL pool. All three were factually correct. That is a spot check of 3 of 23 answers, not a full audit.

### Limitations

- The test set is small: 26 answerable questions and 4 unanswerable ones. Treat every rate above as a count on this set.
- Groundedness is judged by the answering model. No human scored every claim.
- The saved results keep each answer and the judge's counts, but not which page each citation number points to, so citation accuracy cannot be checked from the published files alone.
- `gpt-6-luna` does not accept a temperature setting, so answers were generated at the model's default and a rerun can differ slightly. Retrieval is deterministic and gave identical scores on both runs.
- Ranking is by chunk, so one page can take several of the top 5 places.
- Timings come from a single run on one laptop.
- The GitHub Actions workflow runs the unit tests and keyword retrieval only. It does not run the vector, merged, reranked or answer evaluations.

## Run it

You need Docker, and a key for any model provider with an OpenAI style chat completions endpoint.

```bash
cp .env.example .env          # add LLM_API_KEY and LLM_MODEL
docker compose up -d          # database, API on port 8000, web page on port 8501
docker compose run --rm api python -m ingest.load --embed   # first time only
```

Then open http://localhost:8501.

Some models only accept their default temperature. For those, set `LLM_TEMPERATURE=none`. The default is 0.

Score it:

```bash
docker compose run --rm api python -m evals.score                                   # four retrieval setups
docker compose run --rm api python -m evals.score --answers --modes hybrid_rerank   # answers too
```

Each run prints a table and saves the detail, including every miss, under `evals/results/` on your machine. That folder is not tracked. Reviewed runs are copied into `evals/published/`.

Without Docker: start PostgreSQL with pgvector, set `DATABASE_URL`, `pip install -r requirements.txt`, then run the same `python -m` commands.

## Layout

```
ingest/load.py          clone, clean, chunk and load the documentation
retrieval/search.py     keyword search, vector search, fusion, reranking
generation/answer.py    prompt, citations, refusal, model interface
api/main.py             FastAPI service: /health, /search, /ask
ui/app.py               Streamlit page
evals/questions.jsonl   the test set
evals/score.py          retrieval and answer scoring
evals/published/        reviewed result files behind the numbers above
tests/test_core.py      unit tests for chunking, fusion and metrics
```

## Design choices

| Decision | Choice | Reason |
| --- | --- | --- |
| Database | PostgreSQL with pgvector | One store for vectors, keywords and metadata |
| Chunking | By heading, capped at about 1,400 characters | Docs are written in sections; a chunk with its heading path is easy to cite |
| Retrieval | Keyword and vector search merged | Product names and error codes need exact match; how to questions need meaning. On this test set the merge did not beat vector alone |
| Reranking | Cross encoder over the top 30 | Meant to lift the right chunk into the top 5. Measured effect: one more question than vector alone, at about 2.7 seconds median |
| Generation | One hosted model behind a thin interface | The model can be swapped and compared on cost and quality |
| Evaluation | Scorer in the repository, keyword run in GitHub Actions | A change that hurts keyword retrieval is visible on the next push |

## Test set

`evals/questions.jsonl` holds 30 questions: 26 paired with the documentation pages that answer them, and 4 the corpus cannot answer, to test refusal. The plan is to grow it to 80.

## Next steps

- Grow the test set to 80 questions with harder cases: questions that span two pages, renamed features, things with no Fabric equivalent
- Review the page labels as a recorded second version of the test set, since some are stricter than the documentation warrants
- Rank by page before taking the top 5, so one page cannot fill several places
- Save the cited sources with each answer so citations can be checked from the result file
- Have a person score a sample of answers and report how often the judge agreed
- Deploy a public demo with caching and a daily request cap

## Sources and licence

The documentation comes from [MicrosoftDocs/fabric-docs](https://github.com/MicrosoftDocs/fabric-docs) and [MicrosoftDocs/azure-docs](https://github.com/MicrosoftDocs/azure-docs), which Microsoft publishes under the Creative Commons Attribution 4.0 licence. This repository holds no copy of that text; it is downloaded at ingest time.
