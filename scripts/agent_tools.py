import os
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import List, Optional

from dotenv import load_dotenv
from langchain_openai import OpenAIEmbeddings

load_dotenv()

# Import the ingestion helper we added earlier
from scripts.ingest_upsert import get_conn, upsert_game
from scripts.steam_recommender import _extract_price_text, _steam_app_details, _steam_review_summary


_ADULT_TERMS = [
    "nsfw",
    "sex",
    "sexual",
    "nude",
    "nudity",
    "erotic",
    "fetish",
    "hentai",
    "sensual",
    "dating action",
    "giantess",
    "adult",
]


def _is_family_friendly(text: str) -> bool:
    lowered = (text or "").lower()
    return not any(term in lowered for term in _ADULT_TERMS)


def _expand_similarity_query(query_text: str) -> str:
    lowered = query_text.lower()
    extras: list[str] = []

    if any(term in lowered for term in ["gf", "girlfriend", "partner", "wife", "couple", "together"]):
        extras.append("local co-op couch co-op multiplayer two player cooperative")
    if any(term in lowered for term in ["story", "story telling", "storytelling", "narrative", "plot"]):
        extras.append("story rich narrative adventure dialog choices")
    if any(term in lowered for term in ["not too hard", "easy", "casual", "relax", "chill", "cozy"]):
        extras.append("easy casual cozy relaxing approachable")
    if any(term in lowered for term in ["one session", "short", "single session", "quick"]):
        extras.append("short session bite-sized shorter playtime")

    if extras:
        return f"{query_text} {' '.join(extras)}"
    return query_text


def upsert_game_tool(
    steam_app_id: int,
    name: str,
    genre: str = "",
    tags: Optional[List[str]] = None,
    description: str | None = None,
    embedding: Optional[List[float]] = None,
    embedding_model: Optional[str] = None,
    source: str = "agent",
) -> str:
    """Upsert a game into the `public.games` table and return a short status string.

    This function is intended to be used as a callable tool by the agent. Keep the
    return value short and textual so the agent can surface it to the user.
    """
    conn = get_conn()
    try:
        row_id = upsert_game(
            conn,
            steam_app_id=steam_app_id,
            name=name,
            genre=genre,
            tags=tags,
            description=description,
            embedding=embedding,
            embedding_model=embedding_model,
            source=source,
        )
        return f"Upserted game {name} (steam_app_id={steam_app_id}) as row id {row_id}."
    except Exception as e:
        return f"Failed to upsert game {name} (steam_app_id={steam_app_id}): {e}"
    finally:
        try:
            conn.close()
        except Exception:
            pass


@lru_cache(maxsize=1)
def _get_embeddings_model() -> OpenAIEmbeddings | None:
    deployment = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME") or os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT")
    endpoint = os.environ.get("AZURE_OPENAI_EMBEDDING_ENDPOINT") or os.environ.get("AZURE_OPENAI_ENDPOINT")
    api_key = os.environ.get("AZURE_OPENAI_EMBEDDING_API_KEY") or os.environ.get("AZURE_OPENAI_API_KEY")

    if not (deployment and endpoint and api_key):
        return None

    return OpenAIEmbeddings(base_url=endpoint, api_key=api_key, model=deployment)


def search_similar_games_tool(query_text: str, limit: int = 5) -> str:
    """Recommend games by vector similarity for natural-language preferences or similar-game requests."""
    model = _get_embeddings_model()
    if model is None:
        return "Embedding search is not configured. Set AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME, AZURE_OPENAI_EMBEDDING_ENDPOINT, and AZURE_OPENAI_EMBEDDING_API_KEY (or AZURE_OPENAI_API_KEY)."

    expanded_query = _expand_similarity_query(query_text)
    query_vector = model.embed_query(expanded_query)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                select steam_app_id, name, genre, description,
                       1 - (embedding <=> %s::extensions.vector(1536)) as similarity
                from public.games
                where embedding is not null
                order by embedding <=> %s::extensions.vector(1536)
                limit %s;
                """,
                (query_vector, query_vector, limit),
            )
            rows = cur.fetchall()

        rows = [row for row in rows if _is_family_friendly(" ".join(str(part or "") for part in row[1:4]))]

        if not rows:
            return f"No embedded games found for similarity search: {query_text}"

        app_ids = [steam_app_id for steam_app_id, *_ in rows if steam_app_id]
        metadata_lookup: dict[int, tuple[str, str]] = {}
        with ThreadPoolExecutor(max_workers=5) as pool:
            future_map = {pool.submit(_steam_app_details, int(appid)): int(appid) for appid in app_ids}
            for future in future_map:
                appid = future_map[future]
                details_response = future.result()
                details = details_response.get(str(appid), {}).get("data", {}) if isinstance(details_response, dict) else {}
                price_text = _extract_price_text({}, details)
                review_score = _steam_review_summary(appid, str(appid))
                metadata_lookup[appid] = (price_text, review_score)

        lines = [f"Similar games for: {query_text}"]
        for index, (steam_app_id, name, genre, description, similarity) in enumerate(rows, start=1):
            genre_text = genre or "Genre unavailable"
            summary = (description or "").strip()
            if summary:
                summary = summary[:120]
            else:
                summary = "No description available"

            price_text, review_score = metadata_lookup.get(int(steam_app_id), ("N/A", "Review unavailable")) if steam_app_id else ("N/A", "Review unavailable")

            lines.append(
                f"{index}) {name} | Price: {price_text} | Review: {review_score} | Similarity: {round(float(similarity), 3)} | Genre: {genre_text} | {summary}"
            )
        return "\n".join(lines)
    except Exception as exc:
        return f"Similarity search failed: {exc}"
    finally:
        try:
            conn.close()
        except Exception:
            pass
