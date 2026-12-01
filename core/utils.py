import re

import discord
from discord.ext import commands

from . import embeds

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_DUR = re.compile(r"(\d+)([smhdw])")


def parse_duration(text):
    """'1h30m' -> 5400. Returns None if the text isn't a valid duration."""
    if not text:
        return None
    text = text.lower().replace(" ", "")
    found = _DUR.findall(text)
    if not found or "".join(n + u for n, u in found) != text:
        return None
    return sum(int(n) * UNITS[u] for n, u in found)


def fmt_duration(sec: int) -> str:
    parts = []
    for name, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if sec >= size:
            parts.append(f"{sec // size}{name}")
            sec %= size
    return " ".join(parts) or "0s"


def fill(text: str, **kw) -> str:
    """Safe placeholder replace ({user}, {level}...) that never raises on stray braces."""
    for k, v in kw.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def hierarchy_error(ctx, target):
    g = ctx.guild
    if target.id == ctx.author.id:
        return "You can't do that to yourself."
    if target.id == g.me.id:
        return "I can't do that to myself."
    if target.id == g.owner_id:
        return "You can't target the server owner."
    if ctx.author.id != g.owner_id and target.top_role >= ctx.author.top_role:
        return "That member's highest role is equal to or above yours."
    if target.top_role >= g.me.top_role:
        return "That member's highest role is above mine — move my role higher."
    return None


async def dm_user(user, embed) -> bool:
    try:
        await user.send(embed=embed)
        return True
    except (discord.Forbidden, discord.HTTPException):
        return False


async def send_log(bot, guild, keys, embed) -> bool:
    if isinstance(keys, str):
        keys = (keys,)
    for key in keys:
        cid = bot.cfg.get_int(guild.id, key)
        ch = guild.get_channel(cid) if cid else None
        if ch:
            try:
                await ch.send(embed=embed)
                return True
            except discord.HTTPException:
                pass
    return False


async def deny_role(channel, role, reason="Role lockdown"):
    try:
        await channel.set_permissions(
            role, view_channel=False, send_messages=False, connect=False,
            add_reactions=False, reason=reason,
        )
    except (discord.Forbidden, discord.HTTPException):
        pass


async def deny_role_everywhere(guild, role, reason="Role lockdown"):
    for ch in guild.channels:
        await deny_role(ch, role, reason)


async def is_whitelisted(bot, guild, user_id: int, action: str) -> bool:
    if user_id in (guild.owner_id, bot.user.id):
        return True
    member = guild.get_member(user_id)
    ids = [user_id] + ([r.id for r in member.roles] if member else [])
    marks = ",".join("?" * len(ids))
    row = await bot.db.fetchone(
        f"SELECT 1 FROM whitelist WHERE guild_id=? AND target_id IN ({marks}) AND action IN (?, 'all')",
        guild.id, *ids, action,
    )
    return row is not None


def owner_only():
    async def pred(ctx):
        if ctx.author.id == ctx.guild.owner_id or ctx.author.id in (ctx.bot.owner_ids or ()):
            return True
        raise commands.CheckFailure("Only the **server owner** can use this command.")
    return commands.check(pred)


async def group_help(ctx):
    cmd = ctx.command
    p = ctx.bot.prefix_for(ctx.guild)
    lines = []
    for c in sorted(cmd.commands, key=lambda c: c.name):
        sig = f" {c.signature}" if c.signature else ""
        lines.append(f"`{p}{c.qualified_name}{sig}`\n↳ {c.short_doc or '—'}")
    e = embeds.make(ctx.bot, ctx.guild, "\n".join(lines) or "No sub-commands.", f"📖 {cmd.qualified_name} commands")
    await ctx.send(embed=e)
