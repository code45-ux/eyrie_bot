"""
Amythical Leveling System  (cogs/level.py)
------------------------------------------
Features
  * Prefix + Slash (hybrid) commands:  ?level setup  /level setup  ...
  * Setup embed with buttons: Level Config / View Leaderboard / Disable Leveling
  * Interactive admin dashboard (toggles, XP values modal, channel selects)
  * Level-up Embed Builder (title / description / color / images / footer / mode)
  * Message XP (with cooldown) + Voice XP + global multiplier
  * Level role rewards, ignored channels
  * Pillow rank card + leaderboard (falls back to plain embeds if Pillow missing)
  * Rank card shows overall rank, chat rank + messages, voice rank + voice time

Requirements:
  pip install -U discord.py aiosqlite pillow

Intents needed (in your main file):
  intents = discord.Intents.default()
  intents.message_content = True
  intents.members = True
  intents.voice_states = True

Load it:
  await bot.load_extension("cogs.level")
  await bot.tree.sync()      # once, so the slash commands appear
"""

import asyncio
import io
import json
import math
import os
import time
from typing import Optional

import aiosqlite
import discord
from discord.ext import commands, tasks

try:
    from PIL import Image, ImageDraw, ImageFont

    PIL_OK = True
except ImportError:  # pragma: no cover
    PIL_OK = False

# ───────────────────────────── settings ─────────────────────────────
BOT_NAME = "Amythical"
PREFIX = "?"  # fallback only
DB_PATH = "data/amythical_level.db"
PER_PAGE = 10

