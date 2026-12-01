import asyncio
import logging
import time
from typing import Optional

import discord
from discord.ext import commands, tasks

from core import embeds, restrict
from core.utils import (deny_role, deny_role_everywhere, dm_user, fmt_duration,
                        hierarchy_error, parse_duration, send_log)

log = logging.getLogger("amythical")
JAIL_NAMES = ("⛓️ Jail", "jail-cell", "jail-log")

# Embed side-bar color: white (looks clean on Discord dark background)
WHITE = 0xFFFFFF
RED = WHITE
GREEN = WHITE
DARK = WHITE


async def fast_deny_everywhere(guild, role, reason):
    """Lock the Jailed role out of every channel, several at a time."""
    sem = asyncio.Semaphore(5)

    async def one(channel):
        if channel.name in JAIL_NAMES or role in channel.overwrites:
            return
        async with sem:
            try:
                await deny_role(channel, role, reason)
            except discord.HTTPException:
                log.warning("Could not lock %s for Jailed role", channel)

    await asyncio.gather(*(one(c) for c in guild.channels))


def clean(text, limit=200):
    return str(text)[:limit].replace("`", "'")


def jail_staff_only():
    """
    Allows: Administrator, Moderate Members, or the Jail Staff role.
    (The bot owner is already allowed everywhere by the global owner bypass.)
    """

    async def predicate(ctx):
        if ctx.guild is None:
            raise commands.NoPrivateMessage()

        perms = ctx.author.guild_permissions
        if perms.administrator or perms.moderate_members:
            return True

        cog = ctx.bot.get_cog("Jail")
        role = cog.staff_role(ctx.guild) if cog else None
        if role is not None and role in ctx.author.roles:
            return True

        raise commands.CheckFailure(
            "You need the **Jail Staff** role to use jail commands."
        )

    return commands.check(predicate)


def case_embed(title, color, user=None, user_id=None, mod_name=None,
               reason=None, duration=None, dm_ok=None, roles_removed=None):
    """Simple log/case embed (same look for jail, release and logs)."""
    if user is not None:
        who = f"{user.mention} (`{user.name}`)"
    else:
        who = f"<@{user_id}>"
    lines = [f"**User:** {who}"]
    if mod_name:
        lines.append(f"**Moderator:** {clean(mod_name, 64)}")
    if duration:
        lines.append(f"**Duration:** {duration}")
    if reason:
        lines.append(f"**Reason:** {clean(reason)}")
    if dm_ok is not None:
        lines.append(f"**DM:** {'Sent' if dm_ok else 'Closed'}")
    if roles_removed is not None:
        lines.append(f"**Roles removed:** {roles_removed}")
    return discord.Embed(title=title, description="\n".join(lines), color=color)


