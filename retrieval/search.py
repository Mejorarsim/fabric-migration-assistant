"""Retrieval: keyword search, vector search, a merge of the two, and reranking.

Four modes, which are also the four rows of the evaluation table:
    keyword         PostgreSQL full text search
    vector          cosine similarity over chunk embeddings
    hybrid          both lists merged with reciprocal rank fusion
    hybrid_rerank   the merged list rescored by a cross encoder
"""
from __future__ import annotations

import re
from functools import lru_cache

import psycopg
from psycopg.rows import dict_row

import settings

MODES = ("keyword", "vector", "hybrid", "hybrid_rerank")
COLUMNS = "c.id, c.heading, c.body, p.path, p.url, p.title, p.product"


def to_or_query(question: str) -> str:
    """Build an OR query from the words of a question.

    Full text search matches every word by default, which returns nothing for a
    natural language question. OR keeps recall and lets ranking do the sorting.
    """
    words = re.findall(r"[A-Za-z0-9_]+", question.lower())
    return " | ".join(dict.fromkeys(words))


def reciprocal_rank_fusion(rankings: list[list[int]], k: int = 60) -> list[int]:
    """Merge ranked id lists. An item scores 1 / (k + rank) in each list it appears in."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda item: (-scores[item], item))


@lru_cache(maxsize=1)
def _embedder():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(settings.EMBED_MODEL)


@lru_cache(maxsize=1)
def _reranker():
    from sentence_transformers import CrossEncoder
    return CrossEncoder(settings.RERANK_MODEL)


def keyword_search(conn: psycopg.Connection, question: str, limit: int) -> list[dict]:
    query = to_or_query(question)
    if not query:
        return []
    sql = f"""
        SELECT {COLUMNS}, ts_rank_cd(c.tsv, q, 32) AS score
        FROM chunks c JOIN pages p ON p.id = c.page_id, to_tsquery('english', %s) q
        WHERE c.tsv @@ q
        ORDER BY score DESC, c.id
        LIMIT %s"""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, (query, limit)).fetchall()


def vector_search(conn: psycopg.Connection, question: str, limit: int) -> list[dict]:
    vector = _embedder().encode([question], normalize_embeddings=True)[0]
    literal = "[" + ",".join(f"{x:.6f}" for x in vector) + "]"
    sql = f"""
        SELECT {COLUMNS}, 1 - (c.embedding <=> %s::vector) AS score
        FROM chunks c JOIN pages p ON p.id = c.page_id
        WHERE c.embedding IS NOT NULL
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s"""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, (literal, literal, limit)).fetchall()


def rerank(question: str, candidates: list[dict]) -> list[dict]:
    if not candidates:
        return []
    scores = _reranker().predict([(question, f"{c['heading']}\n{c['body']}") for c in candidates])
    ranked = sorted(zip(candidates, scores), key=lambda pair: -float(pair[1]))
    return [dict(c, score=float(s)) for c, s in ranked]


def retrieve(conn: psycopg.Connection, question: str, mode: str = "hybrid_rerank",
             top_k: int | None = None, pool: int | None = None) -> list[dict]:
    """Return the best chunks for a question, best first."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    top_k = top_k or settings.TOP_K
    pool = pool or settings.POOL
    if mode == "keyword":
        return keyword_search(conn, question, top_k)
    if mode == "vector":
        return vector_search(conn, question, top_k)

    by_keyword = keyword_search(conn, question, pool)
    by_vector = vector_search(conn, question, pool)
    by_id = {c["id"]: c for c in by_keyword + by_vector}
    merged = [by_id[i] for i in reciprocal_rank_fusion([[c["id"] for c in by_keyword], [c["id"] for c in by_vector]])]
    if mode == "hybrid":
        return merged[:top_k]
    return rerank(question, merged[:pool])[:top_k]
