# Steam Game Recommendator

This project can run as a Discord bot that gives Steam profile summaries, game recommendations, and public review summaries.

## Setup

Set these environment variables in `.env`:

- `DISCORD_TOKEN` for the Discord bot token
- `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT`, and `AZURE_OPENAI_DEPLOYMENT_NAME` for the chat agent
- `STEAM_WEB_API_KEY` or `STEAM_API_KEY` for Steam profile lookups
- `SUPABASE_DB_URL` or `DATABASE_URL` if you also use the database scripts

`OPENAI_API_KEY` is optional and only used as a fallback if the Azure Foundry variables are not set.

If you want LangSmith traces, set `LANGSMITH_TRACING`, `LANGSMITH_ENDPOINT`, `LANGSMITH_API_KEY`, and `LANGSMITH_PROJECT` in `.env`. The agent will mirror them into the LangChain tracing variables automatically.

## Run the bot

Start the bot with:

```bash
python main.py
```

## Discord commands

- `!profile <steam_id>`
- `!recommend <steam_id> [preference text]`
- `!reviews <game name>`
- `!helpme`

You can also chat with the bot naturally in a DM or by mentioning it in a server. It will try to detect whether you want a profile summary, recommendation, or review lookup.

Steam IDs can be Steam64, Steam2, Steam3, vanity URLs, or profile URLs.

If you want the bot to read `!` commands, enable the Discord Message Content Intent for the application in the Discord developer portal.
