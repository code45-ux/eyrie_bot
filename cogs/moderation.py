import time
from datetime import timedelta
from typing import Optional

import discord
from discord.ext import commands

from core import embeds
from core.utils import dm_user, fmt_duration, hierarchy_error, parse_duration, send_log

NO_REASON = "No reason provided"


async def say(ctx, text, **kw):
    """Plain embed: no emoji, no title, no footer."""
    return await ctx.send(embed=discord.Embed(description=text), **kw)


async def delete_command(ctx):
    """Delete the moderator's command message (prefix commands only)."""
    if ctx.interaction is not None:
        return
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass


class Moderation(commands.Cog):
    emoji = "🔨"
    desc = "Warn, kick, ban, timeout, purge (with DMs + logs)"

    def __init__(self, bot):
        self.bot = bot

    async def dm_action(self, ctx, user, action, reason, duration=None):
        # DM: short, no moderator name
        lines = [f"Server: {ctx.guild.name}"]
        if duration:
            lines.append(f"Duration: {duration}")
        lines.append(f"Reason: {reason}")
        e = embeds.make(self.bot, ctx.guild, "\n".join(lines), f"You have been {action}",
                        kind="main", footer=False)
        return await dm_user(user, e)

    # key: past-tense word used in messages
    STYLES = {
        "warn": "warned",
        "kick": "kicked",
        "ban": "banned",
        "unban": "unbanned",
        "timeout": "timed out",
        "untimeout": "unmuted",
    }

    async def finish(self, ctx, key, user, reason, dm_ok=None, duration=None, extra=None):
        verb = self.STYLES[key]

        # Public message: one short plain line, no moderator
        text = f"{user.name} has been {verb}"
        if duration:
            text += f" for {duration}"
        text += "."
        if reason and reason != NO_REASON and key != "untimeout":
            text += f" {reason[:200]}"
        await say(ctx, text)

        # Mod-log (staff only). Delete the next line if you don't want the moderator here either.
        log_text = f"{user.name} was {verb} by {ctx.author.name}"
        if duration:
            log_text += f" for {duration}"
        log_text += f". {reason[:200]}"
        log = discord.Embed(description=log_text, timestamp=discord.utils.utcnow())
        await send_log(self.bot, ctx.guild, "modlog", log)

        # Remove the moderator's command message
        await delete_command(ctx)

    # ---------- warnings ----------
    @commands.hybrid_command(name="warn")
    @commands.has_permissions(moderate_members=True)
    async def warn(self, ctx, member: discord.Member, *, reason: Optional[str] = None):
        """Warn a member (they get a DM)"""
        reason = reason or NO_REASON
        err = hierarchy_error(ctx, member)
        if err:
            return await say(ctx, err, ephemeral=True)
        await self.bot.db.execute(
            "INSERT INTO warns (guild_id,user_id,mod_id,reason,created) VALUES (?,?,?,?,?)",
            ctx.guild.id, member.id, ctx.author.id, reason, int(time.time()))
        n = (await self.bot.db.fetchone(
            "SELECT COUNT(*) AS n FROM warns WHERE guild_id=? AND user_id=?", ctx.guild.id, member.id))["n"]
        dm_ok = await self.dm_action(ctx, member, f"warned (warning #{n})", reason)
        await self.finish(ctx, "warn", member, reason, dm_ok, extra=f"Warning #{n}")

    @commands.hybrid_command(name="warnings", aliases=["warns"])
    @commands.has_permissions(moderate_members=True)
    async def warnings(self, ctx, member: discord.Member):
        """Show a member's warnings"""
        rows = await self.bot.db.fetchall(
            "SELECT id, mod_id, reason, created FROM warns WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 15",
            ctx.guild.id, member.id)
        lines = [f"`#{r['id']}` <t:{r['created']}:d> by <@{r['mod_id']}> - {r['reason'][:80]}" for r in rows]
        await say(ctx, "\n".join(lines) or f"{member.display_name} has no warnings.")

    @commands.hybrid_command(name="delwarn")
    @commands.has_permissions(moderate_members=True)
    async def delwarn(self, ctx, warn_id: int):
        """Delete one warning by its ID"""
        cur = await self.bot.db.execute("DELETE FROM warns WHERE id=? AND guild_id=?", warn_id, ctx.guild.id)
        if cur.rowcount:
            await say(ctx, f"Warning #{warn_id} deleted.")
        else:
            await say(ctx, "No warning with that ID in this server.", ephemeral=True)

    @commands.hybrid_command(name="clearwarns")
    @commands.has_permissions(moderate_members=True)
    async def clearwarns(self, ctx, member: discord.Member):
        """Delete all warnings of a member"""
        await self.bot.db.execute("DELETE FROM warns WHERE guild_id=? AND user_id=?", ctx.guild.id, member.id)
        await say(ctx, f"Cleared all warnings of {member.name}.")

    # ---------- punishments ----------
    @commands.hybrid_command(name="kick")
    @commands.has_permissions(kick_members=True)
    @commands.bot_has_permissions(kick_members=True)
    async def kick(self, ctx, member: discord.Member, *, reason: Optional[str] = None):
        """Kick a member (they get a DM)"""
        reason = reason or NO_REASON
        err = hierarchy_error(ctx, member)
        if err:
            return await say(ctx, err, ephemeral=True)
        dm_ok = await self.dm_action(ctx, member, "kicked", reason)
        await member.kick(reason=f"{ctx.author}: {reason}")
        await self.finish(ctx, "kick", member, reason, dm_ok)

    @commands.hybrid_command(name="ban")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    async def ban(self, ctx, user: discord.User, *, reason: Optional[str] = None):
        """Ban a member or any user ID (they get a DM)"""
        reason = reason or NO_REASON
        member = ctx.guild.get_member(user.id)
        if member:
            err = hierarchy_error(ctx, member)
            if err:
                return await say(ctx, err, ephemeral=True)
        dm_ok = await self.dm_action(ctx, user, "banned", reason)
        await ctx.guild.ban(user, reason=f"{ctx.author}: {reason}", delete_message_seconds=0)
        await self.finish(ctx, "ban", user, reason, dm_ok)

    @commands.hybrid_command(name="unban")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    async def unban(self, ctx, user: discord.User, *, reason: Optional[str] = None):
        """Unban a user by ID"""
        reason = reason or NO_REASON
        try:
            await ctx.guild.unban(user, reason=f"{ctx.author}: {reason}")
        except discord.NotFound:
            return await say(ctx, "That user isn't banned.", ephemeral=True)
        await self.finish(ctx, "unban", user, reason)

    @commands.hybrid_command(name="timeout", aliases=["mute"])
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    async def timeout(self, ctx, member: discord.Member, duration: str, *, reason: Optional[str] = None):
        """Timeout a member, e.g. 10m, 2h, 1d (max 28d)"""
        reason = reason or NO_REASON
        seconds = parse_duration(duration)
        if not seconds or seconds > 28 * 86400:
            return await say(ctx, "Give a duration like `10m`, `2h30m` or `1d` (max 28d).", ephemeral=True)
        err = hierarchy_error(ctx, member)
        if err:
            return await say(ctx, err, ephemeral=True)
        await member.timeout(timedelta(seconds=seconds), reason=f"{ctx.author}: {reason}")
        dur = fmt_duration(seconds)
        dm_ok = await self.dm_action(ctx, member, "timed out", reason, dur)
        await self.finish(ctx, "timeout", member, reason, dm_ok, dur)

    @commands.hybrid_command(name="untimeout", aliases=["unmute"])
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    async def untimeout(self, ctx, member: discord.Member):
        """Remove a member's timeout"""
        await member.timeout(None, reason=f"{ctx.author}")
        await self.finish(ctx, "untimeout", member, "Timeout removed")

    # ---------- channel tools ----------
    @commands.hybrid_command(name="purge", aliases=["clear"])
    @commands.has_permissions(manage_messages=True)
    @commands.bot_has_permissions(manage_messages=True, read_message_history=True)
    async def purge(self, ctx, amount: commands.Range[int, 1, 500], member: Optional[discord.Member] = None):
        """Delete recent messages (optionally only from one member)"""
        await ctx.defer(ephemeral=True)
        limit = amount if ctx.interaction else amount + 1
        kwargs = {"check": (lambda m: m.author.id == member.id)} if member else {}
        deleted = await ctx.channel.purge(limit=limit, **kwargs)
        count = len(deleted) - (0 if ctx.interaction else 1)
        await say(ctx, f"Deleted {max(count, 0)} messages.", delete_after=5)

    @commands.hybrid_command(name="slowmode")
    @commands.has_permissions(manage_channels=True)
    async def slowmode(self, ctx, seconds: commands.Range[int, 0, 21600]):
        """Set slowmode for this channel (0 = off)"""
        await ctx.channel.edit(slowmode_delay=seconds)
        await say(ctx, f"Slowmode set to {seconds}s." if seconds else "Slowmode turned off.")

    @commands.hybrid_command(name="lock")
    @commands.has_permissions(manage_channels=True)
    async def lock(self, ctx):
        """Stop @everyone from sending messages in this channel"""
        await ctx.channel.set_permissions(ctx.guild.default_role, send_messages=False)
        await say(ctx, "Channel locked.")

    @commands.hybrid_command(name="unlock")
    @commands.has_permissions(manage_channels=True)
    async def unlock(self, ctx):
        """Allow @everyone to send messages again"""
        await ctx.channel.set_permissions(ctx.guild.default_role, send_messages=None)
        await say(ctx, "Channel unlocked.")


async def setup(bot):
    await bot.add_cog(Moderation(bot))