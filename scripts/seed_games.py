#!/usr/bin/env python3
"""Seed the `public.games` table from Steam store searches.

Behavior:
- Runs a set of Steam store search queries to gather candidate games.
- Fetches app details for each candidate.
- Optionally generates embeddings if an embedding deployment is configured.
- Upserts each game into `public.games` using `upsert_game` helper.

Usage:
  pip install python-dotenv requests
  # set CONNECTION_STRING in .env (already present)
  python scripts/seed_games.py --limit 50
"""
from __future__ import annotations

import argparse
import time
from typing import List

import requests
from dotenv import load_dotenv

load_dotenv(override=True)

import os
import sys

# Ensure project root is on sys.path so 'scripts' package imports work under various runners
root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if root not in sys.path:
    sys.path.insert(0, root)

from scripts.ingest_upsert import get_conn, upsert_game

try:
    # try to use embedding model if available
    from langchain_openai import OpenAIEmbeddings
    EMBEDDING_AVAILABLE = True
except Exception:
    OpenAIEmbeddings = None
    EMBEDDING_AVAILABLE = False


def steam_store_search(term: str) -> List[dict]:
    resp = requests.get(
        f"https://store.steampowered.com/api/storesearch/?term={term}&l=english&cc=us",
        headers={"User-Agent": "steam-seeder/1.0"},
        timeout=30,
    )
    data = resp.json()
    return data.get("items", [])


def steam_app_details(appid: int) -> dict:
    resp = requests.get(
        f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english&cc=us",
        headers={"User-Agent": "steam-seeder/1.0"},
        timeout=30,
    )
    data = resp.json()
    return data.get(str(appid), {})


def build_description(app_item: dict, details: dict) -> str:
    result = details.get("data", {}) if details else {}
    desc = result.get("short_description") or result.get("about_the_game") or app_item.get("name", "")
    genres = ", ".join(g.get("description", "") for g in result.get("genres", []) or [])
    categories = ", ".join(c.get("description", "") for c in result.get("categories", []) or [])
    parts = [app_item.get("name", ""), desc, genres, categories]
    return " \n".join(p for p in parts if p)


def get_embeddings_model():
    try:
        deployment = __import__('os').environ.get('AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME')
        if not deployment:
            return None
        return OpenAIEmbeddings(
            base_url=__import__('os').environ.get('AZURE_OPENAI_ENDPOINT'),
            api_key=__import__('os').environ.get('AZURE_OPENAI_API_KEY'),
            model=deployment,
        )
    except Exception:
        return None


def maybe_embed(text: str, model) -> List[float] | None:
    if model is None:
        return None
    try:
        return list(model.embed_query(text))
    except Exception:
        return None


def seed(limit: int = 50):
    # Broaden queries: common tags plus letters and numbers to surface many distinct games
    tags = [
        "popular games",
        "top sellers",
        "cozy games",
        "story rich games",
        "indie games",
        "narrative adventure games",
        "action",
        "adventure",
        "rpg",
        "strategy",
        "shooter",
        "simulation",
        "casual",
        "puzzle",
        "multiplayer",
        "sports",
        "racing",
    ]

    letters = [chr(c) for c in range(ord('a'), ord('z') + 1)] + [str(d) for d in range(0, 10)]
    queries = tags + letters

    model = get_embeddings_model() if EMBEDDING_AVAILABLE else None

    conn = get_conn()
    seen = set()
    inserted = 0

    try:
        for q in queries:
            if inserted >= limit:
                break
            items = steam_store_search(q)
            for item in items:
                if inserted >= limit:
                    break
                appid = item.get("id")
                name = item.get("name")
                if not appid or not name:
                    continue
                if appid in seen:
                    continue
                seen.add(appid)

                details = steam_app_details(appid)
                description = build_description(item, details)
                embedding = maybe_embed(description, model)

                try:
                    row_id = upsert_game(
                        conn,
                        steam_app_id=appid,
                        name=name,
                        genre=(details.get('data', {}).get('genres', [{}])[0].get('description') if details.get('data') else None),
                        tags=None,
                        description=description,
                        embedding=embedding,
                        embedding_model=(model.__class__.__name__ if model else None),
                        source='seed',
                    )
                    print(f"Upserted {name} ({appid}) -> id {row_id}")
                    inserted += 1
                except Exception as e:
                    print(f"Failed to upsert {name} ({appid}): {e}")

                time.sleep(0.3)
    finally:
        conn.close()

    print(f"Seed complete, inserted/updated: {inserted}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=int, default=50, help='Max games to seed')
    args = parser.parse_args()
    seed(args.limit)
