from __future__ import annotations

import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Any

import requests
from dotenv import load_dotenv


load_dotenv(override=True)

STEAM_API_BASE = "https://api.steampowered.com"
STEAM_STORE_BASE = "https://store.steampowered.com"
DEFAULT_HEADERS = {"User-Agent": "steam-game-recommendator/1.0"}


def steam_api_key() -> str | None:
    return os.getenv("STEAM_WEB_API_KEY") or os.getenv("STEAM_API_KEY")


def _request_json(url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        response = requests.get(url, params=params, headers=DEFAULT_HEADERS, timeout=30)
        response.raise_for_status()
        return response.json()
    except Exception as exc:
        return {"error": str(exc)}


def _steam_api_json(path: str, params: dict[str, Any]) -> dict[str, Any]:
    api_key = steam_api_key()
    if not api_key:
        return {"error": "Steam Web API key is missing. Set STEAM_WEB_API_KEY or STEAM_API_KEY."}

    query = {"key": api_key, **params}
    return _request_json(f"{STEAM_API_BASE}{path}", query)


def _steam_store_search(term: str) -> dict[str, Any]:
    return _request_json(
        f"{STEAM_STORE_BASE}/api/storesearch/",
        {"term": term, "l": "english", "cc": "us"},
    )


def _is_base_game_result(item: dict[str, Any]) -> bool:
    if item.get("type") != "app":
        return False

    name = (item.get("name") or "").lower()
    bad_terms = ["soundtrack", "original soundtrack", "friend's pass", "friends pass", "pass", "dlc", "demo", "bundle", "edition"]
    return not any(term in name for term in bad_terms)


@lru_cache(maxsize=256)
def _steam_app_details(appid: int) -> dict[str, Any]:
    return _request_json(
        f"{STEAM_STORE_BASE}/api/appdetails",
        {"appids": appid, "l": "english", "cc": "us"},
    )


def _extract_price_text(item: dict[str, Any], details: dict[str, Any]) -> str:
    item_price = item.get("price", {}) if isinstance(item, dict) else {}
    if item_price.get("final") is not None:
        currency = item_price.get("currency", "USD")
        final_cents = item_price.get("final", 0)
        if currency == "USD":
            return f"${final_cents / 100:.2f}"
        return f"{final_cents / 100:.2f} {currency}"

    price_overview = details.get("price_overview", {}) if isinstance(details, dict) else {}
    if price_overview.get("final_formatted"):
        return price_overview["final_formatted"]
    if price_overview.get("initial_formatted"):
        return price_overview["initial_formatted"]
    if details.get("is_free") or item.get("type") == "demo":
        return "Free"
    return "N/A"


def _steam_app_detail_data(details_response: dict[str, Any], appid: int | str) -> dict[str, Any]:
    app_details = details_response.get(str(appid), {}) if isinstance(details_response, dict) else {}
    return app_details.get("data", {}) if isinstance(app_details, dict) else {}


def _format_price(data: dict[str, Any]) -> str:
    return _extract_price_text({}, data)


def _format_genres(data: dict[str, Any]) -> str:
    genres = [genre.get("description", "") for genre in data.get("genres", []) if genre.get("description")]
    if not genres:
        return "Genre unavailable"
    return ", ".join(genres[:3])


def _steam_review_summary(appid: int, title: str) -> str:
    review_data = _request_json(
        f"{STEAM_STORE_BASE}/appreviews/{appid}",
        {"json": 1, "language": "all", "purchase_type": "all", "num_per_page": 1, "filter": "all"},
    )
    if review_data.get("error"):
        return f"{title}: review score unavailable"

    query_summary = review_data.get("query_summary", {})
    total_reviews = query_summary.get("total_reviews", 0)
    total_positive = query_summary.get("total_positive", 0)
    score_desc = query_summary.get("review_score_desc", "Unknown")
    review_ratio = round((total_positive / total_reviews) * 100, 1) if total_reviews else 0
    return f"{score_desc} ({review_ratio}% positive)"


def _normalize_steam_id(steam_id: str) -> str | None:
    steam_id = steam_id.strip()
    if not steam_id:
        return None

    if steam_id.isdigit() and len(steam_id) >= 17:
        return steam_id

    if steam_id.startswith("STEAM_"):
        try:
            prefix, auth_server, account_id = steam_id.split(":")
            int(prefix.split("_")[1])
            steamid64 = 76561197960265728 + int(account_id) * 2 + int(auth_server)
            return str(steamid64)
        except (ValueError, IndexError):
            return None

    if steam_id.startswith("[U:") and steam_id.endswith("]"):
        try:
            account_id = int(steam_id.split(":")[2].rstrip("]"))
            return str(76561197960265728 + account_id)
        except (ValueError, IndexError):
            return None

    if steam_id.startswith("http://") or steam_id.startswith("https://"):
        steam_id = steam_id.rstrip("/").split("/")[-1]

    vanity_data = _steam_api_json(
        "/ISteamUser/ResolveVanityURL/v1/",
        {"vanityurl": steam_id},
    )
    return vanity_data.get("response", {}).get("steamid")


def _format_minutes(minutes: int | float | None) -> str:
    if not minutes:
        return "0h"
    return f"{round(float(minutes) / 60, 1)}h"


def _candidate_semantic_text(item: dict[str, Any], details: dict[str, Any]) -> str:
    result = _steam_app_detail_data(details, item.get("id", "")) if details else {}
    short_description = result.get("short_description", "")
    genres = ", ".join(genre.get("description", "") for genre in result.get("genres", []) if genre.get("description"))
    categories = ", ".join(category.get("description", "") for category in result.get("categories", []) if category.get("description"))
    tags = ", ".join(tag.get("description", "") for tag in result.get("tags", []) if tag.get("description"))
    return " ".join(part for part in [item.get("name", ""), short_description, genres, categories, tags] if part)


def _steam_friend_game_signal(friends: list[dict[str, Any]], owned_titles: set[str]) -> list[tuple[str, int]]:
    counts: Counter[str] = Counter()
    for friend in friends[:3]:
        friend_steam_id = friend.get("steamid")
        if not friend_steam_id:
            continue

        friend_games_data = _steam_api_json(
            "/IPlayerService/GetOwnedGames/v1/",
            {
                "steamid": friend_steam_id,
                "include_appinfo": "true",
                "include_played_free_games": "true",
            },
        )
        if friend_games_data.get("error"):
            continue

        friend_games = friend_games_data.get("response", {}).get("games", [])
        for game in sorted(friend_games, key=lambda item: item.get("playtime_forever", 0), reverse=True)[:10]:
            title = game.get("name")
            if not title:
                continue
            lowered = title.lower()
            if lowered in owned_titles:
                continue
            counts[title] += 1

    return counts.most_common(5)


def _steam_profile_bundle(steam_id: str) -> dict[str, Any]:
    normalized_steam_id = _normalize_steam_id(steam_id)
    if not normalized_steam_id:
        return {"error": f"Could not normalize Steam ID '{steam_id}'. Use a Steam64 ID, Steam2 ID, Steam3 ID, vanity URL, or profile URL."}

    profile_data = _steam_api_json(
        "/ISteamUser/GetPlayerSummaries/v2/",
        {"steamids": normalized_steam_id},
    )
    if profile_data.get("error"):
        return {"error": profile_data["error"]}

    players = profile_data.get("response", {}).get("players", [])
    if not players:
        return {"error": f"No public Steam profile found for Steam ID {normalized_steam_id}."}

    player = players[0]
    owned_data = _steam_api_json(
        "/IPlayerService/GetOwnedGames/v1/",
        {
            "steamid": normalized_steam_id,
            "include_appinfo": "true",
            "include_played_free_games": "true",
        },
    )
    recent_data = _steam_api_json(
        "/IPlayerService/GetRecentlyPlayedGames/v1/",
        {"steamid": normalized_steam_id},
    )
    friends_data = _steam_api_json(
        "/ISteamUser/GetFriendList/v1/",
        {"steamid": normalized_steam_id, "relationship": "friend"},
    )

    owned_games = owned_data.get("response", {}).get("games", []) if not owned_data.get("error") else []
    recent_games = recent_data.get("response", {}).get("games", []) if not recent_data.get("error") else []
    friends = friends_data.get("friendslist", {}).get("friends", []) if not friends_data.get("error") else []

    top_owned_games = sorted(owned_games, key=lambda item: item.get("playtime_forever", 0), reverse=True)[:10]
    owned_titles = {game.get("name", "").lower() for game in top_owned_games if game.get("name")}
    friend_game_signal = _steam_friend_game_signal(friends, owned_titles)

    return {
        "player": player,
        "owned_games": owned_games,
        "top_owned_games": top_owned_games,
        "recent_games": recent_games,
        "friends": friends,
        "friend_game_signal": friend_game_signal,
        "owned_error": owned_data.get("error"),
        "recent_error": recent_data.get("error"),
        "friends_error": friends_data.get("error"),
    }


def _format_profile_summary(bundle: dict[str, Any]) -> str:
    player = bundle["player"]
    top_owned_games = bundle["top_owned_games"]
    recent_games = bundle["recent_games"]
    friend_game_signal = bundle["friend_game_signal"]
    friend_count = len(bundle["friends"])

    lines = [
        f"Steam profile: {player.get('personaname', 'Unknown')}",
        f"Persona state: {player.get('personastate', 'Unknown')}",
        f"Country: {player.get('loccountrycode', 'Unknown')}",
        f"Profile URL: {player.get('profileurl', 'Unknown')}",
        f"Friends visible: {friend_count}",
    ]

    if top_owned_games:
        lines.append("Top owned games by playtime:")
        for game in top_owned_games[:5]:
            lines.append(
                f"- {game.get('name', 'Unknown')} ({_format_minutes(game.get('playtime_forever'))} total, {_format_minutes(game.get('playtime_2weeks'))} in 2 weeks)"
            )
    else:
        lines.append("Top owned games by playtime: unavailable or private.")

    if recent_games:
        lines.append("Recently played games:")
        for game in recent_games[:5]:
            lines.append(
                f"- {game.get('name', 'Unknown')} ({_format_minutes(game.get('playtime_forever'))} total, {_format_minutes(game.get('playtime_2weeks'))} in 2 weeks)"
            )
    else:
        lines.append("Recently played games: unavailable or private.")

    if friend_game_signal:
        lines.append("Games surfaced from friends' public libraries:")
        for title, count in friend_game_signal:
            lines.append(f"- {title} (seen in {count} public friend library/libraries)")
    else:
        lines.append("Games surfaced from friends' public libraries: unavailable or no public overlap found.")

    if bundle.get("owned_error"):
        lines.append(f"Owned games note: {bundle['owned_error']}")
    if bundle.get("recent_error"):
        lines.append(f"Recent games note: {bundle['recent_error']}")
    if bundle.get("friends_error"):
        lines.append(f"Friends note: {bundle['friends_error']}")

    return "\n".join(lines)


def fetch_steam_user_profile(steam_id: str) -> str:
    bundle = _steam_profile_bundle(steam_id)
    if bundle.get("error"):
        return bundle["error"]
    return _format_profile_summary(bundle)


def fetch_steam_reviews(game_name: str) -> str:
    search_data = _steam_store_search(game_name)
    if search_data.get("error"):
        return f"Steam search failed: {search_data['error']}"

    items = search_data.get("items", [])
    if not items:
        return f"No Steam game found for: {game_name}"

    app = items[0]
    appid = app.get("id")
    title = app.get("name", game_name)
    if not appid:
        return f"Steam search found {title}, but no appid was returned."

    review_data = _request_json(
        f"{STEAM_STORE_BASE}/appreviews/{appid}",
        {"json": 1, "language": "all", "purchase_type": "all", "num_per_page": 10, "filter": "recent"},
    )
    if review_data.get("error"):
        return f"Review fetch failed for {title}: {review_data['error']}"

    query_summary = review_data.get("query_summary", {})
    total_reviews = query_summary.get("total_reviews", 0)
    total_positive = query_summary.get("total_positive", 0)
    score_desc = query_summary.get("review_score_desc", "Unknown")
    review_ratio = round((total_positive / total_reviews) * 100, 1) if total_reviews else 0

    sample_reviews = []
    for review in review_data.get("reviews", [])[:5]:
        text = review.get("review", "").strip().replace("\n", " ")
        if text:
            sample_reviews.append(text[:400])

    summary_lines = [
        f"Game: {title}",
        f"Steam review score: {score_desc}",
        f"Positive reviews: {total_positive}/{total_reviews} ({review_ratio}%)",
        "Sample public reviews:",
    ]
    summary_lines.extend(f"- {text}" for text in sample_reviews or ["No review text returned by Steam."])
    return "\n".join(summary_lines)


def recommend_steam_games(
    steam_id: str,
    preferred_genre: str = "",
    game_description: str = "",
    summarize_reviews: bool = False,
) -> str:
    bundle = _steam_profile_bundle(steam_id)
    if bundle.get("error"):
        return bundle["error"]

    profile_summary = _format_profile_summary(bundle)
    owned_lookup = {game.get("name", "").lower() for game in bundle["owned_games"] if game.get("name")}
    recent_lookup = {game.get("name", "").lower() for game in bundle["recent_games"] if game.get("name")}
    friend_titles = [title for title, _ in bundle["friend_game_signal"]]
    seed_terms = [term for term in [preferred_genre.strip(), game_description.strip()] if term]
    if not seed_terms:
        seed_terms = [title for title in friend_titles[:2]] or [game.get("name", "") for game in bundle["top_owned_games"][:2]]

    raw_seed_query = " ".join(term for term in seed_terms if term).strip()
    search_queries = [
        "popular games",
        "best selling games",
        "story rich games",
        "story games",
        "cozy games",
        "co-op games",
        "multiplayer games",
        "adventure games",
        "puzzle games",
        "narrative adventure games",
        "game",
        "games",
    ]
    if raw_seed_query:
        search_queries.append(raw_seed_query)
    search_queries = list(dict.fromkeys(query for query in search_queries if query))

    items = []
    search_query = "popular games"
    for query in search_queries:
        search_data = _steam_store_search(query)
        if search_data.get("error"):
            continue
        query_items = [item for item in search_data.get("items", []) if _is_base_game_result(item)]
        if query_items:
            items = query_items
            search_query = query
            break

    if not items:
        return "No Steam recommendations found after trying broader Steam search queries."

    scored_candidates = []
    seen_titles: set[str] = set()
    top_owned_titles = [game.get("name", "") for game in bundle["top_owned_games"][:3] if game.get("name")]
    semantic_query = " ".join(term for term in [preferred_genre.strip(), game_description.strip()] if term).strip() or search_query

    details_cache: dict[str, Any] = {}
    candidate_items = [item for item in items[:15] if item.get("id") is not None]
    with ThreadPoolExecutor(max_workers=5) as pool:
        future_map = {pool.submit(_steam_app_details, int(item["id"])): str(item["id"]) for item in candidate_items}
        for future in future_map:
            details_cache[future_map[future]] = future.result()

    for item in items[:15]:
        title = item.get("name")
        if not title:
            continue
        lowered = title.lower()
        if lowered in seen_titles or lowered in owned_lookup or lowered in recent_lookup:
            continue
        seen_titles.add(lowered)

        semantic_text = _candidate_semantic_text(item, details_cache)
        lowered_semantic = semantic_text.lower()
        details = _steam_app_detail_data(details_cache, item.get("id", ""))
        score = 0
        reasons = []

        if preferred_genre.strip():
            score += 2
            reasons.append(f"matches requested genre or theme: {preferred_genre.strip()}")
        if game_description.strip():
            score += 2
            reasons.append("matches the requested game description")
        if any(seed.lower() in lowered for seed in top_owned_titles if seed):
            score += 1
            reasons.append("resembles one of your most-played games")
        if any(friend_title.lower() in lowered for friend_title in friend_titles):
            score += 1
            reasons.append("appears in the games surfaced from your friends")

        preference_tokens = [token for token in semantic_query.lower().replace("/", " ").split() if len(token) > 3]
        token_hits = sum(1 for token in preference_tokens if token in lowered_semantic)
        if token_hits:
            score += min(3, token_hits)
            reasons.append("has semantic overlap with your preference text")

        if not reasons:
            reasons.append("broad fallback from current Steam store search results")

        short_description = details.get("short_description", "")
        price_text = _extract_price_text(item, details)
        review_score = _steam_review_summary(int(item.get("id")), title)
        metadata_score = int(price_text != "N/A") + int("unavailable" not in review_score.lower())
        scored_candidates.append(
            {
                "title": title,
                "score": score,
                "metadata_score": metadata_score,
                "reasons": reasons,
                "summary": short_description,
                "price": price_text,
                "genres": _format_genres(details),
                "review_score": review_score,
            }
        )

    if not scored_candidates:
        return "No Steam recommendations found after filtering out your owned and recent games."

    scored_candidates.sort(key=lambda item: (-item["score"], -item.get("metadata_score", 0), item["title"]))
    top_picks = scored_candidates[:5]

    lines = [profile_summary, "", "Top recommendations:"]
    for index, candidate in enumerate(top_picks, start=1):
        reason = candidate["reasons"][0] if candidate.get("reasons") else "matches your request"
        line = (
            f"{index}) {candidate['title']} | Price: {candidate['price']} | Review: {candidate['review_score']} | "
            f"Genre: {candidate['genres']} | Why it fits: {reason}."
        )
        lines.append(line)

    if summarize_reviews:
        lines.append("")
        lines.append("Review summaries:")
        for candidate in top_picks[:2]:
            lines.append(fetch_steam_reviews(candidate["title"]))

    return "\n".join(lines)