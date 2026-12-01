from __future__ import annotations

import asyncio
import copy
import datetime
import json
import logging
import re
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal

import discord
from discord.ext import commands

log = logging.getLogger("Eyrie_bot.automod")

DATA_DIR = Path("data")
CONFIG_FILE = DATA_DIR / "automod_config.json"

COLOR = 0x050508  # near-black embed colour

MODULES = {
    "spam": "Anti-Spam",
    "duplicate": "Duplicate Messages",
    "links": "Anti-Link",
    "invites": "Anti-Invite",
    "badwords": "Bad Words",
    "caps": "Excessive Caps",
    "mentions": "Mass Mentions",
}

DEFAULT_CONFIG = {
    "enabled": False,
    "log_channel_id": None,
    "modules": {k: True for k in MODULES},
    "badwords": [],
    "allowed_domains": [],
    "spam": {"messages": 5, "seconds": 5},
    "caps": {"percent": 70, "min_length": 10},
    "mentions": {"limit": 5},
    "timeout_minutes": 10,
    "warn_limit": 3,
    "ignored_channels": [],
    "ignored_roles": [],
    "ignored_users": [],
}

URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>]+", re.I)
INVITE_RE = re.compile(r"(?:discord\.gg|discord(?:app)?\.com/invite|dsc\.gg)/[\w-]+", re.I)
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)

DUPLICATE_LIMIT = 3       # same message this many times...
DUPLICATE_WINDOW = 15     # ...within this many seconds
TRACK_WINDOW = 30         # seconds of message history kept per user


def make_embed(title: str, description: str = "", *, color: int = COLOR) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description or None,
        color=discord.Color(color),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text="WESTMARCH GUARDIAN  •  AutoMod")
    return embed


