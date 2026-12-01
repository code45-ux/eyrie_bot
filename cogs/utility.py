import re
import time
from typing import Optional

import discord
from discord.ext import commands

from core import embeds


# Custom status emojis. Upload the 3 PNGs from the ping_emojis folder to your server,
# then paste each emoji here as "<:name:id>" (type \:ping_fast: in Discord to copy it).
# While a value is None, small text bars are used instead (no upload needed).
PING_EMOJIS = {
    "fast": None,   # e.g. "<:ping_fast:123456789012345678>"
    "okay": None,   # e.g. "<:ping_okay:123456789012345678>"
    "slow": None,   # e.g. "<:ping_slow:123456789012345678>"
}
_FALLBACK = {"fast": "▰▰▰", "okay": "▰▰▱", "slow": "▰▱▱"}

# Matches a raw channel ID (17-20 digits) or a <#id> channel mention
CHANNEL_RE = re.compile(r"^(?:<#(\d{17,20})>|(\d{17,20}))$")

# Security field text (instead of showing "Low" / "Medium" etc.)
VERIFICATION_TEXT = {
    discord.VerificationLevel.none: "Open access",
    discord.VerificationLevel.low: "Email verified",
    discord.VerificationLevel.medium: "Email + 5 min",
    discord.VerificationLevel.high: "Email + 10 min",
    discord.VerificationLevel.highest: "Phone verified",
}


def latency_icon(ms: int) -> str:
    level = "fast" if ms < 150 else "okay" if ms < 300 else "slow"
    return PING_EMOJIS[level] or _FALLBACK[level]


