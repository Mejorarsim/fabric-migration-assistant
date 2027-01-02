"""Answer a question from retrieved chunks, with citations and an explicit refusal."""
from __future__ import annotations

import re
import time

import httpx
import psycopg

import settings
from retrieval.search import retrieve

REFUSAL = "I can't answer that from the documentation I have."

SYSTEM = f"""You answer questions about moving from Azure Synapse to Microsoft Fabric.
Use only the numbered sources in the user message. Rules:
1. Every factual sentence ends with the number of the source that supports it, like [2].
2. Do not use knowledge that is not in the sources.
3. If the sources do not contain the answer, reply with exactly this sentence and nothing else: {REFUSAL}
4. Be concise. Prefer short paragraphs or a short list."""


def build_prompt(question: str, chunks: list[dict]) -> str:
    sources = "\n\n".join(f"[{i}] {c['heading']}\n{c['body']}" for i, c in enumerate(chunks, start=1))
    return f"Sources:\n\n{sources}\n\nQuestion: {question}"


def is_refusal(text: str) -> bool:
    return REFUSAL.lower()[:30] in text.lower()


def cited_numbers(text: str) -> list[int]:
    return sorted({int(n) for n in re.findall(r"\[(\d+)\]", text)})


def chat(messages: list[dict], temperature: float | None = settings.LLM_TEMPERATURE) -> tuple[str, dict]:
    """One call to an OpenAI style chat completions endpoint. Returns the text and token usage."""
    if not settings.LLM_API_KEY or not settings.LLM_MODEL:
        raise RuntimeError("Set LLM_API_KEY and LLM_MODEL to generate answers.")
    response = httpx.post(
        f"{settings.LLM_BASE_URL.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {settings.LLM_API_KEY}"},
        json={"model": settings.LLM_MODEL, "messages": messages, **({} if temperature is None else {"temperature": temperature})},
        timeout=60,
    )
    response.raise_for_status()
    data = response.json()
    return data["choices"][0]["message"]["content"].strip(), data.get("usage", {})


def cost_of(usage: dict) -> float:
    return (usage.get("prompt_tokens", 0) * settings.PRICE_IN + usage.get("completion_tokens", 0) * settings.PRICE_OUT) / 1_000_000


def answer(conn: psycopg.Connection, question: str, mode: str = "hybrid_rerank") -> dict:
    started = time.perf_counter()
    chunks = retrieve(conn, question, mode)
    if not chunks:
        return {"answer": REFUSAL, "refused": True, "sources": [], "seconds": time.perf_counter() - started, "usage": {}, "cost": 0.0}
    text, usage = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": build_prompt(question, chunks)}])
    used = set(cited_numbers(text))
    sources = [
        {"n": i, "title": c["title"], "heading": c["heading"], "url": c["url"], "path": c["path"], "body": c["body"], "cited": i in used}
        for i, c in enumerate(chunks, start=1)
    ]
    return {
        "answer": text,
        "refused": is_refusal(text),
        "sources": sources,
        "seconds": round(time.perf_counter() - started, 3),
        "usage": usage,
        "cost": cost_of(usage),
    }
