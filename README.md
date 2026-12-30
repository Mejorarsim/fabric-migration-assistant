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

## Results so far

The evaluation replays a written test set through retrieval and scores two things: whether a chunk from the right page lands in the top 5, and how high the first one ranks (mean reciprocal rank).

Measured on the documentation snapshot of 30 December 2026, 26 answerable questions:

| Setup | Hit rate at 5 | MRR | Median seconds |
| --- | --- | --- | --- |
| Keyword search only | 0.500 | 0.391 | 0.039 |

Keyword search alone finds the right page for half the questions. That is the baseline the other three setups (vector only, merged, merged and reranked) have to beat. Their rows, and the answer scores for groundedness and refusal, are produced by the commands below and have not been run yet.

Where keyword search fails is instructive. "What replaces mssparkutils in Fabric notebooks?" returns the notebook migration page instead of the NotebookUtils page, because the question and the right page share almost no words. "How do I query a table as it looked yesterday?" never reaches the time travel page for the same reason. These are the cases vector search exists for.

## Run it

You need Docker, and a key for any model provider with an OpenAI style chat completions endpoint.

```bash
cp .env.example .env          # add LLM_API_KEY and LLM_MODEL
docker compose up -d          # database, API on port 8000, web page on port 8501
docker compose run --rm api python -m ingest.load --embed   # first time only
```

Then open http://localhost:8501.

Score it:

```bash
docker compose run --rm api python -m evals.score                                   # four retrieval setups
docker compose run --rm api python -m evals.score --answers --modes hybrid_rerank   # answers too
```

Each run prints a table and saves the detail, including every miss, under `evals/results/`.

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
tests/test_core.py      unit tests for chunking, fusion and metrics
```

## Design choices

| Decision | Choice | Reason |
| --- | --- | --- |
| Database | PostgreSQL with pgvector | One store for vectors, keywords and metadata |
| Chunking | By heading, capped at about 1,400 characters | Docs are written in sections; a chunk with its heading path is easy to cite |
| Retrieval | Keyword and vector search merged | Product names and error codes need exact match; how to questions need meaning |
| Reranking | Cross encoder over the top 30 | A cheap way to lift the right chunk into the top 5, and its effect is measured |
| Generation | One hosted model behind a thin interface | The model can be swapped and compared on cost and quality |
| Evaluation | Scorer in the repository, run in GitHub Actions | A change that hurts retrieval is visible on the next push |

## Test set

`evals/questions.jsonl` holds 30 questions: 26 paired with the documentation pages that answer them, and 4 the corpus cannot answer, to test refusal. The plan is to grow it to 80.

## Next steps

- Run the four way comparison and the answer evaluation, and publish the full table
- Grow the test set to 80 questions with harder cases: questions that span two pages, renamed features, things with no Fabric equivalent
- Check a sample of judged answers by hand and report how often the judge agreed
- Deploy a public demo with caching and a daily request cap

## Sources and licence

The documentation comes from [MicrosoftDocs/fabric-docs](https://github.com/MicrosoftDocs/fabric-docs) and [MicrosoftDocs/azure-docs](https://github.com/MicrosoftDocs/azure-docs), which Microsoft publishes under the Creative Commons Attribution 4.0 licence. This repository holds no copy of that text; it is downloaded at ingest time.
