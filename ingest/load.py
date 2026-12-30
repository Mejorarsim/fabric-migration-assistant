"""Load public Microsoft documentation into PostgreSQL.

Steps: sparse clone the docs repositories, clean each markdown page, split it along
its headings, and store the chunks with a full text index. With --embed, also store
a vector per chunk for semantic search (needs the pgvector extension).

    python -m ingest.load              # keyword index only
    python -m ingest.load --embed      # keyword index and vectors
"""
from __future__ import annotations

import argparse
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import psycopg

import settings

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@dataclass(frozen=True)
class Source:
    product: str            # short label stored with every page
    repo: str               # public GitHub repository
    folders: tuple[str, ...]  # folders to check out
    strip: str              # path prefix removed to build the public URL
    url_base: str


SOURCES = (
    Source(
        product="fabric",
        repo="https://github.com/MicrosoftDocs/fabric-docs.git",
        folders=("docs/data-warehouse", "docs/data-factory", "docs/data-engineering", "docs/onelake", "docs/fundamentals"),
        strip="docs/",
        url_base="https://learn.microsoft.com/fabric/",
    ),
    Source(
        product="synapse",
        repo="https://github.com/MicrosoftDocs/azure-docs.git",
        folders=("articles/synapse-analytics",),
        strip="articles/",
        url_base="https://learn.microsoft.com/azure/",
    ),
)

SCHEMA = """
DROP TABLE IF EXISTS chunks;
DROP TABLE IF EXISTS pages;
DROP TABLE IF EXISTS meta;
CREATE TABLE pages (
    id      serial PRIMARY KEY,
    product text NOT NULL,
    path    text NOT NULL UNIQUE,
    url     text NOT NULL,
    title   text NOT NULL,
    updated text
);
CREATE TABLE chunks (
    id      serial PRIMARY KEY,
    page_id integer NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    ord     integer NOT NULL,
    heading text NOT NULL,
    body    text NOT NULL,
    tsv     tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', heading), 'A') ||
                setweight(to_tsvector('english', body), 'B')
            ) STORED
);
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);
CREATE TABLE meta (key text PRIMARY KEY, value text NOT NULL);
"""

MAX_CHARS = 1400   # upper size of one chunk body
MIN_CHARS = 200    # sections shorter than this are merged into the next one

FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
HEADING = re.compile(r"^(#{1,4})\s+(.*?)\s*#*\s*$")
SKIP_PARTS = {"includes", "media", "breadcrumb"}


# ---------- cleaning and chunking (pure functions, covered by tests) ----------

def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Return the front matter fields we use and the markdown without the front matter."""
    match = FRONT_MATTER.match(text)
    if not match:
        return {}, text
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t", "-")):
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip().strip("'\"")
    return fields, text[match.end():]


def clean_markdown(text: str) -> str:
    """Remove docs platform syntax that carries no meaning for a reader."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"\[!INCLUDE\s*\[[^\]]*\]\([^)]*\)\]", "", text)
    text = re.sub(r":::image.*?:::", "", text, flags=re.S)
    text = re.sub(r"^:::.*$", "", text, flags=re.M)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)                 # images
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)             # links keep their words
    text = re.sub(r"^>\s*\[!(\w+)\]\s*$", lambda m: f"{m.group(1).title()}:", text, flags=re.M)
    text = re.sub(r"^>\s?", "", text, flags=re.M)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_sections(markdown: str) -> list[tuple[list[str], str]]:
    """Split on headings. Returns (heading path, body) pairs. Ignores '#' inside code fences."""
    sections: list[tuple[list[str], str]] = []
    path: list[str] = []
    lines: list[str] = []
    in_fence = False

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body:
            sections.append((list(path), body))
        lines.clear()

    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        match = None if in_fence else HEADING.match(line)
        if match:
            flush()
            level = len(match.group(1))
            del path[level - 1:]
            while len(path) < level - 1:
                path.append("")
            path.append(match.group(2))
        else:
            lines.append(line)
    flush()
    return sections


def pack(body: str, limit: int = MAX_CHARS) -> list[str]:
    """Split a long body on blank lines so no piece exceeds the limit (single huge paragraphs are cut)."""
    pieces: list[str] = []
    current = ""
    for para in re.split(r"\n\s*\n", body):
        while len(para) > limit:
            pieces.append(para[:limit])
            para = para[limit:]
        if current and len(current) + len(para) + 2 > limit:
            pieces.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        pieces.append(current)
    return pieces