def fmt_uptime(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    parts.append(f"{m}m")
    if not d:
        parts.append(f"{s}s")
    return " ".join(parts)


class Utility(commands.Cog):
    emoji = "🧰"
    desc = "Say, embeds, info commands"

    def __init__(self, bot):
        self.bot = bot
        self.started = time.time()

    def mentions_for(self, member):
        p = member.guild_permissions
        return discord.AllowedMentions(everyone=p.mention_everyone, roles=p.mention_everyone, users=True)

    async def _error(self, ctx, msg):
        """Show an error to the user (ephemeral for slash commands)."""
        if ctx.interaction:
            try:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            except discord.HTTPException:
                pass
        else:
            try:
                await ctx.send(msg)
            except discord.HTTPException:
                try:
                    await ctx.author.send(msg)
                except discord.HTTPException:
                    pass

    async def _relay(self, ctx, *, text=None, embed=None, channel=None):
        """Post the message in the target channel FIRST, then remove the command message.
        If posting fails, tell the user why (nothing is deleted in that case)."""
        target = channel or ctx.channel
        kwargs = {}
        if text is not None:
            kwargs["content"] = text
            kwargs["allowed_mentions"] = self.mentions_for(ctx.author)
        if embed is not None:
            kwargs["embed"] = embed

        try:
            await target.send(**kwargs)
        except discord.HTTPException as e:
            if isinstance(e, discord.Forbidden):
                reason = f"I can't send messages in {target.mention}. Check my Send Messages permission."
            else:
                reason = f"Discord rejected the message: {e.text or e}"
            return await self._error(ctx, f"❌ {reason}")

        if ctx.interaction:
            done = f"✅ Sent in {target.mention}!" if channel else "✅ Sent!"
            await ctx.interaction.response.send_message(done, ephemeral=True)
        else:
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass

    @commands.hybrid_command(name="say")
    @commands.has_permissions(manage_messages=True)
    async def say(self, ctx, *, text: str):
        """Make the bot say something. Optional: start with a channel ID to send there"""
        channel = None
        parts = text.split(None, 1)
        m = CHANNEL_RE.match(parts[0]) if parts else None
        if m and len(parts) > 1:
            channel_id = int(m.group(1) or m.group(2))
            channel = ctx.guild.get_channel_or_thread(channel_id) if ctx.guild else None
            if channel is None or not isinstance(channel, discord.abc.Messageable):
                return await self._error(ctx, "❌ Channel not found in this server.")
            if not channel.permissions_for(ctx.author).send_messages:
                return await self._error(ctx, "❌ You can't send messages in that channel.")
            text = parts[1]

        if len(text) > 2000:
            return await self._error(ctx, "❌ Message is too long (max 2000 characters).")
        await self._relay(ctx, text=text, channel=channel)

    @commands.hybrid_command(name="embedsay", aliases=["esay"])
    @commands.has_permissions(manage_messages=True)
    async def embedsay(self, ctx, *, text: str):
        """Send an embed: 'Title | description' (title optional)"""
        title, _, desc = text.partition("|")
        if not desc:
            title, desc = None, text
        e = embeds.make(self.bot, ctx.guild, desc.strip(), title.strip() if title else None)
        await self._relay(ctx, embed=e)

    async def _db_ping(self):
        """Round-trip to the bot database in ms, or None if it can't be measured."""
        for attr in ("db", "database", "conn", "connection"):
            db = getattr(self.bot, attr, None)
            if db is None or not hasattr(db, "execute"):
                continue
            try:
                start = time.perf_counter()
                cur = await db.execute("SELECT 1")
                if hasattr(cur, "fetchone"):
                    await cur.fetchone()
                return round((time.perf_counter() - start) * 1000)
            except Exception:
                continue
        return None

    @commands.hybrid_command(name="ping")
    async def ping(self, ctx):
        """Check the bot's latency"""
        gateway = round(self.bot.latency * 1000)

        start = time.perf_counter()
        msg = await ctx.send("Calculating latencies...")
        response = round((time.perf_counter() - start) * 1000)

        db = await self._db_ping()

        lines = [
            "## Pulse",
            f"> **Gateway** {latency_icon(gateway)} `{gateway}ms`",
            f"> **Response** {latency_icon(response)} `{response}ms`",
        ]
        if db is not None:
            lines.append(f"> **Database** {latency_icon(db)} `{db}ms`")
        lines.append(f"> **Uptime** `{fmt_uptime(time.time() - self.started)}`")
        lines.append(f"> **Servers** `{len(self.bot.guilds)}`")
        lines.append(f"-# {latency_icon(0)} fast · {latency_icon(200)} okay · {latency_icon(500)} slow")

        e = embeds.make(self.bot, ctx.guild, "\n".join(lines))
        e.set_thumbnail(url=self.bot.user.display_avatar.url)
        await msg.edit(content=None, embed=e)

    @commands.hybrid_command(name="avatar")
    async def avatar(self, ctx, member: Optional[discord.Member] = None):
        """Show someone's avatar"""
        member = member or ctx.author
        e = embeds.make(self.bot, ctx.guild, title=f"{member.display_name}'s avatar")
        e.set_image(url=member.display_avatar.url)
        await ctx.send(embed=e)

    @commands.hybrid_command(name="userinfo")
    async def userinfo(self, ctx, member: Optional[discord.Member] = None):
        """Show info about a member"""
        m = member or ctx.author
        roles = [r.mention for r in reversed(m.roles) if not r.is_default()][:15]
        e = embeds.make(self.bot, ctx.guild, title=str(m))
        e.set_thumbnail(url=m.display_avatar.url)
        e.add_field(name="ID", value=m.id)
        e.add_field(name="Created", value=discord.utils.format_dt(m.created_at, "R"))
        e.add_field(name="Joined", value=discord.utils.format_dt(m.joined_at, "R") if m.joined_at else "?")
        e.add_field(name=f"Roles ({len(roles)})", value=" ".join(roles) or "None", inline=False)
        await ctx.send(embed=e)

    async def _owner_name(self, g: discord.Guild) -> str:
        """Owner's real name. A raw <@id> mention shows as plain numbers in
        an embed when the client has not cached that user."""
        owner = g.owner
        if owner is None:
            try:
                owner = await g.fetch_member(g.owner_id)
            except discord.HTTPException:
                owner = None
        if owner is None:
            return f"<@{g.owner_id}>"
        return owner.display_name

    @commands.hybrid_command(name="serverinfo", aliases=["si", "server", "guildinfo", "gi"])
    @commands.guild_only()
    async def serverinfo(self, ctx):
        """Show info about this server"""
        g = ctx.guild
        created = int(g.created_at.timestamp())

        # Members (humans / bots only when the member list is cached)
        total = g.member_count or 0
        members = f"{total:,}"
        if g.chunked:
            bots = sum(1 for m in g.members if m.bot)
            members += f"\n{max(total - bots, 0):,} humans \u00b7 {bots:,} bots"

        # Channels (categories are not counted as channels)
        channels = len(g.channels) - len(g.categories)
        channel_split = f"{len(g.text_channels)} text \u00b7 {len(g.voice_channels)} voice"

        roles = max(len(g.roles) - 1, 0)  # without @everyone

        tier = g.premium_tier
        bar = "\u25b0" * tier + "\u25b1" * (3 - tier)
        boost = f"Level {tier} {bar}\n{g.premium_subscription_count or 0} boosts"

        verification = VERIFICATION_TEXT.get(g.verification_level, "Unknown")
        mfa = "on" if g.mfa_level.value else "off"

        e = embeds.make(self.bot, g, title=g.name)
        if g.description:
            e.description = f"*{g.description}*"

        # 3 x 3 grid
        e.add_field(name="Owner", value=await self._owner_name(g))
        e.add_field(name="Created", value=f"<t:{created}:D>\n<t:{created}:R>")
        e.add_field(name="Members", value=members)

        e.add_field(name="Channels", value=f"{channels}\n{channel_split}")
        e.add_field(name="Roles", value=f"{roles:,}\n{len(g.categories)} categories")
        e.add_field(name="Boost", value=boost)

        e.add_field(name="Emojis", value=f"{len(g.emojis)}/{g.emoji_limit}")
        e.add_field(name="Stickers", value=f"{len(g.stickers)}/{g.sticker_limit}")
        e.add_field(name="Security", value=f"{verification}\n2FA {mfa}")

        if g.icon:
            e.set_thumbnail(url=g.icon.url)
        if g.banner:
            e.set_image(url=g.banner.url)

        e.set_footer(text=f"ID: {g.id}")
        await ctx.send(embed=e)


async def setup(bot):
    await bot.add_cog(Utility(bot))