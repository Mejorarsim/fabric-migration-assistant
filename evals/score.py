"""Score the system against the test set.

    python -m evals.score --modes keyword                 # retrieval only, no models needed
    python -m evals.score                                 # retrieval for all four setups
    python -m evals.score --answers --modes hybrid_rerank # also score generated answers

Retrieval is scored on answerable questions: is a chunk from an expected page in the
top 5 (hit rate), and how high does the first one rank (mean reciprocal rank).
Answers are scored on groundedness (a judge model counts supported claims) and on
whether the system refuses the questions the documentation cannot answer.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg

import settings
from retrieval.search import MODES, retrieve

HERE = Path(__file__).resolve().parent
JUDGE = """You check whether an answer is supported by its sources.
Split the answer into factual claims. Count how many are directly supported by the sources.
Reply with JSON only: {"claims": <number>, "supported": <number>}"""


# ---------- metrics (pure functions, covered by tests) ----------

def first_hit_rank(retrieved_paths: list[str], expected: list[str]) -> int | None:
    """Rank (starting at 1) of the first retrieved chunk that comes from an expected page."""
    wanted = set(expected)
    for rank, path in enumerate(retrieved_paths, start=1):
        if path in wanted:
            return rank
    return None


def hit_at_k(rank: int | None, k: int) -> bool:
    return rank is not None and rank <= k


def reciprocal_rank(rank: int | None) -> float:
    return 0.0 if rank is None else 1.0 / rank


def summarise_retrieval(ranks: list[int | None], k: int = 5) -> dict:
    n = len(ranks)
    return {
        "questions": n,
        f"hit_at_{k}": round(sum(hit_at_k(r, k) for r in ranks) / n, 3) if n else 0.0,
        "mrr": round(sum(reciprocal_rank(r) for r in ranks) / n, 3) if n else 0.0,
    }


def load_questions(path: Path = HERE / "questions.jsonl") -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------- runs ----------

def score_retrieval(conn: psycopg.Connection, questions: list[dict], mode: str, depth: int = 10) -> dict:
    ranks, timings, misses = [], [], []
    for q in questions:
        if not q["answerable"]:
            continue
        started = time.perf_counter()
        chunks = retrieve(conn, q["question"], mode, top_k=depth)
        timings.append(time.perf_counter() - started)
        rank = first_hit_rank([c["path"] for c in chunks], q["expected"])
        ranks.append(rank)
        if not hit_at_k(rank, 5):
            misses.append({"id": q["id"], "question": q["question"], "rank": rank, "got": [c["path"] for c in chunks[:3]]})
    summary = summarise_retrieval(ranks)
    summary["median_seconds"] = round(statistics.median(timings), 3) if timings else 0.0
    summary["misses"] = misses
    return summary


def score_answers(conn: psycopg.Connection, questions: list[dict], mode: str) -> dict:
    from generation.answer import answer, chat

    claims = supported = refused_right = unanswerable = wrongly_refused = 0
    seconds, costs, rows = [], [], []
    for q in questions:
        result = answer(conn, q["question"], mode)
        seconds.append(result["seconds"])
        costs.append(result["cost"])
        row = {"id": q["id"], "refused": result["refused"], "answer": result["answer"]}
        if not q["answerable"]:
            unanswerable += 1
            refused_right += result["refused"]
        elif result["refused"]:
            wrongly_refused += 1
        else:
            sources = "\n\n".join(f"[{s['n']}] {s['body']}" for s in result["sources"])
            verdict, _ = chat([
                {"role": "system", "content": JUDGE},
                {"role": "user", "content": f"Sources:\n{sources}\n\nAnswer:\n{result['answer']}"},
            ])
            try:
                parsed = json.loads(verdict[verdict.index("{"): verdict.rindex("}") + 1])
                claims += int(parsed["claims"])
                supported += int(parsed["supported"])
                row["judge"] = parsed
            except (ValueError, KeyError):
                row["judge"] = "unreadable"
        rows.append(row)
    answerable = len(questions) - unanswerable
    return {
        "groundedness": round(supported / claims, 3) if claims else None,
        "refusal_rate_unanswerable": round(refused_right / unanswerable, 3) if unanswerable else None,
        "wrongly_refused": f"{wrongly_refused} of {answerable}",
        "median_seconds": round(statistics.median(seconds), 3),
        "mean_cost_usd": round(statistics.mean(costs), 5),
        "rows": rows,
    }


def as_table(results: dict) -> str:
    lines = ["| Setup | Questions | Hit rate at 5 | MRR | Median seconds |", "| --- | --- | --- | --- | --- |"]
    for mode, r in results["retrieval"].items():
        lines.append(f"| {mode} | {r['questions']} | {r['hit_at_5']:.3f} | {r['mrr']:.3f} | {r['median_seconds']:.3f} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--modes", nargs="+", default=list(MODES), choices=MODES)
    parser.add_argument("--answers", action="store_true", help="also generate and judge answers (needs a model key)")
    args = parser.parse_args()

    questions = load_questions()
    results: dict = {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "retrieval": {}, "answers": {}}
    with psycopg.connect(settings.DATABASE_URL) as conn:
        results["snapshots"] = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        for mode in args.modes:
            results["retrieval"][mode] = score_retrieval(conn, questions, mode)
            if args.answers:
                results["answers"][mode] = score_answers(conn, questions, mode)

    out = HERE / "results" / f"{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(as_table(results))
    for mode, r in results["answers"].items():
        print(f"\n{mode} answers: groundedness {r['groundedness']}, refusals on unanswerable {r['refusal_rate_unanswerable']}, "
              f"wrongly refused {r['wrongly_refused']}, median {r['median_seconds']}s, mean cost ${r['mean_cost_usd']}")
    print(f"\nSaved {out.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