def chunk_page(title: str, markdown: str) -> list[tuple[str, str]]:
    """Turn one cleaned page into (heading path, body) chunks."""
    chunks: list[tuple[str, str]] = []
    carry = ""
    for path, body in split_sections(markdown):
        parts = [title] + [p for p in path if p and p != title]
        heading = " > ".join(parts)
        if carry:
            body = f"{carry}\n\n{body}"
            carry = ""
        if len(body) < MIN_CHARS:
            carry = body
            continue
        chunks.extend((heading, piece) for piece in pack(body) if len(piece.strip()) >= 20)
    if carry:
        if chunks:
            heading, last = chunks[-1]
            chunks[-1] = (heading, f"{last}\n\n{carry}")
        else:
            chunks.append((title, carry))
    return chunks


# ---------- loading ----------

def fetch(source: Source) -> tuple[Path, str]:
    """Sparse, shallow clone of one docs repository. Returns its folder and the commit date."""
    target = DATA_DIR / source.product
    if not target.exists():
        DATA_DIR.mkdir(exist_ok=True)
        subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse", source.repo, str(target)], check=True)
        subprocess.run(["git", "-C", str(target), "sparse-checkout", "set", *source.folders], check=True)
    stamp = subprocess.run(["git", "-C", str(target), "log", "-1", "--format=%H %cs"], check=True, capture_output=True, text=True).stdout.strip()
    return target, stamp


def iter_pages(source: Source, root: Path):
    for folder in source.folders:
        for file in sorted((root / folder).rglob("*.md")):
            rel = file.relative_to(root).as_posix()
            if SKIP_PARTS & set(rel.split("/")) or file.name.lower() in {"toc.md", "index.md"}:
                continue
            fields, body = parse_front_matter(file.read_text(encoding="utf-8", errors="replace"))
            if fields.get("redirect_url"):
                continue
            body = clean_markdown(body)
            first = re.search(r"^#\s+(.*)$", body, flags=re.M)
            title = fields.get("title") or (first.group(1) if first else file.stem)
            short = rel[len(source.strip):] if rel.startswith(source.strip) else rel
            yield {
                "product": source.product,
                "path": f"{source.product}/{short}",
                "url": source.url_base + short[:-3],
                "title": title,
                "updated": fields.get("ms.date"),
                "chunks": chunk_page(title, body),
            }


def load(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA)
    for source in SOURCES:
        root, stamp = fetch(source)
        conn.execute("INSERT INTO meta VALUES (%s, %s)", (f"snapshot_{source.product}", stamp))
        pages = chunks = 0
        for page in iter_pages(source, root):
            if not page["chunks"]:
                continue
            page_id = conn.execute(
                "INSERT INTO pages (product, path, url, title, updated) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (page["product"], page["path"], page["url"], page["title"], page["updated"]),
            ).fetchone()[0]
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO chunks (page_id, ord, heading, body) VALUES (%s, %s, %s, %s)",
                    [(page_id, i, heading, body) for i, (heading, body) in enumerate(page["chunks"])],
                )
            pages += 1
            chunks += len(page["chunks"])
        print(f"{source.product}: {pages} pages, {chunks} chunks, snapshot {stamp}")
    conn.commit()


def embed(conn: psycopg.Connection, batch: int = 64) -> None:
    """Add one vector per chunk. Needs the pgvector extension and downloads the embedding model."""
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(settings.EMBED_MODEL)
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute(f"ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding vector({settings.EMBED_DIM})")
    rows = conn.execute("SELECT id, heading || E'\\n' || body FROM chunks WHERE embedding IS NULL ORDER BY id").fetchall()
    for start in range(0, len(rows), batch):
        part = rows[start:start + batch]
        vectors = model.encode([text for _, text in part], normalize_embeddings=True)
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE chunks SET embedding = %s::vector WHERE id = %s",
                [("[" + ",".join(f"{x:.6f}" for x in vec) + "]", cid) for (cid, _), vec in zip(part, vectors)],
            )
        conn.commit()
        print(f"embedded {min(start + batch, len(rows))} of {len(rows)}", end="\r")
    conn.execute("CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops)")
    conn.commit()
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--embed", action="store_true", help="also compute vectors (needs pgvector)")
    parser.add_argument("--embed-only", action="store_true", help="keep the loaded pages, only add missing vectors")
    args = parser.parse_args()
    with psycopg.connect(settings.DATABASE_URL) as conn:
        if not args.embed_only:
            load(conn)
        if args.embed or args.embed_only:
            embed(conn)


if __name__ == "__main__":
    main()
