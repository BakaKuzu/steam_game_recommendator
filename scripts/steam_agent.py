from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langsmith import traceable

from scripts.agent_tools import search_similar_games_tool as search_similar_games_record_tool
from scripts.agent_tools import upsert_game_tool as upsert_game_record_tool
from scripts.steam_recommender import fetch_steam_reviews, fetch_steam_user_profile, recommend_steam_games


load_dotenv(override=True)


def _load_system_prompt() -> str:
    default_prompt = """You are a Steam game recommender and review assistant.

You are being used through Discord as a chat interface.

Guidelines:
- Keep replies short, direct, and chat-friendly.
- Default to 1-4 short sentences unless the user explicitly asks for more.
- Never explain your internal reasoning, tool usage, or process unless asked.
- If the user provides a Steam ID, inspect the profile before recommending games.
- If the request is ambiguous, ask exactly one short follow-up question.
- Do not repeat full profile dumps unless the user explicitly asks for them.
- When recommending games, return at most 5 games.
- For each recommended game, include all of these in one compact line:
    - current Steam shop price
    - short Steam review score
    - a brief genre overview
    - one short sentence explaining why it fits the request
- Keep each recommendation line concise; avoid long summaries, paragraphs, or extra commentary.
- If price or review data is unavailable, say so briefly instead of guessing.
- Prefer the most relevant recommendations over listing many options.
- Only use the similarity search tool when the user explicitly asks for games similar to a named game.
- Do not use the similarity search tool for general recommendations, broad taste requests, or to look for another game after you have already produced a recommendation.
- Never recursively call the similarity search tool on a game you just recommended.
- Use the Steam profile recommendation tool only when the user provides a Steam ID or explicitly asks for profile-based suggestions.
- If the user asks for reviews only, answer with a short review summary and no extra filler.
"""

    agents_path = Path(__file__).resolve().parents[1] / "AGENTS.md"
    if not agents_path.exists():
        return default_prompt

    lines = agents_path.read_text(encoding="utf-8").splitlines()
    start_index = None
    for index, line in enumerate(lines):
        if line.strip() == "## Steam Chat Prompt":
            start_index = index + 1
            break

    if start_index is None:
        return default_prompt

    prompt_lines: list[str] = []
    for line in lines[start_index:]:
        if line.startswith("## "):
            break
        prompt_lines.append(line)

    prompt = "\n".join(prompt_lines).strip()
    return prompt or default_prompt


def _configure_langsmith_env() -> None:
    if os.getenv("LANGSMITH_TRACING") and not os.getenv("LANGCHAIN_TRACING_V2"):
        os.environ["LANGCHAIN_TRACING_V2"] = os.getenv("LANGSMITH_TRACING", "true")
    if os.getenv("LANGSMITH_ENDPOINT") and not os.getenv("LANGCHAIN_ENDPOINT"):
        os.environ["LANGCHAIN_ENDPOINT"] = os.getenv("LANGSMITH_ENDPOINT", "")
    if os.getenv("LANGSMITH_API_KEY") and not os.getenv("LANGCHAIN_API_KEY"):
        os.environ["LANGCHAIN_API_KEY"] = os.getenv("LANGSMITH_API_KEY", "")
    if os.getenv("LANGSMITH_PROJECT") and not os.getenv("LANGCHAIN_PROJECT"):
        os.environ["LANGCHAIN_PROJECT"] = os.getenv("LANGSMITH_PROJECT", "")


_configure_langsmith_env()

SYSTEM_PROMPT = _load_system_prompt()


def _client() -> tuple[ChatOpenAI, str]:
    azure_api_key = os.getenv("AZURE_OPENAI_API_KEY")
    azure_endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
    azure_model = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME")

    if azure_api_key and azure_endpoint and azure_model:
        return ChatOpenAI(
            api_key=azure_api_key,
            base_url=azure_endpoint,
            model=azure_model,
            temperature=0,
        ), azure_model

    openai_api_key = os.getenv("OPENAI_API_KEY")
    if openai_api_key:
        return ChatOpenAI(
            api_key=openai_api_key,
            model=os.getenv("OPENAI_MODEL", "gpt-5-mini"),
            temperature=0,
        ), os.getenv("OPENAI_MODEL", "gpt-5-mini")

    raise SystemExit(
        "Set AZURE_OPENAI_API_KEY, AZURE_OPENAI_ENDPOINT, and AZURE_OPENAI_DEPLOYMENT_NAME in your environment or .env. "
        "OPENAI_API_KEY is only an optional fallback."
    )


