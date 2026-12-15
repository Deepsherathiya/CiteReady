"""Phase 0 smoke test for the Gemini API.

Checks three things the later phases depend on:
  1. the LLM model name works,
  2. structured (JSON-schema) output comes back and validates with Pydantic,
  3. the embedding model accepts query/document task types, and what the vector size is.

Run:  .venv\\Scripts\\python scripts\\check_gemini.py
Needs GEMINI_API_KEY in .env (copy .env.example).
"""

import os
import sys

import numpy as np
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

load_dotenv()

KEY = os.getenv("GEMINI_API_KEY")
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")

if not KEY:
    sys.exit("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")

client = genai.Client(api_key=KEY)


class Verdict(BaseModel):
    answers_query_directly: bool
    reason: str


print(f"1) LLM structured output with {MODEL} ...")
resp = client.models.generate_content(
    model=MODEL,
    contents="Query: 'what is cosine similarity'. Passage: 'Cosine similarity measures the angle "
    "between two vectors.' Does the passage answer the query directly?",
    config=types.GenerateContentConfig(
        temperature=0.2,
        response_mime_type="application/json",
        response_schema=Verdict,
    ),
)
v = Verdict.model_validate_json(resp.text)
print(f"   ok -> {v}")

print(f"2) Embeddings with {EMBED_MODEL} (task types) ...")
q = client.models.embed_content(
    model=EMBED_MODEL,
    contents=["what is cosine similarity"],
    config=types.EmbedContentConfig(task_type="RETRIEVAL_QUERY"),
)
d = client.models.embed_content(
    model=EMBED_MODEL,
    contents=[
        "Definition: Cosine similarity measures the angle between two vectors.",
        "Pricing: Our plans start at $10 per month.",
    ],
    config=types.EmbedContentConfig(task_type="RETRIEVAL_DOCUMENT"),
)
qv = np.array(q.embeddings[0].values)
dv = np.array([e.values for e in d.embeddings])
sims = dv @ qv / (np.linalg.norm(dv, axis=1) * np.linalg.norm(qv))
print(f"   ok -> dim={qv.shape[0]}, cosine(relevant)={sims[0]:.3f}, cosine(irrelevant)={sims[1]:.3f}")

print("\nAll checks passed.")
