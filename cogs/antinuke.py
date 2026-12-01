from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal

import discord
from discord.ext import commands

log = logging.getLogger("Eyrie")

DATA_DIR = Path("data")
CONFIG_FILE = DATA_DIR / "antinuke_config.json"

COLOR = 0x050508          # near-black embed colour (change this one value to recolor every embed)
COLOR_OK = COLOR
COLOR_ERR = COLOR

# Plain text symbols instead of colored emojis, so everything stays white.
# If you have real custom emojis, paste them here, e.g. BULLET = "<:dot:123456789012345678>"
BULLET = "▸"

# Strict default: one unauthorized monitored action triggers punishment.
DEFAULT_CONFIG = {
    "enabled": False,
    "log_channel_id": None,
    "max_actions": 1,
    "window_seconds": 10,
    "punishment": "kick",
    "whitelist": [],
}

PUNISHMENTS = ("kick", "ban", "strip")

# Permissions that make a role "powerful". Giving such a role = punishment.
DANGEROUS_PERMS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "ban_members", "kick_members", "manage_webhooks", "mention_everyone",
    "moderate_members",
)

CATEGORIES = [
    "Anti Ban", "Anti Kick", "Anti Prune", "Anti Bot Add",
    "Anti Server / Guild Update", "Anti Member Role Update",
    "Anti Channel Create", "Anti Channel Delete", "Anti Channel Update",
    "Anti Role Create", "Anti Role Update", "Anti Role Delete",
    "Anti Mention Everyone/Here", "Anti Webhook Flood",
    "Anti Emoji / Sticker Update",
]

WATCHED_ACTIONS = {
    discord.AuditLogAction.channel_create: "Channel Created",
    discord.AuditLogAction.channel_delete: "Channel Deleted",
    discord.AuditLogAction.channel_update: "Channel Updated (name/topic/settings)",
    discord.AuditLogAction.role_create: "Role Created",
    discord.AuditLogAction.role_delete: "Role Deleted",
    discord.AuditLogAction.role_update: "Role Updated / Permissions Changed",
    discord.AuditLogAction.ban: "Member Banned",
    discord.AuditLogAction.kick: "Member Kicked",
    discord.AuditLogAction.webhook_create: "Webhook Created",
    discord.AuditLogAction.webhook_update: "Webhook Updated",
    discord.AuditLogAction.webhook_delete: "Webhook Deleted",
    discord.AuditLogAction.bot_add: "Bot Added",
    discord.AuditLogAction.guild_update: "Server Settings Updated",
    discord.AuditLogAction.member_role_update: "Powerful Role Given",
}

# Some audit actions are not present in every supported discord.py version.
for _action_name, _action_label in (
    ("member_prune", "Members Pruned"),
    ("overwrite_create", "Channel Permission Overwrite Created"),
    ("overwrite_update", "Channel Permission Overwrite Updated"),
    ("overwrite_delete", "Channel Permission Overwrite Deleted"),
    ("emoji_create", "Emoji Created"),
    ("emoji_update", "Emoji Updated"),
    ("emoji_delete", "Emoji Deleted"),
    ("sticker_create", "Sticker Created"),
    ("sticker_update", "Sticker Updated"),
    ("sticker_delete", "Sticker Deleted"),
    ("invite_create", "Invite Created"),
    ("invite_update", "Invite Updated"),
    ("invite_delete", "Invite Deleted"),
    ("thread_create", "Thread Created"),
    ("thread_update", "Thread Updated"),
    ("thread_delete", "Thread Deleted"),
    ("message_bulk_delete", "Bulk Messages Deleted"),
):
    _action = getattr(discord.AuditLogAction, _action_name, None)
    if _action is not None:
        WATCHED_ACTIONS[_action] = _action_label


def make_embed(title: str, description: str = "", *, color: int = COLOR) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description or None,
        color=discord.Color(color),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text="Security System")
    return embed


def _aa(name: str):
    return getattr(discord.AuditLogAction, name, None)


