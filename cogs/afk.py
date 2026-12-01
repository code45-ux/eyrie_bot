"""
Professional AFK system  (cogs/afk.py)
--------------------------------------
Commands (prefix + slash):
  ?afk [reason]          set yourself AFK
  ?afkdm <on/off>        change DM alerts for mentions while AFK
  ?afkclear @member      (Manage Messages) remove someone's AFK

Features:
  * Clean embeds with reason + live "since" timestamp
  * One-time DM preference buttons (only the author can click)
  * Mention notice (auto-deletes) + optional DM with jump link
  * "Welcome Back" embed: time away, missed mentions, recent mentions
  * Own database (data/amythical_afk.db) -> no clash with other tables

Requirements: pip install -U discord.py aiosqlite
Intents: message_content + members
"""

import os
import re
import time
from typing import Optional

import aiosqlite
import discord
from discord.ext import commands

DB_PATH = "data/amythical_afk.db"

AMBER = discord.Color.from_rgb(242, 196, 109)
GREEN = discord.Color.from_rgb(126, 226, 168)
DARK = discord.Color.from_rgb(43, 45, 49)
BLURPLE = discord.Color.from_rgb(43, 45, 49)

GRACE_SECONDS = 5  # ignore messages right after setting AFK
NOTICE_COOLDOWN = 30  # seconds, per channel + afk user
MAX_PINGS_STORED = 25

SCHEMA = """
CREATE TABLE IF NOT EXISTS amy_afk_status(
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    since INTEGER NOT NULL,
    pings INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS amy_afk_prefs(
    user_id INTEGER PRIMARY KEY,
    dm INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS amy_afk_pings(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    author_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    at INTEGER NOT NULL
);
"""

INVITE_RE = re.compile(r"(discord\.gg|discord(?:app)?\.com/invite)/\S+", re.I)


def human(seconds: float) -> str:
    seconds = max(int(seconds), 0)
    parts = []
    for name, n in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= n:
            parts.append(f"{seconds // n}{name}")
            seconds %= n
    return " ".join(parts[:2]) or "0s"


def clean_reason(text: Optional[str]) -> str:
    text = (text or "").strip() or "No reason provided"
    text = discord.utils.escape_mentions(text)
    text = INVITE_RE.sub("[link removed]", text)
    return text[:100]


