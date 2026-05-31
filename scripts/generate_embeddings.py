#!/usr/bin/env python3
"""Generate embeddings for games missing vectors and store them in `public.games`.

This script attempts to initialize an embeddings model in this order:
 1. Use `AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME` + `AZURE_OPENAI_ENDPOINT` + `AZURE_OPENAI_API_KEY` via `langchain_openai.OpenAIEmbeddings`.
 2. (Not implemented) You can extend to support `OPENAI_API_KEY` + OpenAI REST directly.

Usage:
  - Set embedding env vars (example using Azure OpenAI):
      AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME=text-embedding-3-small
      AZURE_OPENAI_ENDPOINT=https://<your-azure-endpoint>.openai.azure.com
      AZURE_OPENAI_API_KEY=<your-key>
  - Ensure `CONNECTION_STRING` or `DATABASE_URL` is set in `.env`.
  - Install dependencies: `pip install python-dotenv langchain-openai psycopg2-binary`
  - Run: `python scripts/generate_embeddings.py --batch 50`

The script will update rows in batches and print progress.
"""
from __future__ import annotations

import os
import sys
import time
import argparse
from typing import Optional, List

from dotenv import load_dotenv
load_dotenv(override=True)

# Ensure project root on path
root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if root not in sys.path:
    sys.path.insert(0, root)

from scripts.ingest_upsert import get_conn


def get_azure_embeddings_model():
    try:
        from langchain_openai import OpenAIEmbeddings
    except Exception:
        return None

    deployment = os.environ.get('AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME') or os.environ.get('AZURE_OPENAI_EMBEDDING_DEPLOYMENT')
    # allow a separate endpoint for embeddings; fall back to AZURE_OPENAI_ENDPOINT for compatibility
    endpoint = os.environ.get('AZURE_OPENAI_EMBEDDING_ENDPOINT') or os.environ.get('AZURE_OPENAI_ENDPOINT')
    api_key = os.environ.get('AZURE_OPENAI_API_KEY')
    # Preserve endpoint as provided; Foundry endpoints may require /openai/v1.
    if endpoint:
        endpoint = endpoint.rstrip('/')
    if not (deployment and endpoint and api_key):
        return None

    try:
        print(f"Using embedding endpoint: {endpoint}")
        return OpenAIEmbeddings(base_url=endpoint, api_key=api_key, model=deployment)
    except Exception:
        import traceback
        print("Failed to initialize OpenAIEmbeddings:")
        traceback.print_exc()
        return None


def embed_texts(model, texts: List[str]) -> Optional[List[List[float]]]:
    if model is None:
        return None
    try:
        # langchain OpenAIEmbeddings has embed_documents / embed_query
        return [list(v) for v in model.embed_documents(texts)]
    except Exception:
        import traceback
        print("embed_documents failed, trying embed_query; error:")
        traceback.print_exc()
        try:
            return [list(model.embed_query(t)) for t in texts]
        except Exception:
            print("embed_query also failed:")
            traceback.print_exc()
            return None


def update_embeddings_batch(conn, rows):
    with conn.cursor() as cur:
        for row in rows:
            gid = row[0]
            steam_app_id = row[1]
            embedding = row[2]
            # embedding expected as Python list
            cur.execute(
                "update public.games set embedding = %s where id = %s",
                (embedding, gid),
            )
    conn.commit()


def main(batch: int = 50, pause: float = 0.1):
    model = get_azure_embeddings_model()
    if model is None:
        print("No embeddings model configured. Set AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME, AZURE_OPENAI_ENDPOINT, and AZURE_OPENAI_API_KEY in your environment.")
        sys.exit(1)

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("select id, steam_app_id, coalesce(description,'') as txt from public.games where embedding is null order by id limit %s", (batch,))
            candidates = cur.fetchall()

        if not candidates:
            print("No rows without embeddings found.")
            return

        texts = [row[2] or str(row[1]) for row in candidates]
        print(f"Generating {len(texts)} embeddings...")
        vectors = embed_texts(model, texts)
        if not vectors:
            print("Embedding generation failed.")
            return

        # prepare rows with vector data
        rows_to_update = []
        for (rid, steam_app_id, _), vec in zip(candidates, vectors):
            rows_to_update.append((rid, steam_app_id, vec))

        update_embeddings_batch(conn, rows_to_update)
        print(f"Updated {len(rows_to_update)} rows with embeddings.")
    finally:
        conn.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', type=int, default=50, help='Batch size for embedding generation')
    args = parser.parse_args()
    main(batch=args.batch)
