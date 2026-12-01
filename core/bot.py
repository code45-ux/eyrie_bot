import difflib
import logging
import os
import re
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from . import config
from .db import Database, Settings
from .embeds import BRAND_COLOR

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv not installed; config.py may load .env itself
    pass


log = logging.getLogger("Eyrie")


EXTENSIONS = [
    "events",
    "settings",
    "help",
    "nickname",
    "leveling",
    "jail",
    "moderation",
    "antinuke",
    "automod",
    "voice",
    "music",
    "utility",
    "welcome",
    "afk",
    "premium",
    "giveway",
    "botinfo",
    "autoresponder",
    "autoreact",
    "logsetup",
    "ticket",
    "noprefix",
    "annoy",
    "steal",
    "imagine",
    "sticky",
    "announce",
    "roleplay",
    "invite",
    "status",
    "restart",
    "ownerlog",
    "tagrole",
]

OWNER_ENV_KEYS = ("OWNER_ID", "OWNER_IDS", "BOT_OWNER_ID")


def parse_ids(value) -> set:
    """
    Convert int / str / list / set of IDs into a clean set of ints.

    Handles "123", "123,456", "123 456", [123, "456"], {123} and None.
    """

    result = set()

    if value is None:
        return result

    if isinstance(value, (int, str)):
        value = [value]

    try:
        items = list(value)
    except TypeError:
        return result

    for item in items:
        for match in re.findall(r"\d{15,25}", str(item)):
            result.add(int(match))

    return result


def collect_configured_owner_ids() -> set:
    """Owner IDs from config.py and from the environment (.env)."""

    ids = set()

    for name in ("OWNER_IDS", "OWNER_ID", "BOT_OWNER_ID"):
        ids |= parse_ids(getattr(config, name, None))

    for key in OWNER_ENV_KEYS:
        ids |= parse_ids(os.getenv(key))

    return ids


async def get_prefix(bot, message):
    """Return configured prefix or Premium no-prefix access."""

    if message.guild is None:
        return commands.when_mentioned_or(
            config.DEFAULT_PREFIX
        )(bot, message)

    prefix = bot.prefix_for(message.guild)

    if not message.author.bot:
        try:
            premium = await bot.db.fetchone(
                """
                SELECT premium_type
                FROM premium_entitlements
                WHERE guild_id = ?
                AND user_id = ?
                AND premium_type IN ('noprefix', 'all')
                """,
                message.guild.id,
                message.author.id,
            )

            if premium is not None:
                return commands.when_mentioned_or(
                    prefix,
                    "",
                )(bot, message)

        except Exception:
            log.debug(
                "No-Prefix Premium lookup unavailable.",
                exc_info=True,
            )

    return commands.when_mentioned_or(
        prefix
    )(bot, message)


def install_owner_bypass():
    """
    Bot owner passes EVERY command check (has_permissions, is_owner,
    cog checks, custom checks...) in every server. Runs once at startup.
    """

    if getattr(commands.Command, "_owner_bypass_installed", False):
        return

    # ---------- Prefix commands ----------
    original_prefix_can_run = commands.Command.can_run

    async def prefix_can_run(self, ctx):
        bot = ctx.bot
        checker = getattr(bot, "is_owner_id", None)

        if ctx.guild is not None and checker and checker(ctx.author.id):
            return True

        return await original_prefix_can_run(self, ctx)

    commands.Command.can_run = prefix_can_run
    commands.Command._owner_bypass_installed = True

    # ---------- Slash commands ----------
    def wrap(original):
        async def wrapper(self, interaction):
            client = interaction.client
            checker = getattr(client, "is_owner_id", None)

            if (
                interaction.guild is not None
                and checker
                and checker(interaction.user.id)
            ):
                return True

            return await original(self, interaction)

        return wrapper

    for cls in (app_commands.Command, app_commands.Group, app_commands.ContextMenu):
        original = getattr(cls, "_check_can_run", None)

        if original is not None:
            setattr(cls, "_check_can_run", wrap(original))

    log.info("Owner bypass installed for prefix and slash commands.")


