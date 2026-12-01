"""Shared logic for jail + quarantine: strip roles, give a restriction role, restore later."""
import json
import time

import discord


async def apply(bot, guild, member, kind, role, reason, seconds=None):
    keep = [r for r in member.roles if not r.is_default() and (r.managed or r >= guild.me.top_role)]
    existing = await bot.db.fetchone(
        "SELECT roles FROM restrictions WHERE guild_id=? AND user_id=? AND kind=?", guild.id, member.id, kind
    )
    if existing:
        saved = json.loads(existing["roles"])
    else:
        saved = [r.id for r in member.roles if not r.is_default() and r not in keep and r != role]
    await member.edit(roles=keep + [role], reason=reason[:480])
    release_at = int(time.time()) + seconds if seconds else None
    await bot.db.execute(
        "INSERT INTO restrictions (guild_id,user_id,kind,roles,reason,release_at) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(guild_id,user_id,kind) DO UPDATE SET reason=excluded.reason, release_at=excluded.release_at",
        guild.id, member.id, kind, json.dumps(saved), reason, release_at,
    )
    if member.voice:
        try:
            await member.move_to(None)
        except discord.HTTPException:
            pass


async def release(bot, guild, user_id, kind, role_id, reason="Released"):
    """Returns True if the user had an active restriction."""
    row = await bot.db.fetchone(
        "SELECT roles FROM restrictions WHERE guild_id=? AND user_id=? AND kind=?", guild.id, user_id, kind
    )
    if not row:
        return False
    member = guild.get_member(user_id)
    if member:
        role = guild.get_role(role_id) if role_id else None
        saved = [guild.get_role(i) for i in json.loads(row["roles"])]
        saved = [r for r in saved if r and r < guild.me.top_role]
        keep = [r for r in member.roles if not r.is_default() and r != role]
        await member.edit(roles=list({*keep, *saved}), reason=reason[:480])
    await bot.db.execute(
        "DELETE FROM restrictions WHERE guild_id=? AND user_id=? AND kind=?", guild.id, user_id, kind
    )
    return True