class AutoMod(commands.Cog):
    """Automatic chat moderation: spam, links, invites, bad words, caps, mentions."""

    emoji = "🚫"
    desc = "Automatic chat moderation"

    EXAMPLES = {
        "automod module": "{p}automod module links off",
        "automod logchannel": "{p}automod logchannel #automod-logs",
        "automod spam": "{p}automod spam 5 5",
        "automod caps": "{p}automod caps 70",
        "automod mentions": "{p}automod mentions 5",
        "automod timeout": "{p}automod timeout 10",
        "automod warnlimit": "{p}automod warnlimit 3",
        "automod ignorechannel": "{p}automod ignorechannel #bot-commands",
        "automod ignorerole": "{p}automod ignorerole @Trusted",
        "automod ignoreuser": "{p}automod ignoreuser @user",
        "automod badword add": "{p}automod badword add word",
        "automod badword remove": "{p}automod badword remove word",
        "automod domain add": "{p}automod domain add youtube.com",
        "automod domain remove": "{p}automod domain remove youtube.com",
    }

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.configs: dict[str, dict] = {}
        self._save_lock = asyncio.Lock()
        self._tracker: dict[tuple[int, int], deque] = defaultdict(deque)
        self._warns: dict[tuple[int, int], int] = defaultdict(int)

    # ================= storage =================
    async def cog_load(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            if CONFIG_FILE.exists():
                raw = await asyncio.to_thread(
                    lambda: json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                )
                if isinstance(raw, dict):
                    for guild_id, saved in raw.items():
                        if not isinstance(saved, dict):
                            continue
                        cfg = copy.deepcopy(DEFAULT_CONFIG)
                        for key, value in saved.items():
                            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                                cfg[key].update(value)
                            else:
                                cfg[key] = value
                        self.configs[str(guild_id)] = cfg
        except Exception:
            log.exception("AutoMod config could not be loaded.")

    def _cfg(self, guild_id: int) -> dict:
        key = str(guild_id)
        if key not in self.configs:
            self.configs[key] = copy.deepcopy(DEFAULT_CONFIG)
        return self.configs[key]

    async def _save(self):
        async with self._save_lock:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            data = json.dumps(self.configs, indent=2, ensure_ascii=False)
            temp = CONFIG_FILE.with_suffix(".tmp")
            await asyncio.to_thread(temp.write_text, data, encoding="utf-8")
            await asyncio.to_thread(temp.replace, CONFIG_FILE)

    # ================= helpers =================
    def _bot_owner_ids(self) -> set:
        return getattr(self.bot, "owner_ids", None) or set()

    async def _guard(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            return False
        if ctx.author.id == ctx.guild.owner_id or ctx.author.id in self._bot_owner_ids():
            return True
        if isinstance(ctx.author, discord.Member):
            perms = ctx.author.guild_permissions
            if perms.administrator or perms.manage_guild:
                return True
        embed = make_embed("🔒  ACCESS DENIED")
        embed.description = "You need **Administrator** or **Manage Server** permission to use this command."
        await ctx.send(embed=embed)
        return False

    def _bypass(self, member: discord.Member, channel, cfg: dict) -> bool:
        if member.id == member.guild.owner_id or member.id in self._bot_owner_ids():
            return True
        perms = member.guild_permissions
        if perms.administrator or perms.manage_messages:
            return True
        if member.id in cfg["ignored_users"]:
            return True
        ids = {channel.id, getattr(channel, "parent_id", None)}
        if any(cid in cfg["ignored_channels"] for cid in ids if cid):
            return True
        return any(r.id in cfg["ignored_roles"] for r in member.roles)

    async def _send_log(self, guild: discord.Guild, embed: discord.Embed):
        channel_id = self._cfg(guild.id).get("log_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await guild.fetch_channel(int(channel_id))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
        try:
            await channel.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            log.warning("Cannot send AutoMod log in guild %s", guild.id)

    @staticmethod
    async def _safe_delete(message: discord.Message):
        try:
            await message.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    @staticmethod
    def _domain(url: str) -> str:
        url = re.sub(r"^(?:https?://)?(?:www\.)?", "", url, flags=re.I)
        return url.split("/")[0].split("?")[0].split(":")[0].lower()

    # ================= detection =================
    def _detect_content(self, message: discord.Message, cfg: dict):
        """Content based checks. Returns (module, reason) or None."""
        mods = cfg["modules"]
        content = (message.content or "").translate(ZERO_WIDTH)
        lower = content.lower()

        if mods.get("invites") and INVITE_RE.search(content):
            return "invites", "Server invite links are not allowed."

        if mods.get("links"):
            allowed = cfg["allowed_domains"]
            for url in URL_RE.findall(content):
                if INVITE_RE.search(url):
                    continue
                domain = self._domain(url)
                if not any(domain == d or domain.endswith("." + d) for d in allowed):
                    return "links", "Links are not allowed here."

        if mods.get("badwords") and cfg["badwords"]:
            for word in cfg["badwords"]:
                if word.isascii():
                    if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", lower):
                        return "badwords", "Please keep the chat clean."
                elif word in lower:
                    return "badwords", "Please keep the chat clean."

        if mods.get("mentions"):
            count = len({m.id for m in message.mentions}) + len(message.role_mentions)
            if count >= int(cfg["mentions"]["limit"]):
                return "mentions", "Too many mentions in one message."

        if mods.get("caps"):
            letters = [c for c in content if c.isalpha()]
            if len(letters) >= int(cfg["caps"]["min_length"]):
                ratio = sum(1 for c in letters if c.isupper()) / len(letters)
                if ratio * 100 >= int(cfg["caps"]["percent"]):
                    return "caps", "Please do not use excessive capital letters."
        return None

    def _detect_rate(self, message: discord.Message, cfg: dict):
        """Spam / duplicate checks. Returns (module, reason, messages) or None."""
        key = (message.guild.id, message.author.id)
        now = time.monotonic()
        history = self._tracker[key]
        norm = " ".join((message.content or "").lower().split())
        history.append((now, message, norm))
        while history and now - history[0][0] > TRACK_WINDOW:
            history.popleft()

        mods = cfg["modules"]
        if mods.get("spam"):
            window = int(cfg["spam"]["seconds"])
            recent = [e for e in history if now - e[0] <= window]
            if len(recent) >= int(cfg["spam"]["messages"]):
                history.clear()
                return "spam", "Please slow down, you are sending messages too fast.", [e[1] for e in recent]

        if mods.get("duplicate") and norm:
            same = [e for e in history if now - e[0] <= DUPLICATE_WINDOW and e[2] == norm]
            if len(same) >= DUPLICATE_LIMIT:
                history.clear()
                return "duplicate", "Please do not repeat the same message.", [e[1] for e in same]
        return None

    # ================= enforcement =================
    async def _violate(self, message: discord.Message, module: str, reason: str, extra=None):
        guild = message.guild
        member = message.author
        cfg = self._cfg(guild.id)

        # Delete the offending message(s)
        targets = {m.id: m for m in (extra or [])}
        targets[message.id] = message
        await asyncio.gather(*(self._safe_delete(m) for m in targets.values()))

        # Warn counter -> timeout escalation
        key = (guild.id, member.id)
        self._warns[key] += 1
        warns = self._warns[key]
        limit = int(cfg["warn_limit"])
        action = f"Warning `{warns}/{limit}`"

        if warns >= limit:
            self._warns[key] = 0
            minutes = int(cfg["timeout_minutes"])
            until = discord.utils.utcnow() + datetime.timedelta(minutes=minutes)
            try:
                await member.timeout(until, reason=f"AutoMod: {MODULES[module]}")
                action = f"Timed out for `{minutes} min`"
            except (discord.Forbidden, discord.HTTPException):
                action = "Timeout failed (check permissions / role hierarchy)"

        # Short notice in the channel
        notice = make_embed("🚫  AUTOMOD")
        notice.description = f"{member.mention}, {reason}"
        notice.add_field(name="ACTION", value=action, inline=False)
        try:
            await message.channel.send(embed=notice, delete_after=8)
        except (discord.Forbidden, discord.HTTPException):
            pass

        # Log
        content = (message.content or "[no text]").replace("`", "'")[:400]
        embed = make_embed("🚫  AUTOMOD  •  MESSAGE REMOVED")
        embed.add_field(name="USER", value=f"{member.mention}\n`{member.id}`", inline=True)
        embed.add_field(name="CHANNEL", value=message.channel.mention, inline=True)
        embed.add_field(name="MODULE", value=f"`{MODULES[module]}`", inline=True)
        embed.add_field(name="ACTION", value=action, inline=False)
        embed.add_field(name="CONTENT", value=f"```{content}```", inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)
        await self._send_log(guild, embed)

    async def _handle(self, message: discord.Message, *, rate: bool):
        cfg = self._cfg(message.guild.id)
        found = self._detect_content(message, cfg)
        if found:
            return await self._violate(message, found[0], found[1])
        if rate:
            hit = self._detect_rate(message, cfg)
            if hit:
                await self._violate(message, hit[0], hit[1], hit[2])

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot or message.webhook_id:
            return
        if not isinstance(message.author, discord.Member):
            return
        cfg = self._cfg(message.guild.id)
        if not cfg["enabled"] or self._bypass(message.author, message.channel, cfg):
            return
        await self._handle(message, rate=True)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if after.guild is None or after.author.bot or before.content == after.content:
            return
        if not isinstance(after.author, discord.Member):
            return
        cfg = self._cfg(after.guild.id)
        if not cfg["enabled"] or self._bypass(after.author, after.channel, cfg):
            return
        await self._handle(after, rate=False)

    # ================= help / usage embeds =================
    def _main_help(self, ctx: commands.Context) -> discord.Embed:
        p = ctx.clean_prefix
        embed = make_embed("🚫  AUTOMOD  •  COMMAND PANEL")
        embed.description = (
            "Automatic chat moderation. Rule breakers get their message removed, "
            "a warning, and a timeout after repeated violations.\n"
            "Commands work with both the prefix and `/` slash."
        )
        embed.add_field(
            name="PROTECTION",
            value=(
                f"`{p}automod on` — enable AutoMod\n"
                f"`{p}automod off` — disable AutoMod\n"
                f"`{p}automod status` — view current settings\n"
                f"`{p}automod module <name> <on|off>` — toggle a module"
            ),
            inline=False,
        )
        embed.add_field(
            name="MODULES",
            value="`spam`  `duplicate`  `links`  `invites`  `badwords`  `caps`  `mentions`",
            inline=False,
        )
        embed.add_field(
            name="FILTERS",
            value=(
                f"`{p}automod badword add|remove|list`\n"
                f"`{p}automod domain add|remove|list` — links that are allowed"
            ),
            inline=False,
        )
        embed.add_field(
            name="LIMITS",
            value=(
                f"`{p}automod spam <messages> <seconds>`\n"
                f"`{p}automod caps <percent>`\n"
                f"`{p}automod mentions <limit>`\n"
                f"`{p}automod warnlimit <count>`\n"
                f"`{p}automod timeout <minutes>`"
            ),
            inline=False,
        )
        embed.add_field(
            name="EXEMPTIONS & LOGS",
            value=(
                f"`{p}automod ignorechannel #channel` — toggle\n"
                f"`{p}automod ignorerole @role` — toggle\n"
                f"`{p}automod ignoreuser @user` — toggle\n"
                f"`{p}automod logchannel #channel`\n"
                f"`{p}automod reset`"
            ),
            inline=False,
        )
        return embed

    async def _wrong_usage(self, ctx: commands.Context, usage: str, example: str, problem: str):
        embed = make_embed("⚠️  INCORRECT USAGE")
        embed.description = f"**Problem**\n{problem}"
        if ctx.interaction is None and ctx.message is not None and ctx.message.content:
            embed.add_field(name="YOU TYPED", value=f"`{ctx.message.content[:150]}`", inline=False)
        embed.add_field(name="CORRECT STRUCTURE", value=f"`{usage}`", inline=False)
        embed.add_field(name="EXAMPLE", value=f"`{example}`", inline=False)
        await ctx.send(embed=embed)

    async def cog_command_error(self, ctx: commands.Context, error):
        error = getattr(error, "original", error)
        if not isinstance(error, commands.UserInputError) or ctx.command is None:
            return

        if isinstance(error, commands.MissingRequiredArgument):
            problem = f"The `{error.param.name}` argument is missing."
        elif isinstance(error, commands.BadLiteralArgument):
            options = ", ".join(f"`{x}`" for x in error.literals)
            problem = f"Invalid option. Choose one of: {options}."
        elif isinstance(error, (commands.BadArgument, commands.BadUnionArgument)):
            problem = "One of the values is invalid. A user, role, channel or number could not be found."
        elif isinstance(error, commands.TooManyArguments):
            problem = "Too many arguments were provided."
        else:
            problem = "The command arguments are not valid."

        p = ctx.clean_prefix
        name = ctx.command.qualified_name
        usage = f"{p}{name} {ctx.command.signature}".strip()
        example = self.EXAMPLES.get(name, usage).format(p=p)
        await self._wrong_usage(ctx, usage, example, problem)

    # ================= commands =================
    @commands.hybrid_group(
        name="automod",
        invoke_without_command=True,
        description="Configure automatic chat moderation.",
    )
    @commands.guild_only()
    async def automod(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        await ctx.send(embed=self._main_help(ctx))

    @automod.command(name="on", description="Enable AutoMod.")
    async def am_on(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        self._cfg(ctx.guild.id)["enabled"] = True
        await self._save()
        embed = make_embed("🚫  AUTOMOD  •  ENABLED")
        embed.description = (
            "Chat moderation is now **ACTIVE**.\n\n"
            "• Rule-breaking messages are **deleted instantly**.\n"
            "• Offenders get a **warning**, then a **timeout** after repeated violations.\n"
            "• Administrators and members with **Manage Messages** are exempt."
        )
        embed.add_field(name="MODULES", value="`7 AVAILABLE`", inline=True)
        embed.add_field(name="STATUS", value="🟢 `ACTIVE`", inline=True)
        await ctx.send(embed=embed)

    @automod.command(name="off", description="Disable AutoMod.")
    async def am_off(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        self._cfg(ctx.guild.id)["enabled"] = False
        await self._save()
        await ctx.send(embed=make_embed("⛔  AUTOMOD  •  DISABLED", "Chat moderation is now **OFF**."))

    @automod.command(name="status", description="Show AutoMod status and settings.")
    async def am_status(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        cfg = self._cfg(ctx.guild.id)
        embed = make_embed("🚫  AUTOMOD  •  STATUS")
        embed.description = "Current moderation state and configuration."
        embed.add_field(name="PROTECTION", value="🟢 `ACTIVE`" if cfg["enabled"] else "🔴 `INACTIVE`", inline=True)
        embed.add_field(name="WARN LIMIT", value=f"`{cfg['warn_limit']}`", inline=True)
        embed.add_field(name="TIMEOUT", value=f"`{cfg['timeout_minutes']} min`", inline=True)
        embed.add_field(
            name="MODULES",
            value="\n".join(
                f"{'🟢' if cfg['modules'].get(k) else '🔴'} {name}" for k, name in MODULES.items()
            ),
            inline=False,
        )
        embed.add_field(
            name="LIMITS",
            value=(
                f"Spam: `{cfg['spam']['messages']} msgs / {cfg['spam']['seconds']}s`\n"
                f"Caps: `{cfg['caps']['percent']}%`\n"
                f"Mentions: `{cfg['mentions']['limit']}`"
            ),
            inline=True,
        )
        embed.add_field(
            name="FILTERS",
            value=(
                f"Bad words: `{len(cfg['badwords'])}`\n"
                f"Allowed domains: `{len(cfg['allowed_domains'])}`"
            ),
            inline=True,
        )
        embed.add_field(
            name="EXEMPT",
            value=(
                f"Channels: `{len(cfg['ignored_channels'])}`\n"
                f"Roles: `{len(cfg['ignored_roles'])}`\n"
                f"Users: `{len(cfg['ignored_users'])}`"
            ),
            inline=True,
        )
        embed.add_field(
            name="LOG CHANNEL",
            value=f"<#{cfg['log_channel_id']}>" if cfg["log_channel_id"] else "`Not set`",
            inline=False,
        )
        await ctx.send(embed=embed)

    @automod.command(name="module", description="Turn a module on or off.")
    async def am_module(
        self,
        ctx: commands.Context,
        module: Literal["spam", "duplicate", "links", "invites", "badwords", "caps", "mentions"],
        state: Literal["on", "off"],
    ):
        if not await self._guard(ctx):
            return
        self._cfg(ctx.guild.id)["modules"][module] = state == "on"
        await self._save()
        icon = "🟢" if state == "on" else "🔴"
        await ctx.send(embed=make_embed(
            "⚙️  MODULE  •  UPDATED",
            f"{icon} **{MODULES[module]}** is now **{state.upper()}**.",
        ))

    @automod.command(name="logchannel", description="Set the AutoMod log channel.")
    async def am_logchannel(self, ctx: commands.Context, channel: discord.TextChannel):
        if not await self._guard(ctx):
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            embed = make_embed("⚠️  MISSING PERMISSIONS")
            embed.description = (
                f"I need **View Channel**, **Send Messages** and **Embed Links** in {channel.mention}."
            )
            return await ctx.send(embed=embed)
        self._cfg(ctx.guild.id)["log_channel_id"] = channel.id
        await self._save()
        await ctx.send(embed=make_embed(
            "📋  LOG CHANNEL  •  CONFIGURED",
            f"AutoMod logs will be delivered to {channel.mention}.",
        ))

    @automod.command(name="spam", description="Set the spam trigger (messages within seconds).")
    async def am_spam(self, ctx: commands.Context, messages: int, seconds: int):
        if not await self._guard(ctx):
            return
        if not 2 <= messages <= 20 or not 2 <= seconds <= 60:
            return await ctx.send(embed=make_embed(
                "⚠️  INVALID VALUES", "`messages` must be **2–20** and `seconds` must be **2–60**."))
        cfg = self._cfg(ctx.guild.id)
        cfg["spam"] = {"messages": messages, "seconds": seconds}
        await self._save()
        await ctx.send(embed=make_embed(
            "⚙️  SPAM LIMIT  •  UPDATED",
            f"Spam triggers at **{messages}** messages within **{seconds}** seconds."))

    @automod.command(name="caps", description="Set the capital letters limit in percent.")
    async def am_caps(self, ctx: commands.Context, percent: int):
        if not await self._guard(ctx):
            return
        if not 40 <= percent <= 100:
            return await ctx.send(embed=make_embed("⚠️  INVALID VALUE", "`percent` must be **40–100**."))
        self._cfg(ctx.guild.id)["caps"]["percent"] = percent
        await self._save()
        await ctx.send(embed=make_embed(
            "⚙️  CAPS LIMIT  •  UPDATED", f"Messages with **{percent}%** or more capitals are removed."))

    @automod.command(name="mentions", description="Set the maximum mentions per message.")
    async def am_mentions(self, ctx: commands.Context, limit: int):
        if not await self._guard(ctx):
            return
        if not 2 <= limit <= 20:
            return await ctx.send(embed=make_embed("⚠️  INVALID VALUE", "`limit` must be **2–20**."))
        self._cfg(ctx.guild.id)["mentions"]["limit"] = limit
        await self._save()
        await ctx.send(embed=make_embed(
            "⚙️  MENTION LIMIT  •  UPDATED", f"Messages with **{limit}** or more mentions are removed."))

    @automod.command(name="timeout", description="Set the timeout length in minutes.")
    async def am_timeout(self, ctx: commands.Context, minutes: int):
        if not await self._guard(ctx):
            return
        if not 1 <= minutes <= 10080:
            return await ctx.send(embed=make_embed("⚠️  INVALID VALUE", "`minutes` must be **1–10080**."))
        self._cfg(ctx.guild.id)["timeout_minutes"] = minutes
        await self._save()
        await ctx.send(embed=make_embed(
            "⚙️  TIMEOUT  •  UPDATED", f"Offenders will be timed out for **{minutes}** minute(s)."))

    @automod.command(name="warnlimit", description="Set warnings before a timeout.")
    async def am_warnlimit(self, ctx: commands.Context, count: int):
        if not await self._guard(ctx):
            return
        if not 1 <= count <= 10:
            return await ctx.send(embed=make_embed("⚠️  INVALID VALUE", "`count` must be **1–10**."))
        self._cfg(ctx.guild.id)["warn_limit"] = count
        await self._save()
        await ctx.send(embed=make_embed(
            "⚙️  WARN LIMIT  •  UPDATED", f"A timeout is applied after **{count}** violation(s)."))

    # ---- exemptions (toggle) ----
    async def _toggle(self, ctx: commands.Context, key: str, target, label: str):
        cfg = self._cfg(ctx.guild.id)
        if target.id in cfg[key]:
            cfg[key].remove(target.id)
            icon, text = "🗑️", "is **no longer exempt** from AutoMod."
        else:
            cfg[key].append(target.id)
            icon, text = "✅", "is now **exempt** from AutoMod."
        await self._save()
        await ctx.send(embed=make_embed(f"{icon}  EXEMPTION  •  {label}", f"{target.mention} {text}"))

    @automod.command(name="ignorechannel", description="Toggle a channel exempt from AutoMod.")
    async def am_ignorechannel(self, ctx: commands.Context, channel: discord.TextChannel):
        if await self._guard(ctx):
            await self._toggle(ctx, "ignored_channels", channel, "CHANNEL")

    @automod.command(name="ignorerole", description="Toggle a role exempt from AutoMod.")
    async def am_ignorerole(self, ctx: commands.Context, role: discord.Role):
        if await self._guard(ctx):
            await self._toggle(ctx, "ignored_roles", role, "ROLE")

    @automod.command(name="ignoreuser", description="Toggle a user exempt from AutoMod.")
    async def am_ignoreuser(self, ctx: commands.Context, user: discord.Member):
        if await self._guard(ctx):
            await self._toggle(ctx, "ignored_users", user, "USER")

    # ---- bad words ----
    @automod.group(name="badword", invoke_without_command=True, description="Manage the bad words list.")
    async def am_badword(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        p = ctx.clean_prefix
        embed = make_embed("🚫  BAD WORDS  •  USAGE")
        embed.add_field(
            name="COMMANDS",
            value=(
                f"`{p}automod badword add <word>`\n"
                f"`{p}automod badword remove <word>`\n"
                f"`{p}automod badword list`"
            ),
            inline=False,
        )
        await ctx.send(embed=embed)

    @am_badword.command(name="add", description="Add a word to the filter.")
    async def bw_add(self, ctx: commands.Context, *, word: str):
        if not await self._guard(ctx):
            return
        if ctx.interaction is None:  # hide the word from the chat
            await self._safe_delete(ctx.message)
        word = " ".join(word.lower().split())
        cfg = self._cfg(ctx.guild.id)
        if not 2 <= len(word) <= 50:
            return await ctx.send(embed=make_embed("⚠️  INVALID WORD", "A word must be **2–50** characters."),
                                  ephemeral=True)
        if word in cfg["badwords"]:
            return await ctx.send(embed=make_embed("ℹ️  ALREADY ADDED", "That word is already in the filter."),
                                  ephemeral=True)
        if len(cfg["badwords"]) >= 300:
            return await ctx.send(embed=make_embed("⚠️  LIMIT REACHED", "The filter can hold up to **300** words."),
                                  ephemeral=True)
        cfg["badwords"].append(word)
        await self._save()
        await ctx.send(embed=make_embed(
            "✅  BAD WORD  •  ADDED", f"Added to the filter. Total words: **{len(cfg['badwords'])}**."),
            ephemeral=True)

    @am_badword.command(name="remove", description="Remove a word from the filter.")
    async def bw_remove(self, ctx: commands.Context, *, word: str):
        if not await self._guard(ctx):
            return
        if ctx.interaction is None:
            await self._safe_delete(ctx.message)
        word = " ".join(word.lower().split())
        cfg = self._cfg(ctx.guild.id)
        if word not in cfg["badwords"]:
            return await ctx.send(embed=make_embed("ℹ️  NOT FOUND", "That word is not in the filter."),
                                  ephemeral=True)
        cfg["badwords"].remove(word)
        await self._save()
        await ctx.send(embed=make_embed(
            "🗑️  BAD WORD  •  REMOVED", f"Removed from the filter. Total words: **{len(cfg['badwords'])}**."),
            ephemeral=True)

    @am_badword.command(name="list", description="Show the bad words list (only you can see it).")
    async def bw_list(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        words = self._cfg(ctx.guild.id)["badwords"]
        embed = make_embed("📜  BAD WORDS  •  LIST")
        embed.description = (
            "||" + "||  ||".join(words)[:3900] + "||" if words else "`The filter is empty.`"
        )
        embed.add_field(name="TOTAL", value=f"`{len(words)}`", inline=True)
        await ctx.send(embed=embed, ephemeral=True)

    # ---- allowed domains ----
    @automod.group(name="domain", invoke_without_command=True, description="Manage allowed link domains.")
    async def am_domain(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        p = ctx.clean_prefix
        embed = make_embed("🔗  ALLOWED DOMAINS  •  USAGE")
        embed.description = "Links are blocked unless their domain is on this list."
        embed.add_field(
            name="COMMANDS",
            value=(
                f"`{p}automod domain add <domain>`\n"
                f"`{p}automod domain remove <domain>`\n"
                f"`{p}automod domain list`"
            ),
            inline=False,
        )
        await ctx.send(embed=embed)

    @am_domain.command(name="add", description="Allow links from a domain.")
    async def dm_add(self, ctx: commands.Context, domain: str):
        if not await self._guard(ctx):
            return
        domain = self._domain(domain)
        cfg = self._cfg(ctx.guild.id)
        if "." not in domain or len(domain) > 100:
            return await ctx.send(embed=make_embed("⚠️  INVALID DOMAIN", "Example: `youtube.com`"))
        if domain in cfg["allowed_domains"]:
            return await ctx.send(embed=make_embed("ℹ️  ALREADY ADDED", f"`{domain}` is already allowed."))
        cfg["allowed_domains"].append(domain)
        await self._save()
        await ctx.send(embed=make_embed("✅  DOMAIN  •  ALLOWED", f"Links from `{domain}` are now allowed."))

    @am_domain.command(name="remove", description="Stop allowing links from a domain.")
    async def dm_remove(self, ctx: commands.Context, domain: str):
        if not await self._guard(ctx):
            return
        domain = self._domain(domain)
        cfg = self._cfg(ctx.guild.id)
        if domain not in cfg["allowed_domains"]:
            return await ctx.send(embed=make_embed("ℹ️  NOT FOUND", f"`{domain}` is not on the list."))
        cfg["allowed_domains"].remove(domain)
        await self._save()
        await ctx.send(embed=make_embed("🗑️  DOMAIN  •  REMOVED", f"Links from `{domain}` are no longer allowed."))

    @am_domain.command(name="list", description="Show allowed link domains.")
    async def dm_list(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        domains = self._cfg(ctx.guild.id)["allowed_domains"]
        embed = make_embed("🔗  ALLOWED DOMAINS  •  LIST")
        embed.description = "\n".join(f"• `{d}`" for d in domains) or "`No domains allowed. All links are blocked.`"
        await ctx.send(embed=embed)

    @automod.command(name="reset", description="Reset all AutoMod settings.")
    async def am_reset(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        self.configs[str(ctx.guild.id)] = copy.deepcopy(DEFAULT_CONFIG)
        await self._save()
        await ctx.send(embed=make_embed(
            "♻️  SETTINGS  •  RESET", "All AutoMod settings were reset. AutoMod is now **OFF**."))


async def setup(bot: commands.Bot):
    await bot.add_cog(AutoMod(bot))