class AmythicalBot(commands.Bot):

    def __init__(self):
        intents = discord.Intents.default()

        intents.guilds = True
        intents.members = True
        intents.message_content = True
        intents.messages = True
        intents.moderation = True
        intents.voice_states = True

        configured_owner_ids = collect_configured_owner_ids()

        super().__init__(
            command_prefix=get_prefix,
            intents=intents,
            help_command=None,
            case_insensitive=True,
            strip_after_prefix=True,
            # Never pass owner_id and owner_ids together.
            # An empty set is falsy, so discord.py falls back to the
            # application owner automatically in that case.
            owner_ids=configured_owner_ids,
            allowed_mentions=discord.AllowedMentions(
                everyone=False,
                roles=False,
                users=True,
                replied_user=False,
            ),
            status=discord.Status.dnd,
            activity=discord.Activity(
                type=discord.ActivityType.listening,
                name="/help • Server Management",
            ),
        )

        # Bot startup time
        self.start_time = datetime.now(timezone.utc)

        # Database and guild settings
        self.db = Database(config.DB_PATH)
        self.cfg = Settings(self.db)

        self._extensions_loaded = False

        if not configured_owner_ids:
            log.warning(
                "No owner IDs found in config.py or .env "
                "(OWNER_ID / OWNER_IDS). Falling back to the "
                "Discord application owner."
            )

    # ==========================================
    # OWNER HELPERS
    # ==========================================

    async def load_application_owners(self):
        """
        Add the Developer Portal application owner / Team members
        to bot.owner_ids, so owner checks work everywhere.
        """

        ids = parse_ids(self.owner_ids)
        ids |= parse_ids(self.owner_id)

        try:
            info = await self.application_info()

            team = getattr(info, "team", None)

            if team is not None:
                if getattr(team, "owner_id", None):
                    ids.add(int(team.owner_id))

                for team_member in getattr(team, "members", []) or []:
                    ids.add(int(team_member.id))

            owner = getattr(info, "owner", None)

            if owner is not None:
                ids.add(int(owner.id))

        except Exception as error:
            log.warning(
                "Could not fetch application owner: %r",
                error,
            )

        # Use only owner_ids (never both owner_id and owner_ids).
        self.owner_ids = ids
        self.owner_id = None

        log.info("Bot owner IDs: %s", sorted(self.owner_ids))

    def is_owner_id(self, user_id) -> bool:
        """Sync owner check usable from any cog."""

        try:
            return int(user_id) in parse_ids(self.owner_ids)
        except (TypeError, ValueError):
            return False

    def prefix_for(self, guild):
        """Get the prefix configured for a guild."""

        if guild is None:
            return config.DEFAULT_PREFIX

        return self.cfg.get(
            guild.id,
            "prefix",
            config.DEFAULT_PREFIX,
        )

    def suggest_commands(self, typed, limit=3):
        """Return the closest matching command names."""

        typed = typed.lower().replace(" ", "")

        if len(typed) < 2:
            return []

        scored = []

        for name, cmd in self.all_commands.items():
            if getattr(cmd, "hidden", False):
                continue

            score = difflib.SequenceMatcher(
                None,
                typed,
                name,
            ).ratio()

            if sorted(typed) == sorted(name):
                score = max(score, 0.9)

            if (
                len(typed) >= 4
                and len(name) >= 4
                and (typed in name or name in typed)
            ):
                score = max(score, 0.75)

            if len(name) >= 6:
                for i in range(3, len(name) - 2):
                    if name[:i] in typed and name[i:] in typed:
                        score = max(score, 0.95)
                        break

            if score >= 0.55:
                scored.append((score, cmd.qualified_name))

        scored.sort(key=lambda x: x[0], reverse=True)

        result = []

        for _, qualified in scored:
            if qualified not in result:
                result.append(qualified)

            if len(result) == limit:
                break

        return result

    async def setup_hook(self):
        """Initialize owners, database, load cogs and sync commands."""

        log.info("Starting WESTMARCH GUARDIAN...")

        # ==========================================
        # OWNERS (must be first, before any cog loads)
        # ==========================================

        await self.load_application_owners()

        # Owner passes every permission / check in every server.
        install_owner_bypass()

        # ==========================================
        # DATABASE
        # ==========================================

        await self.db.connect()
        log.info("Database connected.")

        # ==========================================
        # GUILD SETTINGS
        # ==========================================

        await self.cfg.load()
        log.info("Guild settings loaded.")

        # ==========================================
        # LOAD EXTENSIONS
        # ==========================================

        if not self._extensions_loaded:

            for extension in EXTENSIONS:
                extension_name = f"cogs.{extension}"

                try:
                    await self.load_extension(extension_name)

                    log.info(
                        "Loaded %s",
                        extension_name,
                    )

                except commands.ExtensionAlreadyLoaded:
                    log.warning(
                        "%s is already loaded.",
                        extension_name,
                    )

                except Exception:
                    log.exception(
                        "FAILED to load %s",
                        extension_name,
                    )

            self._extensions_loaded = True

        # ==========================================
        # GLOBAL SLASH COMMAND SYNC
        # ==========================================
        # Only global sync is supported here.
        # No guild command copying or syncing.
        # ==========================================

        if config.SYNC_GLOBAL:

            try:
                synced = await self.tree.sync()

                log.info(
                    "Successfully synced %s slash commands globally.",
                    len(synced),
                )

            except discord.HTTPException:
                log.exception(
                    "Discord API error while syncing slash commands."
                )

            except Exception:
                log.exception(
                    "Unexpected error while syncing slash commands."
                )

        else:
            log.info(
                "Global slash command sync is disabled "
                "(SYNC_GLOBAL=false)."
            )

    async def on_ready(self):

        log.info(
            "Logged in as %s (%s) in %s servers",
            self.user,
            self.user.id if self.user else "Unknown",
            len(self.guilds),
        )

        log.info("Owner IDs in use: %s", sorted(parse_ids(self.owner_ids)))

    async def on_command_error(self, ctx, error):
        """
        Suggest commands only when a command is not found.

        Other errors are handled by events.py.
        """

        if not isinstance(error, commands.CommandNotFound):
            return

        if not ctx.prefix:
            return

        raw = ctx.message.content[
            len(ctx.prefix):
        ].strip().lower()

        words = raw.split()

        tries = []

        if len(words) >= 2:
            tries.append(words[0] + words[1])

        if words:
            tries.append(words[0])

        found = []

        for typed in tries:
            for name in self.suggest_commands(typed):
                if name not in found:
                    found.append(name)

        found = found[:4]

        if not found:
            return

        lines = []

        for name in found:
            cmd = self.get_command(name)

            sig = (
                f" {cmd.signature}"
                if cmd and cmd.signature
                else ""
            )

            desc = (
                cmd.help or cmd.short_doc or ""
            ) if cmd else ""

            line = (
                f"`{ctx.clean_prefix}{name}{sig}`"
            )

            if desc:
                line += (
                    f"\n└ {desc.splitlines()[0][:80]}"
                )

            lines.append(line)

            if isinstance(cmd, commands.Group):

                for sub in cmd.commands:
                    ssig = (
                        f" {sub.signature}"
                        if sub.signature
                        else ""
                    )

                    lines.append(
                        f"`{ctx.clean_prefix}"
                        f"{sub.qualified_name}{ssig}`"
                    )

        embed = discord.Embed(
            title="❓ Command not found",
            description=(
                "Did you mean one of these?\n\n"
                + "\n".join(lines)
            )[:4000],
            color=BRAND_COLOR,
        )

        try:
            await ctx.reply(
                embed=embed,
                mention_author=False,
                delete_after=20,
            )

        except discord.HTTPException:
            pass