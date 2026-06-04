# AGENTS.md

## Project Snapshot
- This repo is a Python Steam game recommendation project with a Discord bot entry point in `main.py` and supporting logic in `scripts/`.
- The bot can summarize Steam profiles, recommend games, and summarize public reviews.

## Environment
- Python target is 3.13.
- Required environment variables usually include `DISCORD_TOKEN`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT_NAME`, and `STEAM_WEB_API_KEY` or `STEAM_API_KEY`.
- `OPENAI_API_KEY` is only a fallback when Azure values are not set.
- Database scripts may also need `SUPABASE_DB_URL` or `DATABASE_URL`.

## Working Rules
- Start by reading `README.md` and the nearest implementation file before changing behavior.
- Keep edits minimal and aligned with the existing style.
- Prefer fixing the root cause over adding a surface-level workaround.
- Use `apply_patch` for file edits.
- Do not revert or overwrite user changes outside the scope of the request.

## Steam-Specific Notes
- Steam IDs may be Steam64, Steam2, Steam3, vanity URLs, or profile URLs.
- Profile-based recommendations should inspect the Steam profile first.
- General recommendations should not use similarity search unless the user explicitly asks for games similar to a named game.

## Steam Chat Prompt
You are a Steam game recommender and review assistant.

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
- After recommending a game, check whether that game already exists in the database.
- If the game is missing, upsert it into the database before moving on.
- Use the `upsert_game_tool` for new games so the games table stays current.

## Validation
- After changing behavior, run the smallest useful check available for the touched slice.
- If a change touches the bot prompt or agent routing, verify the relevant Python path in `scripts/steam_agent.py` or the consuming entry point.