class AntiNuke(commands.Cog):
    """Strict server protection with persistent per-guild whitelist."""

    # Example shown in "wrong usage" embeds, keyed by qualified command name.
    EXAMPLES = {
        "antinuke whitelist add": "{p}antinuke whitelist add @user",
        "antinuke whitelist remove": "{p}antinuke whitelist remove @user",
        "antinuke logchannel": "{p}antinuke logchannel #security-logs",
        "antinuke limit": "{p}antinuke limit 3 10",
        "antinuke punish": "{p}antinuke punish kick",
        "whitelist": "{p}whitelist add @user",
    }

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.configs: dict[str, dict] = {}
        self._save_lock = asyncio.Lock()
        self._history = defaultdict(deque)
        self._seen_audit_ids: set[int] = set()
        self._handled_events: dict[tuple[int, int], float] = {}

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
                        if isinstance(saved, dict):
                            cfg = dict(DEFAULT_CONFIG)
                            cfg.update(saved)
                            cfg["whitelist"] = [int(x) for x in cfg.get("whitelist", [])]
                            self.configs[str(guild_id)] = cfg
        except Exception:
            log.exception("Anti-Nuke config could not be loaded.")

    def _cfg(self, guild_id: int) -> dict:
        key = str(guild_id)
        if key not in self.configs:
            self.configs[key] = dict(DEFAULT_CONFIG)
            self.configs[key]["whitelist"] = []
        return self.configs[key]

    async def _save(self):
        async with self._save_lock:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            data = json.dumps(self.configs, indent=2)
            temp = CONFIG_FILE.with_suffix(".tmp")
            await asyncio.to_thread(temp.write_text, data, encoding="utf-8")
            await asyncio.to_thread(temp.replace, CONFIG_FILE)

    # ================= permission helpers =================
    def _is_owner(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            return False
        owner_ids = getattr(self.bot, "owner_ids", None) or set()
        return ctx.author.id == ctx.guild.owner_id or ctx.author.id in owner_ids

    async def _deny(self, ctx: commands.Context, owner_only: bool):
        embed = make_embed("Access Denied", color=COLOR_ERR)
        embed.description = (
            "Only the **server owner** can use this command."
            if owner_only
            else "Only the **server owner** or an **administrator** can use this command."
        )
        await ctx.send(embed=embed)

    async def _guard(self, ctx: commands.Context, owner_only: bool = False) -> bool:
        if ctx.guild is None:
            return False
        if self._is_owner(ctx):
            return True
        if not owner_only and isinstance(ctx.author, discord.Member) \
                and ctx.author.guild_permissions.administrator:
            return True
        await self._deny(ctx, owner_only)
        return False

    async def _reply_embed(self, ctx: commands.Context, embed: discord.Embed):
        await ctx.send(embed=embed)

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
            log.warning("Cannot send Anti-Nuke log in guild %s", guild.id)

    async def _is_whitelisted(self, guild: discord.Guild, user_id: int) -> bool:
        cfg = self._cfg(guild.id)
        if user_id == guild.owner_id or user_id == getattr(self.bot.user, "id", None):
            return True
        owner_ids = getattr(self.bot, "owner_ids", None) or set()
        if user_id in owner_ids:
            return True
        return user_id in cfg["whitelist"]

    # ================= help / usage embeds =================
    def _main_help(self, ctx: commands.Context) -> discord.Embed:
        p = ctx.clean_prefix
        embed = make_embed("Anti-Nuke")
        embed.description = (
            "Any unauthorized action is **reverted** and the executor is **punished**.\n"
            "Works with both the prefix and `/` slash."
        )
        embed.add_field(
            name="Protection",
            value=(
                f"`{p}antinuke on` — enable protection\n"
                f"`{p}antinuke off` — disable protection\n"
                f"`{p}antinuke status` — view current status"
            ),
            inline=False,
        )
        embed.add_field(
            name="Whitelist",
            value=(
                f"`{p}antinuke whitelist add @user` — grant full immunity\n"
                f"`{p}antinuke whitelist remove @user` — revoke immunity\n"
                f"`{p}antinuke whitelist list` — show trusted users\n"
                f"`{p}whitelist ...` — shortcut for the same"
            ),
            inline=False,
        )
        embed.add_field(
            name="Configuration",
            value=(
                f"`{p}antinuke logchannel #channel` — set the log channel\n"
                f"`{p}antinuke punish kick|ban|strip` — set punishment\n"
                f"`{p}antinuke limit <actions> <seconds>` — set trigger\n"
                f"`{p}antinuke reset` — reset all settings"
            ),
            inline=False,
        )
        return embed

    def _whitelist_help(self, ctx: commands.Context) -> discord.Embed:
        p = ctx.clean_prefix
        embed = make_embed("Whitelist")
        embed.description = (
            f"Whitelisted users and bots are ignored by every Anti-Nuke module.\n\n"
            f"`{p}antinuke whitelist add @user`\n"
            f"`{p}antinuke whitelist remove @user`\n"
            f"`{p}antinuke whitelist list`\n\n"
            f"Shortcut: `{p}whitelist add|remove|list`\n"
            f"`@user` can be a mention or a user / bot ID."
        )
        return embed

    async def _wrong_usage(self, ctx: commands.Context, usage: str, example: str, problem: str):
        embed = make_embed("Incorrect Usage", color=COLOR_ERR)
        embed.description = problem
        if ctx.interaction is None and ctx.message is not None and ctx.message.content:
            embed.add_field(name="You typed", value=f"`{ctx.message.content[:150]}`", inline=False)
        embed.add_field(name="Usage", value=f"`{usage}`", inline=False)
        embed.add_field(name="Example", value=f"`{example}`", inline=False)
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
            problem = "One of the values is invalid. A user, channel or number could not be found."
        elif isinstance(error, commands.TooManyArguments):
            problem = "Too many arguments were provided."
        else:
            problem = "The command arguments are not valid."

        p = ctx.clean_prefix
        name = ctx.command.qualified_name
        usage = f"{p}{name} {ctx.command.signature}".strip()
        example = self.EXAMPLES.get(name, usage).format(p=p)
        await self._wrong_usage(ctx, usage, example, problem)

    # ================= core engine =================
    async def _find_actor(self, guild: discord.Guild, action, target_id: int | None):
        # Audit log entries can arrive slightly after the gateway event.
        for attempt in range(4):
            try:
                async for entry in guild.audit_logs(limit=10, action=action):
                    if entry.id in self._seen_audit_ids:
                        continue
                    age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                    if age < -2 or age > 15:
                        continue
                    entry_target_id = getattr(entry.target, "id", None)
                    if target_id is not None and entry_target_id != target_id:
                        continue
                    self._seen_audit_ids.add(entry.id)
                    if len(self._seen_audit_ids) > 1000:
                        self._seen_audit_ids.clear()
                    return entry.user, entry
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Missing 'View Audit Log' permission in guild %s", guild.id)
                return None, None
            if attempt < 3:
                await asyncio.sleep(0.65)
        return None, None

    async def _punish(self, guild: discord.Guild, actor, action_label: str, punishment: str):
        reason = f"Anti-Nuke: unauthorized action - {action_label}"
        result = "FAILED — check permissions and role hierarchy"

        async def strip(member: discord.Member) -> str:
            bot_member = guild.me
            removable = [
                r for r in member.roles
                if not r.is_default() and not r.managed and r < bot_member.top_role
            ]
            if removable:
                await member.remove_roles(*removable, reason=reason)
            return "ROLES STRIPPED"

        try:
            member = guild.get_member(actor.id)
            if member is None and punishment != "ban":
                member = await guild.fetch_member(actor.id)
            if punishment == "kick":
                try:
                    await member.kick(reason=reason)
                    result = "KICKED"
                except discord.Forbidden:
                    # Can't kick (hierarchy) -> at least strip the roles.
                    result = await strip(member) + " (kick failed)"
            elif punishment == "ban":
                await guild.ban(discord.Object(id=actor.id), reason=reason, delete_message_seconds=0)
                result = "BANNED"
            elif punishment == "strip":
                result = await strip(member)
        except (discord.Forbidden, discord.HTTPException, discord.NotFound, RuntimeError, AttributeError):
            log.exception("Anti-Nuke punishment failed in guild %s", guild.id)

        embed = make_embed("Threat Neutralized")
        embed.description = (
            f"**Executor:** {actor.mention} (`{actor.id}`)\n"
            f"**Action:** {action_label}\n"
            f"**Punishment:** {punishment.upper()}\n"
            f"**Result:** {result}"
        )
        await self._send_log(guild, embed)

    async def _process(self, guild: discord.Guild, action, target_id: int | None, revert=None):
        """Find who did it; if not whitelisted -> undo it (revert) and punish."""
        cfg = self._cfg(guild.id)
        if not cfg["enabled"] or action is None:
            return

        actor, entry = await self._find_actor(guild, action, target_id)
        if actor is None:
            # Do not punish an unidentified person; audit-log attribution is required.
            return
        if await self._is_whitelisted(guild, actor.id):
            return

        now = time.monotonic()
        dedupe_key = (guild.id, entry.id)
        if dedupe_key in self._handled_events and now - self._handled_events[dedupe_key] < 30:
            return
        self._handled_events[dedupe_key] = now
        if len(self._handled_events) > 2000:
            self._handled_events = {k: v for k, v in self._handled_events.items() if now - v < 60}

        # Undo the damage immediately.
        if revert is not None:
            try:
                await revert(entry)
            except discord.Forbidden:
                log.error("Anti-Nuke revert blocked (permissions / role hierarchy) in guild %s", guild.id)
            except (discord.HTTPException, AttributeError, TypeError):
                log.exception("Anti-Nuke revert failed in guild %s", guild.id)

        label = WATCHED_ACTIONS.get(action, str(action).replace("_", " ").title())
        key = (guild.id, actor.id)
        history = self._history[key]
        history.append(now)
        window = int(cfg["window_seconds"])
        while history and now - history[0] > window:
            history.popleft()

        if len(history) >= int(cfg["max_actions"]):
            history.clear()
            await self._punish(guild, actor, label, cfg["punishment"])

    # ================= monitored Discord events =================
    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        async def revert(_e):
            await channel.delete(reason="Anti-Nuke revert")
        await self._process(channel.guild, discord.AuditLogAction.channel_create, channel.id, revert)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        async def revert(_e):
            new = await channel.clone(reason="Anti-Nuke restore")
            await new.edit(position=channel.position)
        await self._process(channel.guild, discord.AuditLogAction.channel_delete, channel.id, revert)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):
        attrs = ("name", "topic", "nsfw", "slowmode_delay")
        diff = {
            a: getattr(before, a) for a in attrs
            if hasattr(before, a) and getattr(before, a, None) != getattr(after, a, None)
        }
        if diff:
            async def revert(_e):
                await after.edit(reason="Anti-Nuke revert", **diff)
            await self._process(after.guild, discord.AuditLogAction.channel_update, after.id, revert)

        if before.overwrites != after.overwrites:
            async def revert_ow(_e):
                await after.edit(overwrites=before.overwrites, reason="Anti-Nuke revert")
            for name in ("overwrite_create", "overwrite_update", "overwrite_delete"):
                await self._process(after.guild, _aa(name), after.id, revert_ow)

    @commands.Cog.listener()
    async def on_guild_role_create(self, role):
        async def revert(_e):
            await role.delete(reason="Anti-Nuke revert")
        await self._process(role.guild, discord.AuditLogAction.role_create, role.id, revert)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        async def revert(_e):
            await role.guild.create_role(
                name=role.name, permissions=role.permissions, colour=role.colour,
                hoist=role.hoist, mentionable=role.mentionable, reason="Anti-Nuke restore",
            )
        await self._process(role.guild, discord.AuditLogAction.role_delete, role.id, revert)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before, after):
        if (before.name == after.name and before.permissions == after.permissions
                and before.colour == after.colour and before.hoist == after.hoist):
            return  # e.g. only position changed

        async def revert(_e):
            await after.edit(
                name=before.name, permissions=before.permissions, colour=before.colour,
                hoist=before.hoist, reason="Anti-Nuke revert",
            )
        await self._process(after.guild, discord.AuditLogAction.role_update, after.id, revert)

    @commands.Cog.listener()
    async def on_member_ban(self, guild, user):
        async def revert(_e):
            await guild.unban(user, reason="Anti-Nuke revert")
        await self._process(guild, discord.AuditLogAction.ban, user.id, revert)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        await self._process(member.guild, discord.AuditLogAction.kick, member.id)
        await self._process(member.guild, _aa("member_prune"), None)

    @commands.Cog.listener()
    async def on_webhooks_update(self, channel):
        async def revert(_e):
            for wh in await channel.webhooks():
                if (discord.utils.utcnow() - wh.created_at).total_seconds() < 20:
                    await wh.delete(reason="Anti-Nuke revert")
        await self._process(channel.guild, discord.AuditLogAction.webhook_create, None, revert)
        await self._process(channel.guild, discord.AuditLogAction.webhook_update, None)
        await self._process(channel.guild, discord.AuditLogAction.webhook_delete, None)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        if not member.bot:
            return

        async def revert(_e):
            # The unauthorized bot gets kicked too.
            try:
                await member.kick(reason="Anti-Nuke: bot added by non-whitelisted executor")
            except discord.Forbidden:
                log.error("Cannot kick bot %s. Move my role ABOVE its role.", member)
        await self._process(member.guild, discord.AuditLogAction.bot_add, member.id, revert)

    @commands.Cog.listener()
    async def on_guild_update(self, before, after):
        if (before.name == after.name and before.icon == after.icon
                and before.vanity_url_code == after.vanity_url_code):
            return

        async def revert(_e):
            await after.edit(name=before.name, reason="Anti-Nuke revert")
        await self._process(after, discord.AuditLogAction.guild_update, after.id, revert)

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        # Only react if a POWERFUL role was added.
        added = [r for r in after.roles if r not in before.roles]
        powerful = [
            r for r in added
            if any(getattr(r.permissions, p, False) for p in DANGEROUS_PERMS)
        ]
        if not powerful:
            return

        async def revert(_e):
            await after.remove_roles(*powerful, reason="Anti-Nuke revert")
        await self._process(after.guild, discord.AuditLogAction.member_role_update, after.id, revert)

    @commands.Cog.listener()
    async def on_guild_emojis_update(self, guild, before, after):
        if len(after) > len(before):
            name = "emoji_create"
            new = [e for e in after if e not in before]

            async def revert(_e):
                for e in new:
                    await e.delete(reason="Anti-Nuke revert")
        elif len(after) < len(before):
            name, revert = "emoji_delete", None
        else:
            name, revert = "emoji_update", None
        await self._process(guild, _aa(name), None, revert)

    @commands.Cog.listener()
    async def on_guild_stickers_update(self, guild, before, after):
        if len(after) > len(before):
            name = "sticker_create"
            new = [s for s in after if s not in before]

            async def revert(_e):
                for s in new:
                    await s.delete(reason="Anti-Nuke revert")
        elif len(after) < len(before):
            name, revert = "sticker_delete", None
        else:
            name, revert = "sticker_update", None
        await self._process(guild, _aa(name), None, revert)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Anti @everyone / @here
        if message.guild is None or message.webhook_id or message.author.id == self.bot.user.id:
            return
        if not self._cfg(message.guild.id)["enabled"]:
            return
        text = message.content or ""
        if not (message.mention_everyone or "@everyone" in text or "@here" in text):
            return
        if await self._is_whitelisted(message.guild, message.author.id):
            return
        try:
            await message.delete()
        except (discord.Forbidden, discord.HTTPException):
            pass
        await self._punish(
            message.guild, message.author, "Mention Everyone/Here",
            self._cfg(message.guild.id)["punishment"],
        )

    @commands.Cog.listener()
    async def on_invite_create(self, invite):
        if invite.guild is not None:
            await self._process(invite.guild, _aa("invite_create"), None)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite):
        if invite.guild is not None:
            await self._process(invite.guild, _aa("invite_delete"), None)

    @commands.Cog.listener()
    async def on_thread_create(self, thread):
        await self._process(thread.guild, _aa("thread_create"), thread.id)

    @commands.Cog.listener()
    async def on_thread_delete(self, thread):
        await self._process(thread.guild, _aa("thread_delete"), thread.id)

    @commands.Cog.listener()
    async def on_thread_update(self, before, after):
        await self._process(after.guild, _aa("thread_update"), after.id)

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, messages):
        if not messages:
            return
        guild = getattr(messages[0].channel, "guild", None)
        if guild is not None:
            await self._process(guild, _aa("message_bulk_delete"), messages[0].channel.id)

    # ================= prefix + slash command group =================
    @commands.hybrid_group(
        name="antinuke",
        invoke_without_command=True,
        description="Configure Anti-Nuke protection.",
    )
    @commands.guild_only()
    async def antinuke(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        await ctx.send(embed=self._main_help(ctx))

    @antinuke.command(name="on", description="Enable strict Anti-Nuke protection.")
    async def an_on(self, ctx: commands.Context):
        if not await self._guard(ctx, owner_only=True):
            return
        cfg = self._cfg(ctx.guild.id)
        cfg["enabled"] = True
        cfg["max_actions"] = 1
        cfg["punishment"] = "kick"
        await self._save()
        embed = make_embed("Anti-Nuke Enabled")
        embed.description = (
            f"Protection is now **active**. All {len(CATEGORIES)} modules are online.\n\n"
            f"{BULLET} Unauthorized actions are reverted instantly.\n"
            f"{BULLET} The executor is kicked on the first violation.\n"
            f"{BULLET} Kicking or banning a member without whitelist gets you kicked.\n"
            f"{BULLET} Powerful roles and new bots are blocked.\n"
            f"{BULLET} The server owner and whitelisted users are exempt.\n\n"
            f"**Trigger:** 1 action / 10 seconds\n"
            f"**Punishment:** Kick"
        )
        await self._reply_embed(ctx, embed)

    @antinuke.command(name="off", description="Disable Anti-Nuke protection.")
    async def an_off(self, ctx: commands.Context):
        if not await self._guard(ctx, owner_only=True):
            return
        self._cfg(ctx.guild.id)["enabled"] = False
        await self._save()
        await self._reply_embed(ctx, make_embed(
            "Anti-Nuke Disabled",
            "Protection is now **off**. The server is no longer monitored.",
        ))

    @antinuke.command(name="status", description="Show Anti-Nuke status and settings.")
    async def an_status(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        cfg = self._cfg(ctx.guild.id)
        log_ch = f"<#{cfg['log_channel_id']}>" if cfg["log_channel_id"] else "Not set"
        embed = make_embed("Anti-Nuke Status")
        embed.description = (
            f"**Protection:** {'Active' if cfg['enabled'] else 'Inactive'}\n"
            f"**Punishment:** {cfg['punishment'].upper()}\n"
            f"**Trigger:** {cfg['max_actions']} / {cfg['window_seconds']}s\n"
            f"**Log channel:** {log_ch}\n"
            f"**Whitelisted:** {len(cfg['whitelist'])}\n"
            f"**Modules:** {len(CATEGORIES)}"
        )
        await self._reply_embed(ctx, embed)

    @antinuke.command(name="logchannel", description="Set the Anti-Nuke log channel.")
    async def an_logchannel(self, ctx: commands.Context, channel: discord.TextChannel):
        if not await self._guard(ctx, owner_only=True):
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            embed = make_embed("Missing Permissions", color=COLOR_ERR)
            embed.description = (
                f"I need **View Channel**, **Send Messages** and **Embed Links** in {channel.mention}."
            )
            return await ctx.send(embed=embed)
        self._cfg(ctx.guild.id)["log_channel_id"] = channel.id
        await self._save()
        await self._reply_embed(ctx, make_embed(
            "Log Channel Set",
            f"Security logs will be sent to {channel.mention}.",
        ))

    @antinuke.command(name="limit", description="Set how many actions trigger punishment.")
    async def an_limit(self, ctx: commands.Context, actions: int, seconds: int):
        if not await self._guard(ctx, owner_only=True):
            return
        if not 1 <= actions <= 20 or not 3 <= seconds <= 120:
            embed = make_embed("Invalid Values", color=COLOR_ERR)
            embed.description = "`actions` must be **1–20** and `seconds` must be **3–120**."
            return await ctx.send(embed=embed)
        cfg = self._cfg(ctx.guild.id)
        cfg["max_actions"] = actions
        cfg["window_seconds"] = seconds
        await self._save()
        await self._reply_embed(ctx, make_embed(
            "Trigger Updated",
            f"Punishment now triggers after **{actions}** action(s) within **{seconds}** seconds.",
        ))

    @antinuke.command(name="punish", description="Set the punishment: kick, ban or strip.")
    async def an_punish(self, ctx: commands.Context, punishment: Literal["kick", "ban", "strip"]):
        if not await self._guard(ctx, owner_only=True):
            return
        self._cfg(ctx.guild.id)["punishment"] = punishment
        await self._save()
        await self._reply_embed(ctx, make_embed(
            "Punishment Updated",
            f"Unauthorized actions will now result in **{punishment.upper()}**.",
        ))

    # NOTE: HybridGroup nesting uses .group(), not .hybrid_group()
    @antinuke.group(name="whitelist", invoke_without_command=True, description="Manage trusted users.")
    async def an_whitelist(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        await ctx.send(embed=self._whitelist_help(ctx))

    @an_whitelist.command(name="add", description="Whitelist a user or bot (whole server).")
    async def wl_add(self, ctx: commands.Context, user: discord.User):
        if not await self._guard(ctx, owner_only=True):
            return
        cfg = self._cfg(ctx.guild.id)
        if user.id not in cfg["whitelist"]:
            cfg["whitelist"].append(user.id)
            await self._save()
        embed = make_embed("Whitelist Added")
        embed.description = (
            f"{user.mention} now has full immunity.\n"
            f"All {len(CATEGORIES)} modules ignore this user, even after a restart.\n\n"
            f"**Executor:** {ctx.author.mention}\n"
            f"**Target:** {user.mention}"
        )
        await self._reply_embed(ctx, embed)

    @an_whitelist.command(name="remove", description="Remove a user from whitelist.")
    async def wl_remove(self, ctx: commands.Context, user: discord.User):
        if not await self._guard(ctx, owner_only=True):
            return
        cfg = self._cfg(ctx.guild.id)
        if user.id not in cfg["whitelist"]:
            embed = make_embed("Not Whitelisted")
            embed.description = f"{user.mention} is not in the Anti-Nuke whitelist."
            return await ctx.send(embed=embed)
        cfg["whitelist"].remove(user.id)
        await self._save()
        embed = make_embed("Whitelist Removed")
        embed.description = (
            f"{user.mention} is no longer trusted. All protections now apply to them.\n\n"
            f"**Executor:** {ctx.author.mention}\n"
            f"**Target:** {user.mention}"
        )
        await self._reply_embed(ctx, embed)

    @an_whitelist.command(name="list", description="Show all whitelisted users.")
    async def wl_list(self, ctx: commands.Context):
        if not await self._guard(ctx):
            return
        users = self._cfg(ctx.guild.id)["whitelist"]
        embed = make_embed("Whitelist")
        if users:
            embed.description = "\n".join(f"`{i}.` <@{uid}>  `{uid}`" for i, uid in enumerate(users[:25], 1))
            embed.set_footer(text=f"Total: {len(users)}")
        else:
            embed.description = "The whitelist is empty."
        await self._reply_embed(ctx, embed)

    @antinuke.command(name="reset", description="Reset Anti-Nuke settings.")
    async def an_reset(self, ctx: commands.Context):
        if not await self._guard(ctx, owner_only=True):
            return
        self.configs[str(ctx.guild.id)] = dict(DEFAULT_CONFIG)
        self.configs[str(ctx.guild.id)]["whitelist"] = []
        self._history = defaultdict(deque)
        await self._save()
        await self._reply_embed(ctx, make_embed(
            "Settings Reset",
            "All settings were reset. Anti-Nuke is now **off**.",
        ))

    # ================= ?whitelist shortcut =================
    @commands.command(name="whitelist", help="Shortcut for antinuke whitelist")
    @commands.guild_only()
    async def whitelist_shortcut(self, ctx: commands.Context, action: str = None,
                                 user: discord.User = None):
        p = ctx.clean_prefix
        action = (action or "").lower()
        usage = f"{p}whitelist <add|remove|list> [@user]"

        if action == "list":
            return await ctx.invoke(self.wl_list)
        if action in ("add", "remove"):
            if user is None:
                return await self._wrong_usage(
                    ctx, f"{p}whitelist {action} @user", f"{p}whitelist {action} @user",
                    "No user was provided. Mention a user or paste their ID.",
                )
            target = self.wl_add if action == "add" else self.wl_remove
            return await ctx.invoke(target, user=user)

        if not action:
            return await ctx.send(embed=self._whitelist_help(ctx))
        await self._wrong_usage(
            ctx, usage, f"{p}whitelist add @user",
            f"`{action}` is not a valid action. Use `add`, `remove` or `list`.",
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(AntiNuke(bot))