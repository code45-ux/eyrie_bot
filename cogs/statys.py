import json
import logging
from pathlib import Path

import discord
from discord.ext import commands

log = logging.getLogger("Eyrie")

STATUS_FILE = Path("custom_status.json")


class Status(commands.Cog):
    """Owner-only custom status (the bubble text under the bot's name)."""

    def __init__(self, bot):
        self.bot = bot

    # ---------- storage ----------

    def load_saved(self):
        try:
            return json.loads(STATUS_FILE.read_text(encoding="utf-8")).get("text")
        except (FileNotFoundError, ValueError):
            return None

    def save(self, text):
        try:
            STATUS_FILE.write_text(
                json.dumps({"text": text}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            log.exception("Could not save custom status.")

    # ---------- restore after restart ----------

    @commands.Cog.listener()
    async def on_ready(self):
        text = self.load_saved()

        if text:
            await self.bot.change_presence(
                status=self.bot.status,
                activity=discord.CustomActivity(name=text),
            )

    # ---------- command ----------

    @commands.hybrid_command(
        name="status",
        description="Set the bot's custom status (bot owner only).",
    )
    @commands.is_owner()
    async def status(self, ctx: commands.Context, *, text: str):
        """Set the bot's custom status. Use 'clear' to remove it."""

        if text.lower().strip() in ("clear", "reset", "off", "none"):
            self.save(None)

            await self.bot.change_presence(
                status=self.bot.status,
                activity=discord.Activity(
                    type=discord.ActivityType.listening,
                    name="/help • Server Management",
                ),
            )

            return await ctx.reply(
                "✅ Custom status removed.",
                mention_author=False,
            )

        text = text.strip()[:128]

        await self.bot.change_presence(
            status=self.bot.status,
            activity=discord.CustomActivity(name=text),
        )

        self.save(text)

        await ctx.reply(
            f"✅ Status updated: **{text}**",
            mention_author=False,
        )

    @status.error
    async def status_error(self, ctx, error):
        if isinstance(error, commands.NotOwner):
            return await ctx.reply(
                "❌ Only the bot owner can use this command.",
                mention_author=False,
            )

        if isinstance(error, commands.MissingRequiredArgument):
            return await ctx.reply(
                "Usage: `status <text>` or `status clear`",
                mention_author=False,
            )

        raise error


async def setup(bot):
    await bot.add_cog(Status(bot))