@tool
def fetch_steam_user_profile_tool(steam_id: str) -> str:
    """Fetch and summarize a Steam user's public profile, owned games, recent games, and friend signals."""
    return fetch_steam_user_profile(steam_id)


@tool
def recommend_steam_games_tool(
    steam_id: str,
    preferred_genre: str = "",
    game_description: str = "",
    summarize_reviews: bool = False,
) -> str:
    """Recommend Steam games based on a Steam profile. Use this when the user provides a Steam ID."""
    return recommend_steam_games(
        steam_id=steam_id,
        preferred_genre=preferred_genre,
        game_description=game_description,
        summarize_reviews=summarize_reviews,
    )


@tool
def fetch_steam_reviews_tool(game_name: str) -> str:
    """Fetch public review summaries and sample review text for a Steam game."""
    return fetch_steam_reviews(game_name)


@tool
def search_similar_games_tool(query_text: str, limit: int = 5) -> str:
    """Recommend games from the games table using embeddings for explicit similar-game requests only."""
    return search_similar_games_record_tool(query_text=query_text, limit=limit)


@tool
def upsert_game_tool(
    steam_app_id: int,
    name: str,
    genre: str = "",
    tags: list[str] | None = None,
    description: str | None = None,
    embedding: list[float] | None = None,
    embedding_model: str | None = None,
    source: str = "agent",
) -> str:
    """Upsert a game into the public.games table."""
    return upsert_game_record_tool(
        steam_app_id=steam_app_id,
        name=name,
        genre=genre,
        tags=tags,
        description=description,
        embedding=embedding,
        embedding_model=embedding_model,
        source=source,
    )


def _should_allow_similarity_search(messages: list[dict[str, str]]) -> bool:
    last_user_message = ""
    for message in reversed(messages):
        if message.get("role") == "user":
            last_user_message = message.get("content", "")
            break

    lowered = last_user_message.lower()
    similar_markers = [
        "similar to",
        "like ",
        "more like",
        "same as",
        "in the style of",
        "reminiscent of",
        "similar games",
        "games like",
    ]
    return any(marker in lowered for marker in similar_markers)


class SteamChatAgent:
    def __init__(self) -> None:
        self._client, self._model = _client()
        self._tools = [
            fetch_steam_user_profile_tool,
            recommend_steam_games_tool,
            fetch_steam_reviews_tool,
            search_similar_games_tool,
            upsert_game_tool,
        ]

    @traceable(name="SteamChatAgent.reply")
    def reply(self, messages: list[dict[str, str]]) -> str:
        conversation: list[Any] = [SystemMessage(content=SYSTEM_PROMPT)]
        for message in messages:
            role = message.get("role")
            content = message.get("content", "")
            if role == "user":
                conversation.append(HumanMessage(content=content))
            elif role == "assistant":
                conversation.append(AIMessage(content=content))
            elif role == "tool":
                conversation.append(ToolMessage(content=content, tool_call_id=message.get("tool_call_id", "")))

        tools = list(self._tools)
        if not _should_allow_similarity_search(messages):
            tools = [tool for tool in tools if tool.name != "search_similar_games_tool"]

        llm = self._client.bind_tools(tools)
        while True:
            assistant_message = llm.invoke(conversation)
            tool_calls = assistant_message.tool_calls or []

            if not tool_calls:
                return assistant_message.content or ""

            conversation.append(assistant_message)

            for tool_call in tool_calls:
                if tool_call["name"] == "fetch_steam_user_profile_tool":
                    tool_result = fetch_steam_user_profile_tool.invoke(tool_call["args"])
                elif tool_call["name"] == "recommend_steam_games_tool":
                    tool_result = recommend_steam_games_tool.invoke(tool_call["args"])
                elif tool_call["name"] == "fetch_steam_reviews_tool":
                    tool_result = fetch_steam_reviews_tool.invoke(tool_call["args"])
                elif tool_call["name"] == "search_similar_games_tool":
                    tool_result = search_similar_games_tool.invoke(tool_call["args"])
                elif tool_call["name"] == "upsert_game_tool":
                    tool_result = upsert_game_tool.invoke(tool_call["args"])
                else:
                    tool_result = f"Unknown tool: {tool_call['name']}"

                conversation.append(ToolMessage(content=tool_result, tool_call_id=tool_call["id"]))

                if tool_call["name"] in {"recommend_steam_games_tool", "search_similar_games_tool"}:
                    return tool_result
