"""HTTP API. Run with: uvicorn api.main:app --reload"""
from __future__ import annotations

import psycopg
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import settings
from generation.answer import answer
from retrieval.search import MODES, retrieve

app = FastAPI(title="Synapse to Fabric migration assistant")


class Query(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    mode: str = "hybrid_rerank"


def check(mode: str) -> None:
    if mode not in MODES:
        raise HTTPException(status_code=422, detail=f"mode must be one of {list(MODES)}")


@app.get("/health")
def health() -> dict:
    with psycopg.connect(settings.DATABASE_URL) as conn:
        chunks = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        snapshots = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    return {"status": "ok", "chunks": chunks, "snapshots": snapshots}


@app.post("/search")
def search(query: Query) -> dict:
    check(query.mode)
    with psycopg.connect(settings.DATABASE_URL) as conn:
        chunks = retrieve(conn, query.question, query.mode)
    return {"results": [{k: c[k] for k in ("title", "heading", "url", "path", "body", "score")} for c in chunks]}


@app.post("/ask")
def ask(query: Query) -> dict:
    check(query.mode)
    try:
        with psycopg.connect(settings.DATABASE_URL) as conn:
            return answer(conn, query.question, query.mode)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
