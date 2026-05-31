from __future__ import annotations

import asyncio
import os
import re
from collections import defaultdict

import discord
from discord.ext import commands
from dotenv import load_dotenv

from scripts.steam_agent import SteamChatAgent


load_dotenv(override=True)

agent = SteamChatAgent()
conversation_store: dict[int, list[dict[str, str]]] = defaultdict(list)


def _clip_message(text: str, limit: int = 1900) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 20].rstrip() + "\n... (truncated)"


def _extract_steam_id(text: str) -> str | None:
    patterns = [
        r"\b\d{17,}\b",
        r"\bSTEAM_\d:[01]:\d+\b",
        r"\b\[U:\d:\d+\]\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(0)
    return None


def _trim_history(messages: list[dict[str, str]], max_messages: int = 12) -> list[dict[str, str]]:
    return messages[-max_messages:]


async def _reply_with_chat_result(ctx: commands.Context, text: str) -> None:
    channel_id = ctx.channel.id
    history = conversation_store[channel_id]
    history.append({"role": "user", "content": text})
    history[:] = _trim_history(history)

    result = await asyncio.to_thread(agent.reply, history)
    history.append({"role": "assistant", "content": result})
    history[:] = _trim_history(history)

    await ctx.reply(_clip_message(result), mention_author=False)


def _build_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True

    bot = commands.Bot(command_prefix=commands.when_mentioned_or("!"), intents=intents)

    @bot.event
    async def on_ready() -> None:
        print(f"Logged in as {bot.user} (id: {bot.user.id if bot.user else 'unknown'})")

    @bot.event
    async def on_message(message: discord.Message) -> None:
        if message.author.bot:
            return

        ctx = await bot.get_context(message)
        await bot.process_commands(message)

        if ctx.valid:
            return

        is_direct_message = isinstance(message.channel, discord.DMChannel)
        is_mentioned = bot.user is not None and bot.user in message.mentions
        if not (is_direct_message or is_mentioned):
            return

        content = message.content
        if bot.user is not None:
            content = content.replace(f"<@{bot.user.id}>", "").replace(f"<@!{bot.user.id}>", "").strip()

        if content:
            await _reply_with_chat_result(ctx, content)
        else:
            await ctx.reply(
                "Send a Steam ID and a request like 'recommend me cozy story games' or 'show my profile'.",
                mention_author=False,
            )

    @bot.command(name="profile")
    async def profile_command(ctx: commands.Context, steam_id: str) -> None:
        async with ctx.typing():
            result = await asyncio.to_thread(agent.reply, [{"role": "user", "content": f"Show me the Steam profile for {steam_id}."}])
        await ctx.reply(_clip_message(result), mention_author=False)

    @bot.command(name="recommend")
    async def recommend_command(ctx: commands.Context, steam_id: str, *, preferences: str = "") -> None:
        prompt = f"Recommend Steam games for Steam ID {steam_id}. {preferences}".strip()
        async with ctx.typing():
            result = await asyncio.to_thread(agent.reply, [{"role": "user", "content": prompt}])
        await ctx.reply(_clip_message(result), mention_author=False)

    @bot.command(name="reviews")
    async def reviews_command(ctx: commands.Context, *, game_name: str) -> None:
        async with ctx.typing():
            result = await asyncio.to_thread(agent.reply, [{"role": "user", "content": f"Summarize the public reviews for {game_name}."}])
        await ctx.reply(_clip_message(result), mention_author=False)

    @bot.command(name="helpme")
    async def helpme_command(ctx: commands.Context) -> None:
        message = (
            "Commands:\n"
            "!profile <steam_id> - summarize a Steam profile\n"
            "!recommend <steam_id> [preference text] - get 5 recommendations\n"
            "!reviews <game name> - fetch public review summaries\n"
            "Steam IDs can be Steam64, Steam2, Steam3, vanity URLs, or profile URLs."
        )
        await ctx.reply(message, mention_author=False)

    return bot


def run_bot() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Set DISCORD_TOKEN in your environment or .env before starting the bot.")

    bot = _build_bot()
    bot.run(token)


if __name__ == "__main__":
    run_bot()