class Jail(commands.Cog):
    emoji = "⛓️"
    desc = "Jail system with auto cell + log channels"

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.release_loop.start()

    async def cog_unload(self):
        self.release_loop.cancel()

    def jail_role(self, guild):
        rid = self.bot.cfg.get_int(guild.id, "jail_role")
        return guild.get_role(rid) if rid else None

    def staff_role(self, guild):
        rid = self.bot.cfg.get_int(guild.id, "jail_staff_role")
        return guild.get_role(rid) if rid else None

    @staticmethod
    async def _allow_staff(channel, staff, can_send=True):
        """Let the Jail Staff role see (and optionally talk in) a jail channel."""
        await channel.set_permissions(
            staff,
            overwrite=discord.PermissionOverwrite(
                view_channel=True,
                send_messages=can_send,
                read_message_history=True,
            ),
            reason="Jail setup",
        )

    # ---------- setup ----------
    @commands.hybrid_command(name="jailsetup")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True, manage_channels=True)
    async def jailsetup(self, ctx, staff_role: Optional[discord.Role] = None):
        """Auto-create the Jailed + Jail Staff roles, jail cell and jail log channels"""
        await ctx.defer()
        g, cfg = ctx.guild, self.bot.cfg

        # --- Jailed role (given to jailed members) ---
        role = self.jail_role(g)
        if not role:
            role = await g.create_role(name="Jailed", colour=discord.Colour.dark_grey(), reason="Jail setup")
            await cfg.set(g.id, "jail_role", role.id)
        await fast_deny_everywhere(g, role, "Jail setup")

        # --- Jail Staff role (can jail / unjail members) ---
        staff = self.staff_role(g)
        if staff_role is not None:
            staff = staff_role
            await cfg.set(g.id, "jail_staff_role", staff.id)
        elif not staff:
            staff = await g.create_role(
                name="Jail Staff",
                colour=discord.Colour.dark_red(),
                permissions=discord.Permissions.none(),
                reason="Jail setup",
            )
            await cfg.set(g.id, "jail_staff_role", staff.id)

        base = {
            g.default_role: discord.PermissionOverwrite(view_channel=False),
            g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
            staff: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }

        cat = g.get_channel(cfg.get_int(g.id, "jail_category") or 0)
        if not cat:
            cat = await g.create_category("⛓️ Jail", overwrites=base, reason="Jail setup")
            await cfg.set(g.id, "jail_category", cat.id)
        else:
            await self._allow_staff(cat, staff)

        cell = g.get_channel(cfg.get_int(g.id, "jail_cell") or 0)
        new_cell = False
        if not cell:
            ow = dict(base)
            ow[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
            cell = await g.create_text_channel("jail-cell", category=cat, overwrites=ow,
                                               topic="Jailed members can talk here.", reason="Jail setup")
            await cfg.set(g.id, "jail_cell", cell.id)
            new_cell = True
        else:
            await self._allow_staff(cell, staff)

        logch = g.get_channel(cfg.get_int(g.id, "jail_log") or 0)
        new_log = False
        if not logch:
            ow = dict(base)
            ow[role] = discord.PermissionOverwrite(view_channel=False)
            # Staff can read the log, but only the bot writes in it.
            ow[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True)
            logch = await g.create_text_channel("jail-log", category=cat, overwrites=ow,
                                                topic="All jail and release logs.", reason="Jail setup")
            await cfg.set(g.id, "jail_log", logch.id)
            new_log = True
        else:
            await self._allow_staff(logch, staff, can_send=False)

        if new_cell:
            ce = discord.Embed(
                title="Jail Cell",
                description="Jailed members can talk here.\nStaff will review your case.",
                color=DARK)
            await cell.send(embed=ce)
        if new_log:
            le = discord.Embed(
                title="Jail Log",
                description="Every jail and release is logged here.",
                color=DARK)
            await logch.send(embed=le)

        prefix = self.bot.prefix_for(g)
        e = discord.Embed(
            title="Jail System Ready",
            description=(
                f"**Jailed role:** {role.mention}\n"
                f"**Jail Staff role:** {staff.mention}\n"
                f"**Cell:** {cell.mention}\n"
                f"**Log:** {logch.mention}\n\n"
                f"Give {staff.mention} to members who should be able to jail people.\n\n"
                f"`{prefix}jail <member> [time] [reason]`\n"
                f"`{prefix}unjail <member>`\n"
                f"`{prefix}jaillist`"
            ),
            color=GREEN,
        )
        e.set_footer(text=f"Set up by {ctx.author.name}")
        await ctx.send(embed=e)

    # ---------- commands ----------
    @commands.hybrid_command(name="jail")
    @jail_staff_only()
    @commands.bot_has_permissions(manage_roles=True)
    async def jail(self, ctx, member: discord.Member, duration: Optional[str] = None, *, reason: Optional[str] = None):
        """Jail a member (optional duration like 1h, 30m, 2d)"""
        g = ctx.guild
        role = self.jail_role(g)
        if not role:
            return await embeds.fail(ctx, f"Jail isn't set up yet. Run `{self.bot.prefix_for(g)}jailsetup` first.")
        seconds = parse_duration(duration) if duration else None
        if duration and seconds is None:  # it was actually part of the reason
            reason = f"{duration} {reason or ''}".strip()
        reason = reason or "No reason provided"
        err = hierarchy_error(ctx, member)
        if err:
            return await embeds.fail(ctx, err)
        await ctx.defer()
        try:
            await restrict.apply(self.bot, g, member, "jail", role, f"Jailed by {ctx.author}: {reason}", seconds)
        except discord.HTTPException as e:
            return await embeds.fail(ctx, f"Couldn't jail them: {e}")

        dur = fmt_duration(seconds) if seconds else "Until released"
        dm = embeds.make(self.bot, g, kind="warn", title=f"You have been jailed in {g.name}")
        dm.colour = WHITE
        dm.add_field(name="Reason", value=reason, inline=False)
        dm.add_field(name="Duration", value=dur)
        dm.add_field(name="Moderator", value=str(ctx.author))
        dm_ok = await dm_user(member, dm)

        e = case_embed("Jail Applied", RED, member, mod_name=ctx.author.name,
                       reason=reason, duration=dur, dm_ok=dm_ok)
        await ctx.send(embed=e)

        cell = g.get_channel(self.bot.cfg.get_int(g.id, "jail_cell") or 0)
        if cell:
            ce = discord.Embed(
                title="Welcome to the Cell",
                description=(
                    f"**Duration:** {dur}\n"
                    f"**Reason:** {clean(reason)}\n\n"
                    "You can talk to staff here."
                ),
                color=DARK,
            )
            await cell.send(member.mention, embed=ce)
        ann = g.get_channel(self.bot.cfg.get_int(g.id, "announce_channel") or 0)
        if ann and ann.id != ctx.channel.id:
            await ann.send(embed=e)
        await send_log(self.bot, g, ("jail_log", "modlog"), e)

    @commands.hybrid_command(name="unjail")
    @jail_staff_only()
    @commands.bot_has_permissions(manage_roles=True)
    async def unjail(self, ctx, member: discord.Member):
        """Release a member from jail"""
        await ctx.defer()
        if await self._release(ctx.guild, member.id, "Released by moderator", ctx.author.name, announce_to=ctx):
            pass
        else:
            await embeds.fail(ctx, "That member isn't jailed.")

    @commands.hybrid_command(name="jaillist")
    @jail_staff_only()
    async def jaillist(self, ctx):
        """Show everyone currently in jail"""
        rows = await self.bot.db.fetchall(
            "SELECT user_id, reason, release_at FROM restrictions WHERE guild_id=? AND kind='jail'", ctx.guild.id)
        lines = []
        for r in rows:
            left = f"<t:{r['release_at']}:R>" if r["release_at"] else "manual release"
            lines.append(f"<@{r['user_id']}> — {clean(r['reason'], 60)} ({left})")
        e = discord.Embed(
            title="Jailed Members",
            description="\n".join(lines) or "Jail is empty.",
            color=DARK,
        )
        e.set_footer(text=f"Total: {len(lines)}")
        await ctx.send(embed=e)

    async def _release(self, guild, user_id, reason, mod_name, announce_to=None):
        role = self.jail_role(guild)
        try:
            done = await restrict.release(self.bot, guild, user_id, "jail", role.id if role else None, reason)
        except discord.HTTPException:
            log.exception("jail release failed")
            return False
        if done:
            member = guild.get_member(user_id)
            user = member or self.bot.get_user(user_id)
            e = case_embed("Jail Released", GREEN, user, user_id=user_id,
                           mod_name=mod_name, reason=reason)
            if announce_to is not None:
                await announce_to.send(embed=e)
            await send_log(self.bot, guild, ("jail_log", "modlog"), e)
            ann = guild.get_channel(self.bot.cfg.get_int(guild.id, "announce_channel") or 0)
            if ann and (announce_to is None or ann.id != announce_to.channel.id):
                await ann.send(embed=e)
            if member:
                dm = embeds.make(self.bot, guild, f"You were released from jail in **{guild.name}**.", "Released")
                dm.colour = WHITE
                await dm_user(member, dm)
        return done

    # ---------- background + events ----------
    @tasks.loop(seconds=30)
    async def release_loop(self):
        rows = await self.bot.db.fetchall(
            "SELECT guild_id, user_id FROM restrictions WHERE kind='jail' AND release_at IS NOT NULL AND release_at<=?",
            int(time.time()))
        for r in rows:
            g = self.bot.get_guild(r["guild_id"])
            if g:
                await self._release(g, r["user_id"], "Jail time is over", "Auto-release")

    @release_loop.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_member_join(self, member):
        row = await self.bot.db.fetchone(
            "SELECT 1 FROM restrictions WHERE guild_id=? AND user_id=? AND kind='jail'", member.guild.id, member.id)
        role = self.jail_role(member.guild)
        if row and role:
            try:
                await member.add_roles(role, reason="Left while jailed")
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        role = self.jail_role(channel.guild)
        if role and channel.name not in JAIL_NAMES:
            await deny_role(channel, role, "Jail role auto-lock")


async def setup(bot):
    await bot.add_cog(Jail(bot))