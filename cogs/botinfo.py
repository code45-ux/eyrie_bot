import json
import os
import discord
import platform

from datetime import datetime, timezone
from discord.ext import commands


BOT_VERSION = "1.0.0"
OWNER_NAME = "Izana"

SUPPORT_SERVER_URL = "https://discord.gg/5gtenANw3"  # <-- change this

DEFAULT_BIO = "Your all-in-one bot, made for your server <3"
BIO_FILE = "bot_bio.json"
MAX_BIO_LENGTH = 300

EMBED_COLOR = discord.Color.from_rgb(124, 104, 200)


def format_uptime(delta) -> str:
    total = int(delta.total_seconds())
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)

    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds or not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)


class BotInfoView(discord.ui.View):
    def __init__(self, invite_url: str, support_url: str):
        super().__init__(timeout=None)

        self.add_item(discord.ui.Button(
            label="Authorize Bot",
            style=discord.ButtonStyle.link,
            url=invite_url,
            emoji="🔗"
        ))
        self.add_item(discord.ui.Button(
            label="Support Server",
            style=discord.ButtonStyle.link,
            url=support_url,
            emoji="💬"
        ))


class BotInfo(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        self.bio = self.load_bio()

    # Bio Storage
    def load_bio(self) -> str:
        try:
            if os.path.exists(BIO_FILE):
                with open(BIO_FILE, "r", encoding="utf-8") as f:
                    return json.load(f).get("bio", DEFAULT_BIO)
        except Exception:
            pass
        return DEFAULT_BIO

    def save_bio(self, text: str):
        with open(BIO_FILE, "w", encoding="utf-8") as f:
            json.dump({"bio": text}, f, ensure_ascii=False, indent=4)

    async def create_embed(self, ctx: commands.Context):

        bot = self.bot
        avatar = bot.user.display_avatar.url

        # Statistics
        servers = len(bot.guilds)
        members = sum(g.member_count or 0 for g in bot.guilds)
        channels = sum(len(g.channels) for g in bot.guilds)
        commands_count = len(bot.commands)
        latency = f"{round(bot.latency * 1000)} ms"

        uptime = "Unknown"
        if hasattr(bot, "start_time"):
            uptime = format_uptime(datetime.now(timezone.utc) - bot.start_time)

        database = "Online" if getattr(bot, "db", None) is not None else "Offline"

        created = int(bot.user.created_at.timestamp())
        prefix = ctx.clean_prefix

        # Aligned dashboard block
        rows = [
            ("SERVERS", f"{servers:,}", "LATENCY", latency),
            ("MEMBERS", f"{members:,}", "UPTIME", uptime),
            ("CHANNELS", f"{channels:,}", "VERSION", BOT_VERSION),
            ("COMMANDS", f"{commands_count:,}", "DATABASE", database),
        ]

        lines = [
            f"{a.ljust(9)}{b.ljust(10)}{c.ljust(10)}{d}"
            for a, b, c, d in rows
        ]
        dashboard = "```\n" + "\n".join(lines) + "\n```"

        description = (
            f"> {self.bio}\n"
            f"{dashboard}"
            f"**Runtime**\n"
            f"Python `{platform.python_version()}` • "
            f"discord.py `{discord.__version__}` • "
            f"`{platform.system()}`\n\n"
            f"**Created**\n"
            f"<t:{created}:D> • <t:{created}:R>\n\n"
            f"Help: `/help` or `{prefix}help`"
        )

        embed = discord.Embed(
            description=description,
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )

        embed.set_author(name=bot.user.name.upper(), icon_url=avatar)
        embed.set_thumbnail(url=avatar)
        embed.set_footer(text=f"Developed by {OWNER_NAME}", icon_url=avatar)

        return embed

    @commands.hybrid_command(
        name="botinfo",
        aliases=["bi", "info", "about", "stats"],
        description="View bot information"
    )
    async def botinfo(self, ctx: commands.Context):

        embed = await self.create_embed(ctx)

        invite_url = discord.utils.oauth_url(
            self.bot.user.id,
            permissions=discord.Permissions(permissions=8),
            scopes=("bot", "applications.commands"),
        )

        view = BotInfoView(invite_url, SUPPORT_SERVER_URL)

        await ctx.send(embed=embed, view=view)

    @commands.hybrid_command(
        name="setbio",
        description="Change the bot bio (owner only). Use 'reset' to restore default."
    )
    @commands.is_owner()
    async def setbio(self, ctx: commands.Context, *, text: str):

        if text.lower() == "reset":
            self.bio = DEFAULT_BIO
            self.save_bio(self.bio)
            return await ctx.send("✅ Bio reset kora hoyeche.")

        if len(text) > MAX_BIO_LENGTH:
            return await ctx.send(
                f"❌ Bio onek boro. Max `{MAX_BIO_LENGTH}` character, tumi dilay `{len(text)}`."
            )

        self.bio = text
        self.save_bio(text)

        await ctx.send(f"✅ Bio update hoyeche:\n> {text}")

    @setbio.error
    async def setbio_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.NotOwner):
            await ctx.send("❌ Eta shudhu bot owner use korte parbe.")
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(f"❌ Use: `{ctx.clean_prefix}setbio tomar bio ekhane`")
        else:
            raise error


async def setup(bot):
    await bot.add_cog(BotInfo(bot))