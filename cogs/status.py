import asyncio
import json
import logging
from pathlib import Path
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

try:
    from core.embeds import BRAND_COLOR
except Exception:  # fallback if the import path differs
    BRAND_COLOR = 0x2B2D31

log = logging.getLogger("Eyrie")

STATUS_FILE = Path("custom_status.json")

DEFAULT_ACTIVITY_NAME = "/help • Server Management"
MAX_STATUS_LENGTH = 128

# mode -> (discord status, emoji, embed color)
PRESENCE = {
    "online": (discord.Status.online, "🟢", 0x57F287),
    "idle": (discord.Status.idle, "🌙", 0xFEE75C),
    "dnd": (discord.Status.dnd, "⛔", 0xED4245),
    "invisible": (discord.Status.invisible, "⚫", 0x747F8D),
}

CLEAR_WORDS = ("clear", "reset", "off", "none")

COLOR_WARN = 0xFEE75C
COLOR_ERROR = 0xED4245

KEEP = "__keep__"

# >>> Ekhane apnar server er ID boshan <<<
GUILD_ID = 1572261450137731082
MY_GUILD = discord.Object(id=GUILD_ID)


class Status(commands.Cog):
    """Owner-only custom status text and online / idle / dnd presence."""

    def __init__(self, bot):
        self.bot = bot
        self._restored = False

    async def cog_load(self):
        # Works even if the cog is loaded after the bot is already ready.
        self._sync_task = asyncio.create_task(self._sync_commands())

    async def cog_unload(self):
        task = getattr(self, "_sync_task", None)

        if task and not task.done():
            task.cancel()

    async def _sync_commands(self):
        """Register the slash commands in the owner's server only."""

        await self.bot.wait_until_ready()

        try:
            synced = await self.bot.tree.sync(guild=MY_GUILD)
            log.info(
                "Synced %d slash command(s) to guild %s: %s",
                len(synced),
                GUILD_ID,
                ", ".join(c.name for c in synced) or "none",
            )
        except Exception:
            log.exception(
                "Could not sync slash commands to guild %s. "
                "Check GUILD_ID and that the bot was invited with the "
                "'applications.commands' scope.",
                GUILD_ID,
            )

    async def cog_check(self, ctx: commands.Context) -> bool:
        """Only work inside the configured server (prefix + slash)."""

        if ctx.guild is None or ctx.guild.id != GUILD_ID:
            raise commands.CheckFailure("Wrong server.")

        return True

    # ==========================================
    # STORAGE
    # ==========================================

    def load(self) -> dict:
        try:
            data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError, OSError):
            return {}

    def save(self, **changes):
        data = self.load()
        data.update(changes)

        try:
            STATUS_FILE.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            log.exception("Could not save status settings.")

    # ==========================================
    # HELPERS
    # ==========================================

    def current_mode(self) -> str:
        """Saved presence mode, or whatever the bot is using right now."""

        saved = self.load().get("presence")

        if saved in PRESENCE:
            return saved

        live = getattr(self.bot.status, "value", str(self.bot.status))

        return live if live in PRESENCE else "online"

    def build_activity(self, text):
        if text:
            return discord.CustomActivity(name=text)

        return discord.Activity(
            type=discord.ActivityType.listening,
            name=DEFAULT_ACTIVITY_NAME,
        )

    async def apply(self, mode=None, text=KEEP):
        """Apply presence + activity together so neither overwrites the other."""

        mode = mode or self.current_mode()

        if text == KEEP:
            text = self.load().get("text")

        await self.bot.change_presence(
            status=PRESENCE[mode][0],
            activity=self.build_activity(text),
        )

    def make_embed(self, ctx, title, description, color=BRAND_COLOR):
        embed = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=discord.utils.utcnow(),
        )

        if self.bot.user:
            embed.set_thumbnail(url=self.bot.user.display_avatar.url)

        embed.set_footer(
            text=f"Requested by {ctx.author.display_name}",
            icon_url=ctx.author.display_avatar.url,
        )

        return embed

    # ==========================================
    # RESTORE AFTER RESTART
    # ==========================================

    @commands.Cog.listener()
    async def on_ready(self):
        # on_ready can fire again after reconnects; restore only once.
        if self._restored:
            return

        self._restored = True

        if not self.load():
            return

        try:
            await self.apply()
        except Exception:
            log.exception("Could not restore saved status.")

    # ==========================================
    # /status  -  set custom status text
    # ==========================================

    @commands.hybrid_command(
        name="status",
        description="Set the bot's custom status text (bot owner only).",
    )
    @app_commands.guilds(MY_GUILD)
    @app_commands.describe(text="The text to show as the bot's custom status")
    @commands.is_owner()
    async def status(self, ctx: commands.Context, *, text: str):
        """Set the custom status text. Example: status Chai khabo"""

        text = text.strip()

        if not text:
            return await self._usage(ctx, "`status <text>`")

        # Prefix users can still type "status clear"
        if text.lower() in CLEAR_WORDS:
            return await self._clear(ctx)

        text = text[:MAX_STATUS_LENGTH]

        self.save(text=text)
        await self.apply(text=text)

        mode = self.current_mode()
        emoji = PRESENCE[mode][1]

        embed = self.make_embed(
            ctx,
            "✦ Custom Status Updated",
            "The bot's custom status has been changed successfully.",
        )

        embed.add_field(
            name="💭 New Status",
            value=f"> *{text}*",
            inline=False,
        )

        embed.add_field(
            name="📡 Presence",
            value=f"{emoji} {mode.capitalize()}",
            inline=True,
        )

        await ctx.reply(embed=embed, mention_author=False)

    # ==========================================
    # /statusclear  -  remove custom status text
    # ==========================================

    @commands.hybrid_command(
        name="statusclear",
        aliases=["clearstatus"],
        description="Remove the bot's custom status text (bot owner only).",
    )
    @app_commands.guilds(MY_GUILD)
    @commands.is_owner()
    async def statusclear(self, ctx: commands.Context):
        """Remove the custom status text."""

        await self._clear(ctx)

    async def _clear(self, ctx):
        self.save(text=None)
        await self.apply(text=None)

        embed = self.make_embed(
            ctx,
            "✦ Custom Status Removed",
            "The custom status text has been cleared.\n"
            f"The bot is back to **Listening to {DEFAULT_ACTIVITY_NAME}**.",
        )

        await ctx.reply(embed=embed, mention_author=False)

    # ==========================================
    # /presence  -  online / idle / dnd / invisible
    # ==========================================

    @commands.hybrid_command(
        name="presence",
        description="Set the bot to online, idle, dnd or invisible (bot owner only).",
    )
    @app_commands.guilds(MY_GUILD)
    @app_commands.describe(mode="Choose the bot's presence")
    @commands.is_owner()
    async def presence(
        self,
        ctx: commands.Context,
        mode: Literal["online", "idle", "dnd", "invisible"],
    ):
        """Usage: presence online | idle | dnd | invisible"""

        mode = mode.lower()

        _, emoji, color = PRESENCE[mode]

        self.save(presence=mode)
        await self.apply(mode=mode)

        embed = self.make_embed(
            ctx,
            "✦ Presence Updated",
            f"The bot is now **{emoji} {mode.capitalize()}**.",
            color=color,
        )

        await ctx.reply(embed=embed, mention_author=False)

    # ==========================================
    # !syncstatus  -  manual slash sync (prefix only)
    # ==========================================

    @commands.command(name="syncstatus", hidden=True)
    @commands.is_owner()
    async def syncstatus(self, ctx: commands.Context):
        """Re-sync the slash commands to this server."""

        synced = await self.bot.tree.sync(guild=MY_GUILD)
        names = ", ".join(f"/{c.name}" for c in synced) or "none"

        await ctx.reply(
            f"✅ Synced {len(synced)} command(s): {names}",
            mention_author=False,
        )

    # ==========================================
    # ERRORS
    # ==========================================

    async def _usage(self, ctx, usage):
        embed = self.make_embed(
            ctx,
            "ℹ️ Usage",
            usage,
            color=COLOR_WARN,
        )

        await ctx.reply(embed=embed, mention_author=False, ephemeral=True)

    async def _handle_error(self, ctx, error, usage):
        error = getattr(error, "original", error)

        if isinstance(error, commands.NotOwner):
            embed = self.make_embed(
                ctx,
                "🔒 Owner Only",
                "Only the **bot owner** can use this command.",
                color=COLOR_ERROR,
            )

            return await ctx.reply(
                embed=embed,
                mention_author=False,
                ephemeral=True,
            )

        # Wrong server / DM: ignore silently.
        if isinstance(error, commands.CheckFailure):
            return

        if isinstance(
            error,
            (commands.MissingRequiredArgument, commands.BadLiteralArgument),
        ):
            return await self._usage(ctx, usage)

        log.error("Unexpected error in status cog.", exc_info=error)

        embed = self.make_embed(
            ctx,
            "❌ Something Went Wrong",
            "The command could not be completed. Please try again.",
            color=COLOR_ERROR,
        )

        await ctx.reply(embed=embed, mention_author=False, ephemeral=True)

    @status.error
    async def status_error(self, ctx, error):
        await self._handle_error(ctx, error, "`status <text>`")

    @statusclear.error
    async def statusclear_error(self, ctx, error):
        await self._handle_error(ctx, error, "`statusclear`")

    @presence.error
    async def presence_error(self, ctx, error):
        await self._handle_error(
            ctx,
            error,
            "`presence online` • `idle` • `dnd` • `invisible`",
        )


async def setup(bot):
    await bot.add_cog(Status(bot))