class DMPrefView(discord.ui.View):
    def __init__(self, cog: "Afk", author: discord.abc.User, reason: str, since: int):
        super().__init__(timeout=60)
        self.cog, self.author, self.reason, self.since = cog, author, reason, since
        self.message: Optional[discord.Message] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await interaction.response.send_message("❌ This prompt isn't for you.", ephemeral=True)
            return False
        return True

    async def _choose(self, interaction: discord.Interaction, value: bool):
        await self.cog.set_pref(self.author.id, value)
        await interaction.response.edit_message(
            embed=self.cog.set_embed(self.author, self.reason, self.since, value), view=None
        )
        self.stop()

    @discord.ui.button(label="DM me", emoji="✅", style=discord.ButtonStyle.success)
    async def dm_me(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._choose(interaction, True)

    @discord.ui.button(label="Don't DM", emoji="🔕", style=discord.ButtonStyle.secondary)
    async def dont_dm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._choose(interaction, False)

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


class Afk(commands.Cog, name="AFK"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None
        self.afk: dict = {}  # (guild_id, user_id) -> {"reason","since","pings"}
        self.prefs: dict = {}  # user_id -> bool
        self.notice_cd: dict = {}  # (channel_id, user_id) -> monotonic ts

    # ───────────── lifecycle ─────────────
    async def cog_load(self):
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        await self.db.commit()
        async with self.db.execute("SELECT * FROM amy_afk_status") as c:
            for r in await c.fetchall():
                self.afk[(r["guild_id"], r["user_id"])] = {
                    "reason": r["reason"], "since": r["since"], "pings": r["pings"]}
        async with self.db.execute("SELECT * FROM amy_afk_prefs") as c:
            for r in await c.fetchall():
                self.prefs[r["user_id"]] = bool(r["dm"])

    async def cog_unload(self):
        if self.db:
            await self.db.close()

    async def cog_command_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            return await ctx.send("❌ You need **Manage Messages** for that.", ephemeral=True)
        if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
            return await ctx.send(f"❌ {error}", ephemeral=True)
        if isinstance(error, commands.NoPrivateMessage):
            return
        raise error

    # ───────────── data ─────────────
    async def set_afk(self, gid: int, uid: int, reason: str) -> int:
        since = int(time.time())
        await self.db.execute("DELETE FROM amy_afk_pings WHERE guild_id=? AND user_id=?", (gid, uid))
        await self.db.execute(
            "INSERT OR REPLACE INTO amy_afk_status(guild_id,user_id,reason,since,pings) VALUES(?,?,?,?,0)",
            (gid, uid, reason, since))
        await self.db.commit()
        self.afk[(gid, uid)] = {"reason": reason, "since": since, "pings": 0}
        return since

    async def clear_afk(self, gid: int, uid: int) -> Optional[dict]:
        rec = self.afk.pop((gid, uid), None)
        await self.db.execute("DELETE FROM amy_afk_status WHERE guild_id=? AND user_id=?", (gid, uid))
        await self.db.commit()
        return rec

    async def set_pref(self, uid: int, value: bool):
        self.prefs[uid] = value
        await self.db.execute("INSERT OR REPLACE INTO amy_afk_prefs(user_id, dm) VALUES(?,?)", (uid, int(value)))
        await self.db.commit()

    async def log_ping(self, message: discord.Message, afk_user_id: int):
        gid = message.guild.id
        rec = self.afk[(gid, afk_user_id)]
        rec["pings"] += 1
        await self.db.execute("UPDATE amy_afk_status SET pings=pings+1 WHERE guild_id=? AND user_id=?",
                              (gid, afk_user_id))
        await self.db.execute(
            "INSERT INTO amy_afk_pings(guild_id,user_id,author_id,channel_id,message_id,at) VALUES(?,?,?,?,?,?)",
            (gid, afk_user_id, message.author.id, message.channel.id, message.id, int(time.time())))
        await self.db.execute(
            "DELETE FROM amy_afk_pings WHERE guild_id=? AND user_id=? AND id NOT IN "
            "(SELECT id FROM amy_afk_pings WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT ?)",
            (gid, afk_user_id, gid, afk_user_id, MAX_PINGS_STORED))
        await self.db.commit()

    async def recent_pings(self, gid: int, uid: int, limit: int = 5):
        async with self.db.execute(
            "SELECT * FROM amy_afk_pings WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT ?",
            (gid, uid, limit)) as c:
            return await c.fetchall()

    # ───────────── embeds ─────────────
    def set_embed(self, user: discord.abc.User, reason: str, since: int, dm_pref: Optional[bool]) -> discord.Embed:
        if dm_pref is None:
            alerts = "pick DM alerts below"
        else:
            alerts = "DM alerts on" if dm_pref else "DM alerts off"
        return discord.Embed(
            description=f"💤 {user.mention} is now AFK\n> {reason}\n-# Since <t:{since}:R> • {alerts}",
            color=AMBER,
        )

    # ───────────── commands ─────────────
    @commands.hybrid_command(name="afk", description="Set yourself as AFK with an optional reason")
    @commands.guild_only()
    async def afk_cmd(self, ctx: commands.Context, *, reason: Optional[str] = None):
        reason = clean_reason(reason)
        since = await self.set_afk(ctx.guild.id, ctx.author.id, reason)
        pref = self.prefs.get(ctx.author.id)
        embed = self.set_embed(ctx.author, reason, since, pref)
        none_mentions = discord.AllowedMentions.none()
        if pref is None:
            view = DMPrefView(self, ctx.author, reason, since)
            view.message = await ctx.send(embed=embed, view=view, allowed_mentions=none_mentions)
        else:
            await ctx.send(embed=embed, allowed_mentions=none_mentions)

    @commands.hybrid_command(name="afkdm", description="Turn DM alerts for mentions while AFK on or off")
    async def afkdm(self, ctx: commands.Context, enabled: bool):
        await self.set_pref(ctx.author.id, enabled)
        e = discord.Embed(
            description=("📩 You'll now get a **DM** when someone mentions you while AFK."
                         if enabled else "🔕 DM alerts for AFK mentions are now **off**."),
            color=BLURPLE)
        await ctx.send(embed=e, ephemeral=True)

    @commands.hybrid_command(name="afkclear", description="Remove a member's AFK status")
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    async def afkclear(self, ctx: commands.Context, member: discord.Member):
        rec = await self.clear_afk(ctx.guild.id, member.id)
        if not rec:
            return await ctx.send(f"ℹ️ {member.display_name} isn't AFK.", ephemeral=True)
        await ctx.send(f"✅ Removed AFK status for **{member.display_name}**.",
                       allowed_mentions=discord.AllowedMentions.none())

    # ───────────── listeners ─────────────
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        gid = message.guild.id

        # 1) author came back
        rec = self.afk.get((gid, message.author.id))
        if rec and time.time() - rec["since"] >= GRACE_SECONDS:
            ctx = await self.bot.get_context(message)
            if not (ctx.command and ctx.command.name == "afk"):
                await self.welcome_back(message, rec)

        # 2) someone mentioned an AFK member
        notices = []
        for m in message.mentions[:5]:
            if m.id == message.author.id or m.bot:
                continue
            r = self.afk.get((gid, m.id))
            if not r:
                continue
            await self.log_ping(message, m.id)
            if self.prefs.get(m.id):
                await self.dm_alert(message, m)
            key = (message.channel.id, m.id)
            now = time.monotonic()
            if now - self.notice_cd.get(key, 0) >= NOTICE_COOLDOWN:
                self.notice_cd[key] = now
                notices.append((m, r))

        if notices:
            lines = [
                f"💤 **{m.display_name}** is AFK — {r['reason']}\n-# since <t:{r['since']}:R>"
                for m, r in notices[:3]
            ]
            e = discord.Embed(description="\n".join(lines), color=DARK)
            try:
                await message.reply(embed=e, mention_author=False, delete_after=20,
                                    allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    async def dm_alert(self, message: discord.Message, afk_member: discord.Member):
        snippet = discord.utils.escape_mentions(message.content or "*(no text)*")
        snippet = discord.utils.escape_markdown(snippet)[:200]
        e = discord.Embed(
            description=f"📩 **{message.author.display_name}** mentioned you in {message.channel.mention}"
                        f" • [jump]({message.jump_url})\n> {snippet}\n-# {message.guild.name}",
            color=BLURPLE)
        try:
            await afk_member.send(embed=e)
        except discord.HTTPException:
            pass  # DMs closed

    async def welcome_back(self, message: discord.Message, rec: dict):
        gid, uid = message.guild.id, message.author.id
        pings = await self.recent_pings(gid, uid)
        away = human(time.time() - rec["since"])
        await self.clear_afk(gid, uid)

        text = (f"👋 Welcome back {message.author.mention}\n"
                f"-# Away for {away} • {rec['pings']} mention{'s' if rec['pings'] != 1 else ''} missed")
        if pings:
            text += "\n" + "\n".join(
                f"> <@{p['author_id']}> in <#{p['channel_id']}> • "
                f"[jump](https://discord.com/channels/{gid}/{p['channel_id']}/{p['message_id']})"
                for p in pings[:3]
            )
        e = discord.Embed(description=text, color=GREEN)
        try:
            await message.reply(embed=e, mention_author=False, delete_after=30,
                                allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Afk(bot))