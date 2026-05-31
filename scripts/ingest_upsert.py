#!/usr/bin/env python3
"""Simple ingestion/upsert script for `public.games` table.

Usage:
  - Set `SUPABASE_DB_URL` in your environment (Postgres connection string).
  - Run: `python scripts/ingest_upsert.py` to execute a small smoke test.

This script provides `upsert_game` which inserts or updates a game row by `steam_app_id`.
If an `embedding` list is provided, it will store it in the `embedding` vector column.
"""
import os
import sys
from typing import List, Optional

import psycopg
from dotenv import load_dotenv


load_dotenv()


def get_conn():
    db_url = os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")
    if not db_url:
        print("Set SUPABASE_DB_URL (or DATABASE_URL) to connect to the database.")
        sys.exit(1)
    return psycopg.connect(db_url)


def upsert_game(conn, steam_app_id: int, name: str, genre: str = None, tags: List[str] | None = None,
                description: str | None = None, embedding: Optional[List[float]] = None,
                embedding_model: str | None = None, source: str = "ingest") -> int:
    """Insert or update a game row. Returns the `id` of the row.

    embedding: list of floats matching your vector dimension (e.g. 1536) or None.
    """
    tags = tags or []
    with conn.cursor() as cur:
        if embedding is None:
            cur.execute(
                """
                insert into public.games (steam_app_id, name, genre, tags, description, embedding_model, source, last_seen_at)
                values (%s, %s, %s, %s, %s, %s, %s, now())
                on conflict (steam_app_id) do update
                  set name = excluded.name,
                      genre = excluded.genre,
                      tags = excluded.tags,
                      description = excluded.description,
                      embedding_model = excluded.embedding_model,
                      source = excluded.source,
                      last_seen_at = now()
                returning id;
                """,
                (steam_app_id, name, genre, tags, description, embedding_model, source),
            )
        else:
            # convert embedding list to Postgres array literal and cast to vector
            # psycopg will adapt python lists to Postgres arrays, but we need to cast
            # to the correct vector type: extensions.vector(1536)
            cur.execute(
                """
                insert into public.games (steam_app_id, name, genre, tags, description, embedding, embedding_model, source, last_seen_at)
                values (%s, %s, %s, %s, %s, %s::extensions.vector(1536), %s, %s, now())
                on conflict (steam_app_id) do update
                  set name = excluded.name,
                      genre = excluded.genre,
                      tags = excluded.tags,
                      description = excluded.description,
                      embedding = excluded.embedding,
                      embedding_model = excluded.embedding_model,
                      source = excluded.source,
                      last_seen_at = now()
                returning id;
                """,
                (steam_app_id, name, genre, tags, description, embedding, embedding_model, source),
            )

        row = cur.fetchone()
        conn.commit()
        return row[0]


def smoke_test():
    conn = get_conn()
    print("Connected. Running smoke test upsert...")
    test_appid = 1234567890123
    gid = upsert_game(conn, test_appid, "Test Game from ingest_upsert", genre="Indie", tags=["cozy","story"], description="Smoke test")
    print("Upserted row id:", gid)
    with conn.cursor() as cur:
        cur.execute("select id, steam_app_id, name, updated_at from public.games where steam_app_id = %s", (test_appid,))
        print(cur.fetchone())
    conn.close()


if __name__ == '__main__':
    smoke_test()