DEFAULT_EMBED = {
    "title": "⭐ Level Up!",
    "description": "{user} just reached **Level {level}**!\nKeep chatting to climb higher.",
    "color": "5865F2",
    "thumbnail": "{avatar}",
    "image": "",
    "footer": "{server}",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS lvl_settings(
    guild_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    msg_enabled INTEGER NOT NULL DEFAULT 1,
    msg_xp INTEGER NOT NULL DEFAULT 20,
    msg_cooldown INTEGER NOT NULL DEFAULT 60,
    voice_enabled INTEGER NOT NULL DEFAULT 1,
    voice_xp INTEGER NOT NULL DEFAULT 6,
    multiplier REAL NOT NULL DEFAULT 1.0,
    levelup_channel INTEGER,
    levelup_mode TEXT NOT NULL DEFAULT 'embed',
    embed_json TEXT
);
CREATE TABLE IF NOT EXISTS lvl_users(
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    xp INTEGER NOT NULL DEFAULT 0,
    level INTEGER NOT NULL DEFAULT 0,
    messages INTEGER NOT NULL DEFAULT 0,
    voice_seconds INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS lvl_idx_users_xp ON lvl_users(guild_id, xp DESC);
CREATE TABLE IF NOT EXISTS lvl_level_roles(
    guild_id INTEGER NOT NULL,
    level INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    PRIMARY KEY(guild_id, level)
);
CREATE TABLE IF NOT EXISTS lvl_ignored_channels(
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    PRIMARY KEY(guild_id, channel_id)
);
CREATE TABLE IF NOT EXISTS lvl_activity(
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    hour INTEGER NOT NULL,
    msgs INTEGER NOT NULL DEFAULT 0,
    voice_seconds INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(guild_id, user_id, channel_id, hour)
);
CREATE INDEX IF NOT EXISTS lvl_idx_act_hour ON lvl_activity(guild_id, hour);
"""

LOOKBACK_DAYS = 14


# ───────────────────────────── helpers ─────────────────────────────
def xp_for_level(n: int) -> int:
    """XP needed to go from level n to n+1."""
    return 5 * n * n + 50 * n + 100


def level_from_xp(xp: int):
    """returns (level, progress_in_level, needed_for_next)"""
    lvl = 0
    while xp >= xp_for_level(lvl):
        xp -= xp_for_level(lvl)
        lvl += 1
    return lvl, xp, xp_for_level(lvl)


def parse_color(value) -> discord.Color:
    try:
        return discord.Color(int(str(value).lstrip("#"), 16))
    except (ValueError, TypeError):
        return discord.Color.blurple()


def on_off(flag, text_on="Active", text_off="Disabled") -> str:
    return f"🟢 `{text_on}`" if flag else f"🔴 `{text_off}`"


def fmt_duration(seconds: int) -> str:
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    return f"{h}h {m}m" if h else f"{m}m"


def valid_url(v: str) -> bool:
    return v == "{avatar}" or v.startswith(("http://", "https://"))


def _font(size: int):
    for name in (
        "assets/font.ttf",
        "arialbd.ttf",
        "Arial Bold.ttf",
        "DejaVuSans-Bold.ttf",
        "arial.ttf",
        "DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def _circle(data: Optional[bytes], size: int):
    if data:
        try:
            im = Image.open(io.BytesIO(data)).convert("RGBA").resize((size, size))
        except Exception:
            im = Image.new("RGBA", (size, size), (70, 72, 80, 255))
    else:
        im = Image.new("RGBA", (size, size), (70, 72, 80, 255))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    return out


def _draw_rank(avatar: Optional[bytes], name: str, d: dict) -> io.BytesIO:
    W, H = 934, 340
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.rounded_rectangle((0, 0, W - 1, H - 1), 28, fill=(24, 25, 28, 255))
    dr.rounded_rectangle((16, 16, W - 17, H - 17), 22, fill=(35, 37, 43, 255))
    img.alpha_composite(_circle(avatar, 180), (46, 80))
    dr.ellipse((42, 76, 230, 264), outline=(88, 101, 242, 255), width=4)

    white = (255, 255, 255, 255)
    grey = (190, 193, 202, 255)
    dr.text((260, 36), name[:22], font=_font(44), fill=white)
    dr.text((260, 92), f"Rank #{d['rank']}   •   Level {d['level']}", font=_font(32), fill=grey)
    dr.text((260, 142), f"Chat  #{d['msg_rank']}   •   {d['messages']:,} messages",
            font=_font(26), fill=white)
    dr.text((260, 180), f"Voice #{d['voice_rank']}   •   {fmt_duration(d['voice'])}",
            font=_font(26), fill=white)
    dr.text((260, 232), f"Total XP: {d['xp']:,}", font=_font(24), fill=(150, 153, 162, 255))
    dr.text((W - 50, 232), f"{d['prog']:,} / {d['need']:,} XP", font=_font(24), fill=white, anchor="ra")
    dr.rounded_rectangle((260, 272, 884, 308), 18, fill=(60, 62, 70, 255))
    ratio = d["prog"] / d["need"] if d["need"] else 0
    if ratio > 0:
        w = max(int(624 * ratio), 36)
        dr.rounded_rectangle((260, 272, 260 + w, 308), 18, fill=(88, 101, 242, 255))

    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


def _smooth(vals, passes=2):
    for _ in range(passes):
        n = len(vals)
        vals = [(vals[max(i - 1, 0)] + vals[i] + vals[min(i + 1, n - 1)]) / 3 for i in range(n)]
    return vals


def _draw_stats_card(avatar: Optional[bytes], info: dict, d: dict, st: dict) -> io.BytesIO:
    """Statbot-style card: ranks, messages, voice hours, top channels, chart."""
    W, H = 1000, 640
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    grey = (150, 153, 162, 255)
    panel = (44, 46, 52, 255)
    inner = (26, 27, 31, 255)
    chip = (20, 21, 24, 255)
    green = (60, 190, 80, 255)
    pink = (225, 80, 140, 255)

    dr.rounded_rectangle((0, 0, W - 1, H - 1), 24, fill=(30, 31, 35, 255))

    # ---- header
    img.alpha_composite(_circle(avatar, 96), (30, 28))
    dr.text((146, 24), info["name"][:17], font=_font(38), fill=white)
    dr.text((146, 72), info["guild"][:30], font=_font(22), fill=grey)
    dr.text((146, 100), f"Level {d['level']}  \u2022  {d['xp']:,} XP  \u2022  XP Rank #{d['rank']}",
            font=_font(20), fill=(88, 101, 242, 255))
    for x, label, val in ((560, "Created On", info["created"]), (770, "Joined On", info["joined"])):
        dr.rounded_rectangle((x, 56, x + 200, 108), 12, fill=panel)
        dr.rounded_rectangle((x + 8, 34, x + 112, 58), 8, fill=(70, 72, 80, 255))
        dr.text((x + 60, 46), label, font=_font(15), fill=white, anchor="mm")
        dr.text((x + 100, 84), val, font=_font(21), fill=white, anchor="mm")

    def box(b, title):
        dr.rounded_rectangle(b, 16, fill=panel)
        dr.text((b[0] + 18, b[1] + 14), title, font=_font(22), fill=white)

    # ---- row 1
    y0 = 150
    b1, b2, b3 = (30, y0, 330, y0 + 200), (350, y0, 650, y0 + 200), (670, y0, 970, y0 + 200)

    box(b1, "Server Ranks")
    for i, (label, val) in enumerate((("Message", st["msg_rank"]), ("Voice", st["voice_rank"]))):
        y = y0 + 58 + i * 66
        dr.rounded_rectangle((b1[0] + 16, y, b1[0] + 284, y + 54), 12, fill=inner)
        dr.rounded_rectangle((b1[0] + 16, y, b1[0] + 126, y + 54), 12, fill=chip)
        dr.text((b1[0] + 71, y + 27), label, font=_font(20), fill=white, anchor="mm")
        dr.text((b1[0] + 205, y + 27), f"#{val}", font=_font(26), fill=white, anchor="mm")

    def window_rows(b, title, idx, fmt, unit):
        box(b, title)
        for i, n in enumerate((1, 7, 14)):
            y = b[1] + 54 + i * 46
            dr.rounded_rectangle((b[0] + 16, y, b[0] + 284, y + 38), 10, fill=inner)
            dr.rounded_rectangle((b[0] + 16, y, b[0] + 76, y + 38), 10, fill=chip)
            dr.text((b[0] + 46, y + 19), f"{n}d", font=_font(20), fill=white, anchor="mm")
            num = fmt(st["win"][n][idx])
            dr.text((b[0] + 90, y + 19), num, font=_font(20), fill=white, anchor="lm")
            w = dr.textlength(num, font=_font(20))
            dr.text((b[0] + 90 + w + 6, y + 21), unit, font=_font(17), fill=grey, anchor="lm")

    window_rows(b2, "Messages", 0, lambda v: f"{v:,}", "messages")
    window_rows(b3, "Voice Activity", 1, lambda v: f"{v / 3600:.2f}", "hours")

    # ---- row 2
    y0 = 370
    b4, b5 = (30, y0, 470, y0 + 220), (490, y0, 970, y0 + 220)
    box(b4, "Top Channels")
    rows = (
        ("#", st["top_text"], lambda v: f"{v:,} messages"),
        ("VC", st["top_voice"], lambda v: f"{v / 3600:.2f} hours"),
    )
    for i, (sym, data, fmt) in enumerate(rows):
        y = y0 + 58 + i * 62
        dr.rounded_rectangle((b4[0] + 16, y, b4[0] + 424, y + 46), 12, fill=inner)
        dr.text((b4[0] + 40, y + 23), sym, font=_font(22), fill=grey, anchor="mm")
        if data:
            dr.text((b4[0] + 68, y + 23), data[0][:18], font=_font(20), fill=white, anchor="lm")
            dr.text((b4[0] + 408, y + 23), fmt(data[1]), font=_font(18), fill=grey, anchor="rm")
        else:
            dr.text((b4[0] + 68, y + 23), "No data yet", font=_font(20), fill=grey, anchor="lm")

    box(b5, "Charts")
    dr.ellipse((b5[2] - 215, y0 + 21, b5[2] - 203, y0 + 33), fill=green)
    dr.text((b5[2] - 196, y0 + 27), "Message", font=_font(17), fill=white, anchor="lm")
    dr.ellipse((b5[2] - 110, y0 + 21, b5[2] - 98, y0 + 33), fill=pink)
    dr.text((b5[2] - 91, y0 + 27), "Voice", font=_font(17), fill=white, anchor="lm")

    cx0, cx1, cy0, cy1 = b5[0] + 20, b5[2] - 20, y0 + 66, y0 + 200
    for series, color in ((st["msg_series"], green), (st["voice_series"], pink)):
        sm = _smooth(series)
        mx = max(sm) or 1
        n = len(sm)
        pts = [(cx0 + i * (cx1 - cx0) / (n - 1), cy1 - (v / mx) * (cy1 - cy0)) for i, v in enumerate(sm)]
        dr.line(pts, fill=color, width=3, joint="curve")

    # ---- footer
    dr.text((30, 614), f"Server Lookback: Last {LOOKBACK_DAYS} days \u2014 Timezone: UTC",
            font=_font(17), fill=grey, anchor="lm")
    dr.text((W - 30, 614), f"Powered by {BOT_NAME}", font=_font(17), fill=grey, anchor="rm")

    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


def _draw_lb(guild_name: str, rows: list) -> io.BytesIO:
    """rows = [(position, name, avatar_bytes, level, xp)]"""
    W, rowh = 900, 84
    H = 110 + len(rows) * rowh + 20
    img = Image.new("RGBA", (W, H), (24, 25, 28, 255))
    dr = ImageDraw.Draw(img)
    dr.text((40, 26), "LEADERBOARD", font=_font(42), fill=(255, 255, 255, 255))
    dr.text((W - 40, 40), guild_name[:28], font=_font(26), fill=(150, 153, 162, 255), anchor="ra")

    medal = {1: (255, 200, 40, 255), 2: (200, 205, 215, 255), 3: (205, 127, 50, 255)}
    y = 100
    for pos, name, av, lvl, xp in rows:
        dr.rounded_rectangle((24, y, W - 24, y + rowh - 10), 18, fill=(35, 37, 43, 255))
        dr.text(
            (70, y + (rowh - 10) // 2),
            f"#{pos}",
            font=_font(30),
            fill=medal.get(pos, (190, 193, 202, 255)),
            anchor="mm",
        )
        img.alpha_composite(_circle(av, 56), (120, y + 9))
        dr.text((200, y + 8), name[:22], font=_font(28), fill=(255, 255, 255, 255))
        dr.text((200, y + 42), f"Level {lvl}", font=_font(20), fill=(88, 101, 242, 255))
        dr.text((W - 50, y + (rowh - 10) // 2), f"{xp:,} XP", font=_font(26),
                fill=(255, 255, 255, 255), anchor="rm")
        y += rowh

    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


async def admin_only(interaction: discord.Interaction) -> bool:
    perms = interaction.user.guild_permissions
    if perms.manage_guild or perms.administrator:
        return True
    await interaction.response.send_message(
        "❌ You need the **Manage Server** permission to use this.", ephemeral=True
    )
    return False


# ───────────────────────────── persistent views ─────────────────────────────
class SetupView(discord.ui.View):
    def __init__(self, cog: "Leveling"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Level Config", emoji="⚙️", style=discord.ButtonStyle.primary,
                       custom_id="amythical:lvl:config")
    async def config(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await admin_only(interaction):
            return
        view = ConfigView(self.cog, interaction.guild, interaction.user.id)
        await interaction.response.send_message(
            embed=await self.cog.config_embed(interaction.guild), view=view, ephemeral=True
        )

    @discord.ui.button(label="View Leaderboard", emoji="📊", style=discord.ButtonStyle.secondary,
                       custom_id="amythical:lvl:lb")
    async def leaderboard(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(thinking=True)
        kwargs = await self.cog.build_leaderboard(interaction.guild, 1)
        await interaction.followup.send(**kwargs)

    @discord.ui.button(label="Disable Leveling", emoji="🔴", style=discord.ButtonStyle.danger,
                       custom_id="amythical:lvl:disable")
    async def disable(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await admin_only(interaction):
            return
        await self.cog.update_settings(interaction.guild.id, enabled=0)
        e = discord.Embed(
            title="🔴 Leveling System Disabled",
            description="XP gain has been turned off. Existing XP and levels are **kept**.\n"
                        "Press the button below to enable it again.",
            color=discord.Color.red(),
        )
        await interaction.response.edit_message(embed=e, view=DisabledView(self.cog))


class DisabledView(discord.ui.View):
    def __init__(self, cog: "Leveling"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Enable Leveling", emoji="🟢", style=discord.ButtonStyle.success,
                       custom_id="amythical:lvl:enable")
    async def enable(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await admin_only(interaction):
            return
        await self.cog.update_settings(interaction.guild.id, enabled=1)
        s = await self.cog.get_settings(interaction.guild.id)
        await interaction.response.edit_message(
            embed=self.cog.setup_embed(interaction.guild, s, interaction.user, "⭐ Leveling System Activated"),
            view=SetupView(self.cog),
        )


# ───────────────────────────── config dashboard ─────────────────────────────
class XPModal(discord.ui.Modal, title="XP Settings"):
    def __init__(self, cog: "Leveling", view: "ConfigView", s: dict):
        super().__init__()
        self.cog, self.cview = cog, view
        self.msg_xp = discord.ui.TextInput(label="XP per message", default=str(s["msg_xp"]), max_length=4)
        self.cooldown = discord.ui.TextInput(label="Message cooldown (seconds)",
                                             default=str(s["msg_cooldown"]), max_length=4)
        self.voice_xp = discord.ui.TextInput(label="Voice XP per minute", default=str(s["voice_xp"]),
                                             max_length=4)
        self.mult = discord.ui.TextInput(label="Global multiplier (0.1 - 10)",
                                         default=str(s["multiplier"]), max_length=5)
        for item in (self.msg_xp, self.cooldown, self.voice_xp, self.mult):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            msg_xp = int(self.msg_xp.value)
            cd = int(self.cooldown.value)
            vxp = int(self.voice_xp.value)
            mult = float(self.mult.value)
        except ValueError:
            return await interaction.response.send_message("❌ Please enter valid numbers.", ephemeral=True)
        if not (0 <= msg_xp <= 1000 and 0 <= vxp <= 1000 and 0 <= cd <= 3600 and 0.1 <= mult <= 10):
            return await interaction.response.send_message(
                "❌ Out of range. (XP 0-1000, cooldown 0-3600s, multiplier 0.1-10)", ephemeral=True
            )
        await self.cog.update_settings(
            interaction.guild.id, msg_xp=msg_xp, msg_cooldown=cd, voice_xp=vxp, multiplier=round(mult, 2)
        )
        await self.cview.refresh(interaction)


class ConfigView(discord.ui.View):
    def __init__(self, cog: "Leveling", guild: discord.Guild, owner_id: int):
        super().__init__(timeout=600)
        self.cog, self.guild, self.owner_id = cog, guild, owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("❌ This dashboard isn't yours.", ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            content=None, embed=await self.cog.config_embed(self.guild), view=self
        )

    async def _toggle(self, interaction: discord.Interaction, key: str):
        s = await self.cog.get_settings(self.guild.id)
        await self.cog.update_settings(self.guild.id, **{key: 0 if s[key] else 1})
        await self.refresh(interaction)

    @discord.ui.button(label="System", emoji="🔌", style=discord.ButtonStyle.secondary, row=0)
    async def t_system(self, interaction, button):
        await self._toggle(interaction, "enabled")

    @discord.ui.button(label="Message XP", emoji="💬", style=discord.ButtonStyle.secondary, row=0)
    async def t_msg(self, interaction, button):
        await self._toggle(interaction, "msg_enabled")

    @discord.ui.button(label="Voice XP", emoji="🎙️", style=discord.ButtonStyle.secondary, row=0)
    async def t_voice(self, interaction, button):
        await self._toggle(interaction, "voice_enabled")

    @discord.ui.button(label="Edit XP Values", emoji="✏️", style=discord.ButtonStyle.primary, row=1)
    async def edit_xp(self, interaction, button):
        s = await self.cog.get_settings(self.guild.id)
        await interaction.response.send_modal(XPModal(self.cog, self, s))

    @discord.ui.button(label="Embed Builder", emoji="🎨", style=discord.ButtonStyle.primary, row=1)
    async def embed_builder(self, interaction, button):
        view = EmbedBuilderView(self.cog, self.guild, interaction.user)
        await interaction.response.edit_message(**await view.render(), view=view)

    @discord.ui.button(label="Close", emoji="✖️", style=discord.ButtonStyle.danger, row=1)
    async def close(self, interaction, button):
        await interaction.response.edit_message(content="Dashboard closed.", embed=None, view=None)
        self.stop()

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text],
                       placeholder="📢 Select the level-up channel (clear = same channel)",
                       min_values=0, max_values=1, row=2)
    async def pick_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        ch = select.values[0] if select.values else None
        await self.cog.update_settings(self.guild.id, levelup_channel=ch.id if ch else None)
        await self.refresh(interaction)

    @discord.ui.select(cls=discord.ui.ChannelSelect,
                       channel_types=[discord.ChannelType.text, discord.ChannelType.voice],
                       placeholder="🚫 Select ignored channels (replaces the list)",
                       min_values=0, max_values=25, row=3)
    async def pick_ignored(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        await self.cog.set_ignored(self.guild.id, [c.id for c in select.values])
        await self.refresh(interaction)


# ───────────────────────────── embed builder ─────────────────────────────
class EmbedTextModal(discord.ui.Modal, title="Level-up Message Text"):
    def __init__(self, cog, view: "EmbedBuilderView", data: dict):
        super().__init__()
        self.cog, self.bview = cog, view
        self.t_title = discord.ui.TextInput(label="Title", default=data.get("title", ""),
                                            required=False, max_length=200)
        self.t_desc = discord.ui.TextInput(label="Description / Text", default=data.get("description", ""),
                                           style=discord.TextStyle.paragraph, max_length=1500)
        self.t_footer = discord.ui.TextInput(label="Footer", default=data.get("footer", ""),
                                             required=False, max_length=200)
        self.t_color = discord.ui.TextInput(label="Color (hex, e.g. 5865F2)",
                                            default=data.get("color", "5865F2"), max_length=7)
        for i in (self.t_title, self.t_desc, self.t_footer, self.t_color):
            self.add_item(i)

    async def on_submit(self, interaction: discord.Interaction):
        data = (await self.cog.get_settings(interaction.guild.id))["embed"]
        data.update(title=self.t_title.value, description=self.t_desc.value,
                    footer=self.t_footer.value, color=self.t_color.value.lstrip("#"))
        await self.cog.update_settings(interaction.guild.id, embed=data)
        await interaction.response.edit_message(**await self.bview.render(), view=self.bview)


class EmbedImageModal(discord.ui.Modal, title="Level-up Images"):
    def __init__(self, cog, view: "EmbedBuilderView", data: dict):
        super().__init__()
        self.cog, self.bview = cog, view
        self.thumb = discord.ui.TextInput(label="Thumbnail URL (or {avatar})",
                                          default=data.get("thumbnail", ""), required=False, max_length=500)
        self.image = discord.ui.TextInput(label="Big image URL", default=data.get("image", ""),
                                          required=False, max_length=500)
        self.add_item(self.thumb)
        self.add_item(self.image)

    async def on_submit(self, interaction: discord.Interaction):
        t, im = self.thumb.value.strip(), self.image.value.strip()
        if (t and not valid_url(t)) or (im and not valid_url(im)):
            return await interaction.response.send_message(
                "❌ URLs must start with http:// or https:// (thumbnail can also be `{avatar}`).",
                ephemeral=True,
            )
        data = (await self.cog.get_settings(interaction.guild.id))["embed"]
        data.update(thumbnail=t, image=im)
        await self.cog.update_settings(interaction.guild.id, embed=data)
        await interaction.response.edit_message(**await self.bview.render(), view=self.bview)


class EmbedBuilderView(discord.ui.View):
    MODES = ["embed", "text", "off"]

    def __init__(self, cog: "Leveling", guild: discord.Guild, owner: discord.Member):
        super().__init__(timeout=600)
        self.cog, self.guild, self.owner = cog, guild, owner

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner.id:
            await interaction.response.send_message("❌ This builder isn't yours.", ephemeral=True)
            return False
        return True

    async def render(self) -> dict:
        s = await self.cog.get_settings(self.guild.id)
        header = (
            f"🎨 **Level-up Message Builder** — mode: `{s['levelup_mode']}`\n"
            "Placeholders: `{user}` `{username}` `{level}` `{xp}` `{server}` (and `{avatar}` for images)\n"
            "**Preview:**"
        )
        if s["levelup_mode"] == "off":
            return {"content": header + "\n*Level-up announcements are turned off.*", "embed": None}
        data = self.cog.render_levelup(self.owner, 5, 1234, s)
        if s["levelup_mode"] == "text":
            return {"content": header + "\n" + data["content"], "embed": None}
        return {"content": header, "embed": data["embed"]}

    @discord.ui.button(label="Edit Text", emoji="📝", style=discord.ButtonStyle.primary, row=0)
    async def edit_text(self, interaction, button):
        s = await self.cog.get_settings(self.guild.id)
        await interaction.response.send_modal(EmbedTextModal(self.cog, self, s["embed"]))

    @discord.ui.button(label="Edit Images", emoji="🖼️", style=discord.ButtonStyle.primary, row=0)
    async def edit_images(self, interaction, button):
        s = await self.cog.get_settings(self.guild.id)
        await interaction.response.send_modal(EmbedImageModal(self.cog, self, s["embed"]))

    @discord.ui.button(label="Switch Mode", emoji="🔁", style=discord.ButtonStyle.secondary, row=0)
    async def switch_mode(self, interaction, button):
        s = await self.cog.get_settings(self.guild.id)
        nxt = self.MODES[(self.MODES.index(s["levelup_mode"]) + 1) % len(self.MODES)]
        await self.cog.update_settings(self.guild.id, levelup_mode=nxt)
        await interaction.response.edit_message(**await self.render(), view=self)

    @discord.ui.button(label="Reset", emoji="♻️", style=discord.ButtonStyle.danger, row=1)
    async def reset(self, interaction, button):
        await self.cog.update_settings(self.guild.id, embed=dict(DEFAULT_EMBED), levelup_mode="embed")
        await interaction.response.edit_message(**await self.render(), view=self)

    @discord.ui.button(label="Back", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction, button):
        view = ConfigView(self.cog, self.guild, self.owner.id)
        await interaction.response.edit_message(
            content=None, embed=await self.cog.config_embed(self.guild), view=view
        )


# ───────────────────────────── the cog ─────────────────────────────
class Leveling(commands.Cog, name="Leveling"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None
        self.cache: dict = {}
        self.ignored_cache: dict = {}
        self.cooldowns: dict = {}
        self._tick = 0

    # ---------- lifecycle ----------
    async def cog_load(self):
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        await self.db.commit()
        self.bot.add_view(SetupView(self))
        self.bot.add_view(DisabledView(self))
        self.voice_loop.start()

    async def cog_unload(self):
        self.voice_loop.cancel()
        if self.db:
            await self.db.close()

    async def cog_command_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            return await ctx.send("❌ You need the **Manage Server** permission for that.", ephemeral=True)
        if isinstance(error, commands.NoPrivateMessage):
            return await ctx.send("❌ Server only command.")
        if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
            return await ctx.send(f"❌ {error}", ephemeral=True)
        raise error

    # ---------- settings ----------
    async def get_settings(self, gid: int) -> dict:
        if gid in self.cache:
            return self.cache[gid]
        async with self.db.execute("SELECT * FROM lvl_settings WHERE guild_id=?", (gid,)) as cur:
            row = await cur.fetchone()
        if row is None:
            await self.db.execute("INSERT INTO lvl_settings(guild_id) VALUES(?)", (gid,))
            await self.db.commit()
            async with self.db.execute("SELECT * FROM lvl_settings WHERE guild_id=?", (gid,)) as cur:
                row = await cur.fetchone()
        s = dict(row)
        s["embed"] = json.loads(s["embed_json"]) if s["embed_json"] else dict(DEFAULT_EMBED)
        self.cache[gid] = s
        return s

    async def update_settings(self, gid: int, **kw):
        await self.get_settings(gid)
        if "embed" in kw:
            kw["embed_json"] = json.dumps(kw.pop("embed"))
        cols = ", ".join(f"{k}=?" for k in kw)
        await self.db.execute(f"UPDATE lvl_settings SET {cols} WHERE guild_id=?", (*kw.values(), gid))
        await self.db.commit()
        self.cache.pop(gid, None)

    async def get_ignored(self, gid: int) -> set:
        if gid not in self.ignored_cache:
            async with self.db.execute("SELECT channel_id FROM lvl_ignored_channels WHERE guild_id=?", (gid,)) as c:
                self.ignored_cache[gid] = {r[0] for r in await c.fetchall()}
        return self.ignored_cache[gid]

    async def set_ignored(self, gid: int, ids: list):
        await self.db.execute("DELETE FROM lvl_ignored_channels WHERE guild_id=?", (gid,))
        await self.db.executemany("INSERT INTO lvl_ignored_channels VALUES(?,?)", [(gid, i) for i in ids])
        await self.db.commit()
        self.ignored_cache.pop(gid, None)

    async def get_level_roles(self, gid: int) -> list:
        async with self.db.execute(
            "SELECT level, role_id FROM lvl_level_roles WHERE guild_id=? ORDER BY level", (gid,)
        ) as c:
            return [(r["level"], r["role_id"]) for r in await c.fetchall()]

    # ---------- embeds ----------
    def setup_embed(self, guild: discord.Guild, s: dict, user: discord.abc.User, title: str) -> discord.Embed:
        chat = f"🟢 `{s['msg_xp']} XP` · `{s['msg_cooldown']}s`" if s["msg_enabled"] else "🔴 `Off`"
        voice = f"🟢 `{s['voice_xp']} XP / min`" if s["voice_enabled"] else "🔴 `Off`"
        ch = f"<#{s['levelup_channel']}>" if s["levelup_channel"] else "`Same channel`"

        e = discord.Embed(
            title=title,
            description=f"Members now earn XP from chat and voice in **{guild.name}**.",
            color=discord.Color.from_rgb(43, 45, 49),
        )
        e.add_field(name="💬 Chat XP", value=chat, inline=True)
        e.add_field(name="🎙️ Voice XP", value=voice, inline=True)
        e.add_field(name="✨ Multiplier", value=f"`x{s['multiplier']:.2f}`", inline=True)
        e.add_field(name="📢 Level-up Channel", value=ch, inline=False)
        e.add_field(name="Commands",
                    value="`rank` · `level lb` · `level config` · `level roles`", inline=False)
        if guild.icon:
            e.set_thumbnail(url=guild.icon.url)
        e.set_footer(text=f"Activated by {user} • {BOT_NAME} Leveling", icon_url=user.display_avatar.url)
        return e

    async def config_embed(self, guild: discord.Guild) -> discord.Embed:
        s = await self.get_settings(guild.id)
        ignored = await self.get_ignored(guild.id)
        roles = await self.get_level_roles(guild.id)
        ch = f"<#{s['levelup_channel']}>" if s["levelup_channel"] else "`Same channel`"
        e = discord.Embed(
            title="⚙️ Leveling Configuration",
            color=discord.Color.blurple(),
            description=(
                f"• **System:** {on_off(s['enabled'], 'Enabled', 'Disabled')}\n"
                f"• **Message XP:** {on_off(s['msg_enabled'])} — `{s['msg_xp']}` XP / `{s['msg_cooldown']}s` cooldown\n"
                f"• **Voice XP:** {on_off(s['voice_enabled'])} — `{s['voice_xp']}` XP / min\n"
                f"• **Multiplier:** `x{s['multiplier']:.2f}`\n"
                f"• **Level-up Channel:** {ch}\n"
                f"• **Level-up Mode:** `{s['levelup_mode']}`\n"
                f"• **Ignored Channels:** `{len(ignored)}`\n"
                f"• **Role Rewards:** `{len(roles)}`"
            ),
        )
        e.set_footer(text="Use the buttons & menus below • Role rewards: level addrole / removerole")
        return e

    def render_levelup(self, member: discord.Member, level: int, xp: int, s: dict) -> dict:
        d = s["embed"]

        def fmt(t: str) -> str:
            return (
                (t or "")
                .replace("{user}", member.mention)
                .replace("{username}", member.display_name)
                .replace("{level}", str(level))
                .replace("{xp}", f"{xp:,}")
                .replace("{server}", member.guild.name)
            )

        if s["levelup_mode"] == "text":
            return {"content": fmt(d.get("description")) or f"{member.mention} reached level {level}!",
                    "allowed_mentions": discord.AllowedMentions(users=[member])}
        e = discord.Embed(
            title=fmt(d.get("title")) or None,
            description=fmt(d.get("description")) or None,
            color=parse_color(d.get("color")),
        )
        if not e.title and not e.description:
            e.description = f"{member.mention} reached **Level {level}**!"
        for key, setter in (("thumbnail", e.set_thumbnail), ("image", e.set_image)):
            v = d.get(key, "")
            if v == "{avatar}":
                setter(url=member.display_avatar.url)
            elif v:
                setter(url=v)
        if d.get("footer"):
            e.set_footer(text=fmt(d["footer"]))
        return {"content": member.mention, "embed": e,
                "allowed_mentions": discord.AllowedMentions(users=[member])}

    # ---------- xp engine ----------
    async def add_xp(self, member: discord.Member, amount: int, source: str,
                     channel: Optional[discord.abc.Messageable] = None):
        if amount <= 0:
            return
        gid, uid = member.guild.id, member.id
        await self.db.execute("INSERT OR IGNORE INTO lvl_users(guild_id,user_id) VALUES(?,?)", (gid, uid))
        async with self.db.execute("SELECT xp, level FROM lvl_users WHERE guild_id=? AND user_id=?", (gid, uid)) as c:
            row = await c.fetchone()
        old_level = row["level"]
        new_xp = row["xp"] + amount
        new_level = level_from_xp(new_xp)[0]
        extra = ", voice_seconds=voice_seconds+60" if source == "voice" else ""
        await self.db.execute(
            f"UPDATE lvl_users SET xp=?, level=?{extra} WHERE guild_id=? AND user_id=?",
            (new_xp, new_level, gid, uid),
        )
        await self.db.commit()
        if new_level > old_level:
            await self.on_level_up(member, new_level, new_xp, channel)

    async def sync_roles(self, member: discord.Member, level: int):
        rewards = await self.get_level_roles(member.guild.id)
        to_add = []
        for lvl, rid in rewards:
            role = member.guild.get_role(rid)
            if role and lvl <= level and role not in member.roles and role < member.guild.me.top_role:
                to_add.append(role)
        if to_add:
            try:
                await member.add_roles(*to_add, reason="Level role reward")
            except discord.HTTPException:
                pass

    async def on_level_up(self, member, level, xp, channel):
        await self.sync_roles(member, level)
        s = await self.get_settings(member.guild.id)
        if s["levelup_mode"] == "off":
            return
        target = member.guild.get_channel(s["levelup_channel"]) if s["levelup_channel"] else channel
        if target is None:
            return
        try:
            await target.send(**self.render_levelup(member, level, xp, s))
        except discord.HTTPException:
            pass

    async def _bump_activity(self, gid: int, uid: int, channel_id: int, hour: int, msgs: int, voice: int):
        await self.db.execute(
            "INSERT INTO lvl_activity(guild_id,user_id,channel_id,hour,msgs,voice_seconds) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(guild_id,user_id,channel_id,hour) DO UPDATE SET "
            "msgs=msgs+excluded.msgs, voice_seconds=voice_seconds+excluded.voice_seconds",
            (gid, uid, channel_id, hour, msgs, voice),
        )

    async def count_message(self, member: discord.Member, channel_id: int):
        """Counts every message (even while on XP cooldown) for chat rank + stats."""
        gid, uid = member.guild.id, member.id
        await self.db.execute("INSERT OR IGNORE INTO lvl_users(guild_id,user_id) VALUES(?,?)", (gid, uid))
        await self.db.execute("UPDATE lvl_users SET messages=messages+1 WHERE guild_id=? AND user_id=?", (gid, uid))
        await self._bump_activity(gid, uid, channel_id, int(time.time()) // 3600, 1, 0)
        await self.db.commit()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        s = await self.get_settings(message.guild.id)
        if not s["enabled"] or not s["msg_enabled"]:
            return
        if message.channel.id in await self.get_ignored(message.guild.id):
            return
        await self.count_message(message.author, message.channel.id)
        key = (message.guild.id, message.author.id)
        now = time.monotonic()
        if now - self.cooldowns.get(key, 0) < s["msg_cooldown"]:
            return
        self.cooldowns[key] = now
        await self.add_xp(message.author, int(round(s["msg_xp"] * s["multiplier"])), "msg", message.channel)

    @tasks.loop(seconds=60)
    async def voice_loop(self):
        self._tick += 1
        if self._tick % 60 == 0:  # roughly once an hour: drop stats older than the lookback
            try:
                cutoff = int(time.time()) // 3600 - 24 * (LOOKBACK_DAYS + 1)
                await self.db.execute("DELETE FROM lvl_activity WHERE hour < ?", (cutoff,))
                await self.db.commit()
            except Exception as exc:
                print(f"[leveling] cleanup error: {exc!r}")

        hour = int(time.time()) // 3600
        for guild in self.bot.guilds:
            try:
                s = await self.get_settings(guild.id)
                if not s["enabled"]:
                    continue
                ignored = await self.get_ignored(guild.id)
                amount = int(round(s["voice_xp"] * s["multiplier"]))
                for vc in guild.voice_channels:
                    if vc.id in ignored or vc == guild.afk_channel:
                        continue
                    humans = [m for m in vc.members if not m.bot]
                    # voice time for the stats card: everyone sitting in a voice channel
                    for m in humans:
                        await self._bump_activity(guild.id, m.id, vc.id, hour, 0, 60)
                    # voice XP: needs 2+ people and not deafened
                    if not s["voice_enabled"] or len(humans) < 2:
                        continue
                    for m in humans:
                        if m.voice and (m.voice.self_deaf or m.voice.deaf):
                            continue
                        await self.add_xp(m, amount, "voice")
                await self.db.commit()
            except Exception as exc:  # keep the loop alive
                print(f"[leveling] voice loop error in {guild.id}: {exc!r}")

    @voice_loop.before_loop
    async def _before_voice(self):
        await self.bot.wait_until_ready()

    # ---------- data helpers ----------
    async def get_user(self, gid: int, uid: int) -> dict:
        async with self.db.execute("SELECT * FROM lvl_users WHERE guild_id=? AND user_id=?", (gid, uid)) as c:
            row = await c.fetchone()
        xp = row["xp"] if row else 0
        async with self.db.execute("SELECT COUNT(*) FROM lvl_users WHERE guild_id=? AND xp>?", (gid, xp)) as c:
            pos = (await c.fetchone())[0] + 1
        level, prog, need = level_from_xp(xp)
        msgs = row["messages"] if row else 0
        voice = row["voice_seconds"] if row else 0
        async with self.db.execute("SELECT COUNT(*) FROM lvl_users WHERE guild_id=? AND messages>?", (gid, msgs)) as c:
            msg_rank = (await c.fetchone())[0] + 1
        async with self.db.execute("SELECT COUNT(*) FROM lvl_users WHERE guild_id=? AND voice_seconds>?", (gid, voice)) as c:
            voice_rank = (await c.fetchone())[0] + 1
        return {"xp": xp, "level": level, "prog": prog, "need": need, "rank": pos,
                "messages": msgs, "voice": voice,
                "msg_rank": msg_rank, "voice_rank": voice_rank}

    async def get_stats(self, guild: discord.Guild, member: discord.Member) -> dict:
        gid, uid = guild.id, member.id
        now_hour = int(time.time()) // 3600
        since = {n: now_hour - 24 * n + 1 for n in (1, 7, LOOKBACK_DAYS)}

        win = {}
        for n, h in since.items():
            async with self.db.execute(
                "SELECT COALESCE(SUM(msgs),0), COALESCE(SUM(voice_seconds),0) FROM lvl_activity "
                "WHERE guild_id=? AND user_id=? AND hour>=?", (gid, uid, h)
            ) as c:
                m, v = await c.fetchone()
            win[n] = (m, v)
        m14, v14 = win[LOOKBACK_DAYS]
        h14 = since[LOOKBACK_DAYS]

        async with self.db.execute(
            "SELECT COUNT(*) FROM (SELECT user_id FROM lvl_activity WHERE guild_id=? AND hour>=? "
            "GROUP BY user_id HAVING SUM(msgs)>?)", (gid, h14, m14)
        ) as c:
            msg_rank = (await c.fetchone())[0] + 1
        async with self.db.execute(
            "SELECT COUNT(*) FROM (SELECT user_id FROM lvl_activity WHERE guild_id=? AND hour>=? "
            "GROUP BY user_id HAVING SUM(voice_seconds)>?)", (gid, h14, v14)
        ) as c:
            voice_rank = (await c.fetchone())[0] + 1

        async def top(col: str):
            async with self.db.execute(
                f"SELECT channel_id, SUM({col}) AS s FROM lvl_activity WHERE guild_id=? AND user_id=? AND hour>=? "
                f"GROUP BY channel_id HAVING s>0 ORDER BY s DESC LIMIT 1", (gid, uid, h14)
            ) as c:
                row = await c.fetchone()
            if not row:
                return None
            ch = guild.get_channel(row[0])
            return (ch.name if ch else "deleted-channel", row[1])

        buckets = LOOKBACK_DAYS * 4  # 6-hour buckets for the chart
        msg_series, voice_series = [0] * buckets, [0] * buckets
        async with self.db.execute(
            "SELECT (?-hour)/6 AS b, SUM(msgs), SUM(voice_seconds) FROM lvl_activity "
            "WHERE guild_id=? AND user_id=? AND hour>=? GROUP BY b", (now_hour, gid, uid, h14)
        ) as c:
            for b, m, v in await c.fetchall():
                if 0 <= b < buckets:
                    msg_series[buckets - 1 - b] = m
                    voice_series[buckets - 1 - b] = v

        return {"win": win, "msg_rank": msg_rank, "voice_rank": voice_rank,
                "top_text": await top("msgs"), "top_voice": await top("voice_seconds"),
                "msg_series": msg_series, "voice_series": voice_series}

    @staticmethod
    async def _avatar(user) -> Optional[bytes]:
        try:
            return await user.display_avatar.replace(size=128, format="png").read()
        except Exception:
            return None

    async def build_leaderboard(self, guild: discord.Guild, page: int) -> dict:
        async with self.db.execute("SELECT COUNT(*) FROM lvl_users WHERE guild_id=? AND xp>0", (guild.id,)) as c:
            total = (await c.fetchone())[0]
        if total == 0:
            return {"content": "📭 Nobody has any XP yet. Start chatting!"}
        pages = math.ceil(total / PER_PAGE)
        page = max(1, min(page, pages))
        async with self.db.execute(
            "SELECT user_id, xp, level FROM lvl_users WHERE guild_id=? AND xp>0 ORDER BY xp DESC LIMIT ? OFFSET ?",
            (guild.id, PER_PAGE, (page - 1) * PER_PAGE),
        ) as c:
            data = await c.fetchall()

        users = [guild.get_member(r["user_id"]) or self.bot.get_user(r["user_id"]) for r in data]
        start = (page - 1) * PER_PAGE

        if not PIL_OK:
            lines = [
                f"`#{start + i + 1}` {u.mention if u else f'<@{r['user_id']}>'} — Level **{r['level']}** • `{r['xp']:,}` XP"
                for i, (r, u) in enumerate(zip(data, users))
            ]
            e = discord.Embed(title=f"🏆 {guild.name} Leaderboard", description="\n".join(lines),
                              color=discord.Color.gold())
            e.set_footer(text=f"Page {page}/{pages}")
            return {"embed": e}

        avatars = await asyncio.gather(*(self._avatar(u) if u else asyncio.sleep(0, None) for u in users))
        rows = [
            (start + i + 1, u.display_name if u else "Unknown User", av, r["level"], r["xp"])
            for i, (r, u, av) in enumerate(zip(data, users, avatars))
        ]
        buf = await asyncio.to_thread(_draw_lb, guild.name, rows)
        return {"file": discord.File(buf, "leaderboard.png"), "content": f"Page **{page}/{pages}**"}

    # ───────────── commands ─────────────
    @commands.hybrid_group(name="level", aliases=["lvl"], invoke_without_command=True,
                           fallback="status", description="Leveling system status")
    @commands.guild_only()
    async def level(self, ctx: commands.Context):
        s = await self.get_settings(ctx.guild.id)
        if not s["enabled"]:
            return await ctx.send(f"🔴 Leveling is disabled. An admin can enable it with `{ctx.clean_prefix}level setup`.")
        await ctx.send(embed=self.setup_embed(ctx.guild, s, ctx.author, "⭐ Leveling System"),
                       view=SetupView(self))

    @level.command(name="setup", description="Enable the leveling system")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def level_setup(self, ctx: commands.Context):
        await self.update_settings(ctx.guild.id, enabled=1)
        s = await self.get_settings(ctx.guild.id)
        await ctx.send(embed=self.setup_embed(ctx.guild, s, ctx.author, "⭐ Leveling System Activated"),
                       view=SetupView(self))

    @level.command(name="config", description="Open the interactive admin dashboard")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def level_config(self, ctx: commands.Context):
        view = ConfigView(self, ctx.guild, ctx.author.id)
        await ctx.send(embed=await self.config_embed(ctx.guild), view=view)

    @level.command(name="disable", description="Disable the leveling system")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def level_disable(self, ctx: commands.Context):
        await self.update_settings(ctx.guild.id, enabled=0)
        await ctx.send("🔴 Leveling system disabled. XP and levels are kept.")

    @level.command(name="lb", aliases=["leaderboard", "top"], description="Show the leaderboard")
    @commands.guild_only()
    async def level_lb(self, ctx: commands.Context, page: int = 1):
        await ctx.defer()
        await ctx.send(**await self.build_leaderboard(ctx.guild, page))

    @commands.hybrid_command(name="leaderboard", aliases=["lb", "top"], description="Show the leaderboard")
    @commands.guild_only()
    async def leaderboard(self, ctx: commands.Context, page: int = 1):
        await ctx.defer()
        await ctx.send(**await self.build_leaderboard(ctx.guild, page))

    @commands.hybrid_command(name="rank", aliases=["xp", "rk"], description="Show your (or someone's) rank card")
    @commands.guild_only()
    async def rank(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        s = await self.get_settings(ctx.guild.id)
        if not s["enabled"]:
            return await ctx.send("🔴 Leveling is disabled in this server.")
        if member.bot:
            return await ctx.send("🤖 Bots don't earn XP.")
        await ctx.defer()
        d = await self.get_user(ctx.guild.id, member.id)
        st = await self.get_stats(ctx.guild, member)
        if PIL_OK:
            av = await self._avatar(member)
            fmt_date = lambda dt: f"{dt:%B} {dt.day}, {dt.year}" if dt else "Unknown"
            info = {
                "name": member.display_name,
                "guild": ctx.guild.name,
                "created": fmt_date(member.created_at),
                "joined": fmt_date(member.joined_at),
            }
            buf = await asyncio.to_thread(_draw_stats_card, av, info, d, st)
            return await ctx.send(file=discord.File(buf, "rank.png"))
        e = discord.Embed(title=f"{member.display_name}'s Rank", color=discord.Color.blurple())
        e.set_thumbnail(url=member.display_avatar.url)
        e.add_field(name="XP Rank", value=f"#{d['rank']}")
        e.add_field(name="Level", value=str(d["level"]))
        e.add_field(name="XP", value=f"{d['prog']:,}/{d['need']:,} (total {d['xp']:,})")
        e.add_field(name="Message Rank", value=f"#{st['msg_rank']}")
        e.add_field(name="Voice Rank", value=f"#{st['voice_rank']}")
        e.add_field(name=f"Last {LOOKBACK_DAYS} days",
                    value=f"{st['win'][LOOKBACK_DAYS][0]:,} messages\n{st['win'][LOOKBACK_DAYS][1] / 3600:.2f} hours voice")
        await ctx.send(embed=e)

    @level.command(name="toggle", description="Turn the leveling system on/off")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def level_toggle(self, ctx: commands.Context):
        s = await self.get_settings(ctx.guild.id)
        new = 0 if s["enabled"] else 1
        await self.update_settings(ctx.guild.id, enabled=new)
        await ctx.send("🟢 Leveling system **enabled**." if new else "🔴 Leveling system **disabled**.")

    # ----- level roles -----
    @level.command(name="roles", description="View level role rewards")
    @commands.guild_only()
    async def level_roles(self, ctx: commands.Context):
        rewards = await self.get_level_roles(ctx.guild.id)
        if not rewards:
            return await ctx.send("📭 No level roles set. Use `level addrole <level> <@role>`.")
        lines = [f"**Level {lvl}** → <@&{rid}>" for lvl, rid in rewards]
        await ctx.send(embed=discord.Embed(title="🎖️ Level Role Rewards", description="\n".join(lines),
                                           color=discord.Color.gold()),
                       allowed_mentions=discord.AllowedMentions.none())

    @level.command(name="addrole", description="Give a role at a certain level")
    @commands.guild_only()
    @commands.has_permissions(manage_roles=True, manage_guild=True)
    async def level_addrole(self, ctx: commands.Context, level: commands.Range[int, 1, 500], role: discord.Role):
        if role >= ctx.guild.me.top_role or role.managed:
            return await ctx.send("❌ I can't manage that role (it's above my top role or is a bot role).")
        await self.db.execute("INSERT OR REPLACE INTO lvl_level_roles VALUES(?,?,?)", (ctx.guild.id, level, role.id))
        await self.db.commit()
        await ctx.send(f"✅ Members reaching **Level {level}** will get {role.mention}.",
                       allowed_mentions=discord.AllowedMentions.none())

    @level.command(name="removerole", description="Remove a level role reward")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def level_removerole(self, ctx: commands.Context, level: int):
        cur = await self.db.execute("DELETE FROM lvl_level_roles WHERE guild_id=? AND level=?", (ctx.guild.id, level))
        await self.db.commit()
        await ctx.send("✅ Removed." if cur.rowcount else "❌ No role set for that level.")

    # ----- admin tools -----
    @level.command(name="setxp", description="Set a member's total XP")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def level_setxp(self, ctx: commands.Context, member: discord.Member, xp: commands.Range[int, 0, 100_000_000]):
        lvl = level_from_xp(xp)[0]
        await self.db.execute(
            "INSERT INTO lvl_users(guild_id,user_id,xp,level) VALUES(?,?,?,?) "
            "ON CONFLICT(guild_id,user_id) DO UPDATE SET xp=excluded.xp, level=excluded.level",
            (ctx.guild.id, member.id, xp, lvl),
        )
        await self.db.commit()
        await self.sync_roles(member, lvl)
        await ctx.send(f"✅ {member.mention} is now **Level {lvl}** with `{xp:,}` XP.",
                       allowed_mentions=discord.AllowedMentions.none())

    @level.command(name="reset", description="Reset a member's XP")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def level_reset(self, ctx: commands.Context, member: discord.Member):
        await self.db.execute("DELETE FROM lvl_users WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id))
        await self.db.commit()
        await ctx.send(f"✅ Reset XP for {member.mention}.", allowed_mentions=discord.AllowedMentions.none())


    # ----- maintenance -----
    @commands.command(name="syncguild", hidden=True)
    @commands.is_owner()
    @commands.guild_only()
    async def sync_guild(self, ctx: commands.Context):
        """Owner only: instantly register all slash commands in THIS server."""
        self.bot.tree.copy_global_to(guild=ctx.guild)
        synced = await self.bot.tree.sync(guild=ctx.guild)
        await ctx.send(f"✅ Synced **{len(synced)}** slash commands to this server. Press Ctrl+R in Discord.")

    @commands.command(name="cleancmds", hidden=True)
    @commands.is_owner()
    async def clean_cmds(self, ctx: commands.Context):
        """Owner only: wipe ALL slash commands registered on Discord (removes stale ones).
        Restart the bot afterwards so it re-syncs its real commands."""
        app_id = self.bot.application_id
        await self.bot.http.bulk_upsert_global_commands(app_id, [])
        for g in self.bot.guilds:
            await self.bot.http.bulk_upsert_guild_commands(app_id, g.id, [])
        await ctx.send("🧹 All slash commands wiped from Discord. **Restart the bot now** to re-sync the real ones, "
                       "then refresh Discord (Ctrl+R).")


async def setup(bot: commands.Bot):
    await bot.add_cog(Leveling(bot))