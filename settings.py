"""Configuration, read from environment variables so no secret lives in the repo."""
import os

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/assistant")

# Embedding model for vector search. 384 dimensions, small enough to run on a laptop CPU.
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
EMBED_DIM = int(os.getenv("EMBED_DIM", "384"))

# Cross encoder that rescores the merged candidates against the question.
RERANK_MODEL = os.getenv("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")

# Any provider that speaks the OpenAI style chat completions API.
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
# Sampling temperature. Set LLM_TEMPERATURE=none for models that only accept their default.
LLM_TEMPERATURE = None if os.getenv("LLM_TEMPERATURE", "0").strip().lower() in ("", "none") else float(os.getenv("LLM_TEMPERATURE", "0"))

# Prices in US dollars per million tokens, used only to report cost per question.
PRICE_IN = float(os.getenv("LLM_PRICE_IN", "0"))
PRICE_OUT = float(os.getenv("LLM_PRICE_OUT", "0"))

TOP_K = int(os.getenv("TOP_K", "5"))          # chunks handed to the model
POOL = int(os.getenv("POOL", "30"))           # candidates fetched from each search before merging
