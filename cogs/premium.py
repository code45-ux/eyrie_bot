"""
WESTMARCH GUARDIAN - Premium cog  (put this file at:  cogs/premium.py)

SLASH COMMANDS
  Bot owner only
    /premium grant  premium [member] [user_id] [server_id]
    /premium revoke premium [member] [user_id] [server_id]
    /premium status [member] [user_id] [server_id]   (anyone can check their own status)
        premium   = Profile / Banner / No-Prefix / Music / All
        user_id   = paste a user ID instead of picking a member (works for people who are not here)
        server_id = paste a server ID to give / remove Premium in ANOTHER server
                    (leave empty to use the server you are typing in)

  Members (Profile Premium to edit; Banner Premium for the banner)
    /profile show [member]
    /profile nick name
    /profile bio text
    /profile avatar image
    /profile banner image
    /profile reset

  Bot's server-specific profile (needs Profile Premium + Manage Server;
  the banner needs Banner Premium + Manage Server)
    /botprofile nick | avatar | banner | bio | reset

PREFIX COMMANDS
    premium grant @member <profile|banner|noprefix|music|all>
    premium grant <profile|banner|noprefix|music|all> <user_id> <server_id>
    premium revoke  (same formats as grant)
    premium status [@member or user_id] [server_id]
    premium sync                       (re-registers slash commands)
        The owner commands work from ANY server the bot is in, and in the bot's DM.
        With a user ID + server ID the member does not need to be in the server you type in.
        The Premium type can be written anywhere in the command; the user ID must come
        before the server ID.
    profile [@member] | profile avatar | profile banner | profile nick <name>
    profile bio <text> | profile reset

OWNER DETECTION (any one of these makes you the Bot Owner)
    - bot.owner_id / bot.owner_ids
    - OWNER_ID / OWNER_IDS / BOT_OWNER_ID in your .env (comma separated)
    - The application owner / Team members in the Discord Developer Portal

OTHER COGS can check premium with:
    await bot.has_premium(guild_id, user_id, "noprefix")   # or "music" / "profile" / "banner"
"""

import base64
import io
import logging
import os
import re
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("WESTGUARDIAN.PREMIUM")

MAX_IMAGE_SIZE = 8 * 1024 * 1024
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

PREMIUM_TYPES = ("profile", "banner", "noprefix", "music")
PREMIUM_NAMES = {
    "profile": "Profile Premium",
    "banner": "Banner Premium",
    "noprefix": "No-Prefix Premium",
    "music": "Music Premium",
    "all": "All Premium",
}
PREMIUM_CHOICES = [
    app_commands.Choice(name=name, value=key)
    for key, name in PREMIUM_NAMES.items()
]
PREFIX_ALIASES = {
    "profile": "profile",
    "banner": "banner",
    "noprefix": "noprefix",
    "no-prefix": "noprefix",
    "np": "noprefix",
    "music": "music",
    "all": "all",
}

# /botprofile commands also need the Manage Server permission.
# Set to False if every Profile Premium member should be allowed to use them.
BOTPROFILE_REQUIRES_MANAGE_GUILD = True

# .env variables that may contain owner user IDs (comma / space separated).
OWNER_ENV_KEYS = ("OWNER_ID", "OWNER_IDS", "BOT_OWNER_ID")


# =========================================================
# OWNER HELPERS
# =========================================================

def parse_ids(value) -> set:
    """Turn an int / str / list / set of IDs (even strings) into a set of ints."""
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
        for part in re.split(r"[,\s]+", str(item)):
            part = part.strip().strip("\"'")
            if part.isdigit():
                result.add(int(part))
    return result


def extract_id(text) -> Optional[int]:
    """Gets a Discord ID out of '123456789012345678', '<@123...>' or '<@!123...>'."""
    match = re.search(r"\d{15,21}", str(text))
    return int(match.group(0)) if match else None


def premium_owner_only():
    """Prefix-command check: uses the same owner detection as the slash commands."""

    async def predicate(ctx):
        cog = ctx.bot.get_cog("Premium")
        if cog is not None and await cog._is_owner(ctx.author):
            return True
        raise commands.NotOwner("Only the Bot Owner can manage Premium.")

    return commands.check(predicate)


# =========================================================
# EMBED HELPERS  (plain: no emoji, no title, no footer, no timestamp)
# =========================================================

def make_embed(title=None, description=None, color=None):
    """Plain embed. Only the text is shown; title / color are ignored on purpose."""
    return discord.Embed(description=description if description is not None else title)


def make_error_embed(title, description):
    return make_embed(None, description)


def make_success_embed(title, description):
    return make_embed(None, description)


def label_of(premium_type):
    return PREMIUM_NAMES.get(premium_type, str(premium_type).title())


def make_premium_result_embed(member, premium_type, action, dm_sent, server_name=None):
    label = label_of(premium_type)
    where = f" in **{discord.utils.escape_markdown(server_name)}**" if server_name else ""

    if action == "grant":
        text = f"{member.mention} has been granted **{label}**{where}."
    else:
        text = f"**{label}** has been removed from {member.mention}{where}."

    if not dm_sent:
        text += "\nDM could not be delivered."

    return make_embed(None, text)


def make_status_embed(member, status, is_owner=False, server_name=None):
    lines = [member.mention]
    if server_name:
        lines.append(f"Server: {discord.utils.escape_markdown(server_name)}")
    for premium_type in PREMIUM_TYPES:
        state = "Active" if premium_type in status else "Inactive"
        lines.append(f"{PREMIUM_NAMES[premium_type]}: {state}")
    if is_owner:
        lines.append("Bot Owner: all Premium is free.")
    return make_embed(None, "\n".join(lines))


# =========================================================
# IMAGE / PROFILE HELPERS
# =========================================================

async def read_image(attachment: discord.Attachment):
    if attachment.size > MAX_IMAGE_SIZE:
        raise ValueError("Image size must be 8 MB or smaller.")

    extension = Path(attachment.filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Supported formats: PNG, JPG, JPEG, WEBP and GIF.")

    if attachment.content_type and not attachment.content_type.startswith("image/"):
        raise ValueError("Please upload a valid image.")

    data = await attachment.read()
    if not data:
        raise ValueError("The uploaded image is empty.")
    if len(data) > MAX_IMAGE_SIZE:
        raise ValueError("Image size must be 8 MB or smaller.")

    return data, extension


def to_data_uri(data: bytes, extension: str) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{MIME_TYPES[extension]};base64,{encoded}"


def build_profile_embed(member, row=None, show_banner=True):
    files = []

    nickname = row["nickname"] if row is not None else None
    bio = row["bio"] if row is not None else None

    name = discord.utils.escape_markdown(nickname or member.display_name)
    lines = [f"**{name}**"]

    embed = discord.Embed()

    if row is None:
        lines.append("This member does not have a custom server profile.")
        embed.description = "\n".join(lines)
        embed.set_thumbnail(url=member.display_avatar.url)
        return embed, files

    if bio:
        lines.append(bio)
    elif not (row["avatar"] or row["banner"] or nickname):
        lines.append("No custom profile details have been set.")

    embed.description = "\n".join(lines)

    if row["avatar"]:
        avatar_name = f"profile_avatar{row['avatar_ext'] or '.png'}"
        files.append(discord.File(io.BytesIO(row["avatar"]), filename=avatar_name))
        embed.set_thumbnail(url=f"attachment://{avatar_name}")
    else:
        embed.set_thumbnail(url=member.display_avatar.url)

    if row["banner"] and show_banner:
        banner_name = f"profile_banner{row['banner_ext'] or '.png'}"
        files.append(discord.File(io.BytesIO(row["banner"]), filename=banner_name))
        embed.set_image(url=f"attachment://{banner_name}")

    return embed, files


# =========================================================
# COG
# =========================================================

class Premium(commands.Cog):
    """Premium management, custom member profiles and bot server profile."""

    # guild_only is OFF here so the owner can also use /premium in the bot's DM
    # (with a server ID). Everything else still works the same.
    premium_group = app_commands.Group(
        name="premium",
        description="Bot Owner Premium management",
        guild_only=False,
    )
    profile_group = app_commands.Group(
        name="profile",
        description="View and manage member custom profiles",
        guild_only=True,
    )
    botprofile_group = app_commands.Group(
        name="botprofile",
        description="Manage the bot's server-specific profile",
        guild_only=True,
    )

    def __init__(self, bot):
        self.bot = bot
        self._app_owner_ids: set = set()
        self._app_owners_loaded = False

    # -----------------------------------------------------
    # Setup / teardown
    # -----------------------------------------------------

    async def cog_load(self):
        db = self.bot.db

        await db.execute("""
            CREATE TABLE IF NOT EXISTS premium_members (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                granted_by INTEGER NOT NULL,
                granted_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS premium_profiles (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                avatar BLOB,
                avatar_ext TEXT,
                banner BLOB,
                banner_ext TEXT,
                nickname TEXT,
                bio TEXT,
                PRIMARY KEY (guild_id, user_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS premium_entitlements (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                premium_type TEXT NOT NULL,
                granted_by INTEGER NOT NULL,
                granted_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id, premium_type)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS premium_migrations (
                name TEXT PRIMARY KEY
            )
        """)

        # Add columns that older versions of this table did not have.
        columns = await db.fetchall("PRAGMA table_info(premium_profiles)")
        existing = set()
        for column in columns:
            try:
                existing.add(column["name"])
            except (TypeError, KeyError, IndexError):
                existing.add(column[1])

        for column, definition in (
            ("avatar_ext", "TEXT"),
            ("banner_ext", "TEXT"),
            ("nickname", "TEXT"),
            ("bio", "TEXT"),
        ):
            if column not in existing:
                await db.execute(
                    f"ALTER TABLE premium_profiles ADD COLUMN {column} {definition}"
                )

        # One-time import of the old "premium_members" table as Profile Premium.
        migration = await db.fetchone(
            "SELECT name FROM premium_migrations WHERE name=?",
            "legacy_profile_premium",
        )
        if migration is None:
            await db.execute("""
                INSERT OR IGNORE INTO premium_entitlements (
                    guild_id, user_id, premium_type, granted_by, granted_at
                )
                SELECT guild_id, user_id, 'profile', granted_by, granted_at
                FROM premium_members
            """)
            await db.execute(
                "INSERT INTO premium_migrations (name) VALUES (?)",
                "legacy_profile_premium",
            )

        # Lets other cogs do:  await self.bot.has_premium(guild_id, user_id, "music")
        self.bot.has_premium = self.has_premium

        # Try to learn the real application owner(s) right away.
        await self._load_app_owners()

        log.info("Premium database initialized. Known owner IDs: %s", self._all_owner_ids())

    async def cog_unload(self):
        checker = getattr(self.bot, "has_premium", None)
        # Bound-method objects are recreated on attribute access, so compare __self__.
        if getattr(checker, "__self__", None) is self:
            delattr(self.bot, "has_premium")

    @commands.Cog.listener()
    async def on_ready(self):
        # If the cog loaded before the bot logged in, fetch the owners now.
        await self._load_app_owners()

    # -----------------------------------------------------
    # Owner detection
    # -----------------------------------------------------

    async def _load_app_owners(self):
        """Read the application owner / Team members from Discord (cached)."""
        if self._app_owners_loaded:
            return
        try:
            info = await self.bot.application_info()
        except Exception as error:
            log.warning("Could not fetch application info for owner check: %r", error)
            return

        ids = set()
        team = getattr(info, "team", None)
        if team is not None:
            owner_id = getattr(team, "owner_id", None)
            if owner_id:
                ids.add(int(owner_id))
            for team_member in getattr(team, "members", []) or []:
                ids.add(int(team_member.id))
        owner = getattr(info, "owner", None)
        if owner is not None:
            ids.add(int(owner.id))

        self._app_owner_ids = ids
        self._app_owners_loaded = True

    def _all_owner_ids(self) -> set:
        ids = set()
        ids |= parse_ids(getattr(self.bot, "owner_ids", None))
        ids |= parse_ids(getattr(self.bot, "owner_id", None))
        for key in OWNER_ENV_KEYS:
            ids |= parse_ids(os.getenv(key))
        ids |= self._app_owner_ids
        return ids

    def is_bot_owner(self, user_id: int) -> bool:
        try:
            return int(user_id) in self._all_owner_ids()
        except (TypeError, ValueError):
            return False

    async def _is_owner(self, user) -> bool:
        await self._load_app_owners()
        if self.is_bot_owner(user.id):
            return True
        try:
            return bool(await self.bot.is_owner(user))
        except Exception:
            return False

    async def _is_owner_id(self, user_id: int) -> bool:
        await self._load_app_owners()
        return self.is_bot_owner(user_id)

    # -----------------------------------------------------
    # Generic helpers
    # -----------------------------------------------------

    async def _reply(self, interaction: discord.Interaction, **kwargs):
        """Send a message whether or not the interaction was already acknowledged."""
        try:
            if interaction.response.is_done():
                await interaction.followup.send(**kwargs)
            else:
                await interaction.response.send_message(**kwargs)
        except discord.HTTPException as error:
            log.warning("Could not reply to interaction: %s", error)

    async def _owner_only(self, interaction: discord.Interaction) -> bool:
        if await self._is_owner(interaction.user):
            return True

        log.warning(
            "Owner check FAILED for user %s (%s). Known owner IDs: %s. "
            "Set OWNER_ID in your .env to your Discord user ID to fix this.",
            interaction.user,
            interaction.user.id,
            self._all_owner_ids() or "none",
        )
        await self._reply(
            interaction,
            embed=make_error_embed(
                "Permission Denied",
                "Only the Bot Owner can manage Premium.",
            ),
            ephemeral=True,
        )
        return False

    async def cog_app_command_error(self, interaction, error):
        original = getattr(error, "original", error)
        log.error(
            "Premium slash command error (/%s): %r",
            getattr(interaction.command, "qualified_name", "?"),
            original,
            exc_info=original,
        )
        await self._reply(
            interaction,
            embed=make_error_embed(
                "Something went wrong",
                "The command failed. Please try again; the bot owner can check the console log.",
            ),
            ephemeral=True,
        )

    # -----------------------------------------------------
    # Premium database
    # -----------------------------------------------------

    async def has_premium(self, guild_id, user_id, premium_type):
        if await self._is_owner_id(user_id):
            return True
        row = await self.bot.db.fetchone(
            """
            SELECT premium_type FROM premium_entitlements
            WHERE guild_id=? AND user_id=? AND premium_type=?
            """,
            guild_id,
            user_id,
            premium_type,
        )
        return row is not None

    async def get_premium_status(self, guild_id, user_id):
        if await self._is_owner_id(user_id):
            return set(PREMIUM_TYPES)
        rows = await self.bot.db.fetchall(
            "SELECT premium_type FROM premium_entitlements WHERE guild_id=? AND user_id=?",
            guild_id,
            user_id,
        )
        return {row["premium_type"] for row in rows}

    async def grant_premium(self, guild_id, user_id, premium_type, granted_by):
        if premium_type == "all":
            types = PREMIUM_TYPES
        elif premium_type in PREMIUM_TYPES:
            types = (premium_type,)
        else:
            raise ValueError("Invalid Premium type.")

        now = int(discord.utils.utcnow().timestamp())
        for item in types:
            await self.bot.db.execute(
                """
                INSERT INTO premium_entitlements (
                    guild_id, user_id, premium_type, granted_by, granted_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id, premium_type)
                DO UPDATE SET
                    granted_by=excluded.granted_by,
                    granted_at=excluded.granted_at
                """,
                guild_id,
                user_id,
                item,
                granted_by,
                now,
            )

        return await self.send_premium_dm(user_id, guild_id, types, "grant", granted_by)

    async def revoke_premium(self, guild_id, user_id, premium_type, revoked_by=None):
        """Returns None if the member had nothing to revoke, else True/False (DM sent)."""
        if premium_type == "all":
            rows = await self.bot.db.fetchall(
                "SELECT premium_type FROM premium_entitlements WHERE guild_id=? AND user_id=?",
                guild_id,
                user_id,
            )
            revoked_types = [
                row["premium_type"]
                for row in rows
                if row["premium_type"] in PREMIUM_TYPES
            ]
            await self.bot.db.execute(
                "DELETE FROM premium_entitlements WHERE guild_id=? AND user_id=?",
                guild_id,
                user_id,
            )
        elif premium_type in PREMIUM_TYPES:
            row = await self.bot.db.fetchone(
                """
                SELECT premium_type FROM premium_entitlements
                WHERE guild_id=? AND user_id=? AND premium_type=?
                """,
                guild_id,
                user_id,
                premium_type,
            )
            revoked_types = [premium_type] if row else []
            await self.bot.db.execute(
                """
                DELETE FROM premium_entitlements
                WHERE guild_id=? AND user_id=? AND premium_type=?
                """,
                guild_id,
                user_id,
                premium_type,
            )
        else:
            raise ValueError("Invalid Premium type.")

        if not revoked_types:
            return None

        return await self.send_premium_dm(
            user_id, guild_id, revoked_types, "revoke", revoked_by
        )

    async def send_premium_dm(self, user_id, guild_id, premium_types, action, actor_id=None):
        user = self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except discord.HTTPException:
                log.warning("Could not fetch Premium user %s.", user_id)
                return False

        guild = self.bot.get_guild(guild_id)
        guild_name = guild.name if guild else "Discord Server"

        if isinstance(premium_types, str):
            premium_types = [premium_types]
        features = "\n".join(label_of(item) for item in premium_types)

        if action == "grant":
            text = f"Premium granted in **{guild_name}**\n{features}"
            by_label = "Granted by"
        elif action == "revoke":
            text = f"Premium removed in **{guild_name}**\n{features}"
            by_label = "Removed by"
        else:
            return False

        if actor_id:
            text += f"\n{by_label} <@{actor_id}>"

        embed = make_embed(None, text)

        try:
            await user.send(embed=embed)
            return True
        except discord.HTTPException:  # includes Forbidden (DMs closed)
            log.warning("Could not send Premium DM to %s.", user_id)
            return False

    # -----------------------------------------------------
    # Profile database
    # -----------------------------------------------------

    async def get_profile(self, guild_id, user_id):
        return await self.bot.db.fetchone(
            "SELECT * FROM premium_profiles WHERE guild_id=? AND user_id=?",
            guild_id,
            user_id,
        )

    async def save_image(self, guild_id, user_id, image_type, data, extension):
        if image_type not in ("avatar", "banner"):
            raise ValueError("Invalid image type.")
        ext_column = f"{image_type}_ext"
        await self.bot.db.execute(
            f"""
            INSERT INTO premium_profiles (guild_id, user_id, {image_type}, {ext_column})
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id)
            DO UPDATE SET
                {image_type}=excluded.{image_type},
                {ext_column}=excluded.{ext_column}
            """,
            guild_id,
            user_id,
            data,
            extension,
        )

    async def save_text(self, guild_id, user_id, column, value):
        if column not in ("nickname", "bio"):
            raise ValueError("Invalid profile field.")
        await self.bot.db.execute(
            f"""
            INSERT INTO premium_profiles (guild_id, user_id, {column})
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, user_id)
            DO UPDATE SET {column}=excluded.{column}
            """,
            guild_id,
            user_id,
            value,
        )

    async def has_profile_access(self, guild_id, user_id):
        """Profile Premium OR Banner Premium shows the custom profile."""
        return (
            await self.has_premium(guild_id, user_id, "profile")
            or await self.has_premium(guild_id, user_id, "banner")
        )

    async def profile_embed_for(self, guild_id, member):
        row = None
        if await self.has_profile_access(guild_id, member.id):
            row = await self.get_profile(guild_id, member.id)
        show_banner = await self.has_premium(guild_id, member.id, "banner")
        return build_profile_embed(member, row, show_banner)

    async def reset_profile(self, guild_id, user_id):
        await self.bot.db.execute(
            "DELETE FROM premium_profiles WHERE guild_id=? AND user_id=?",
            guild_id,
            user_id,
        )

    def _profile_required_embed(self, what, premium_type="profile"):
        return make_error_embed(
            f"{label_of(premium_type)} Required",
            f"You need **{label_of(premium_type)}** to {what}.",
        )

    # -----------------------------------------------------
    # Shared grant / revoke logic (slash + prefix)
    # -----------------------------------------------------

    async def run_grant(self, guild_id, member, premium_type, actor_id, server_name=None):
        if member.bot:
            return make_error_embed("Invalid Member", "Bots cannot receive Premium.")
        dm_sent = await self.grant_premium(guild_id, member.id, premium_type, actor_id)
        return make_premium_result_embed(member, premium_type, "grant", dm_sent, server_name)

    async def run_revoke(self, guild_id, member, premium_type, actor_id, server_name=None):
        dm_sent = await self.revoke_premium(guild_id, member.id, premium_type, actor_id)
        if dm_sent is None:
            where = f" in **{discord.utils.escape_markdown(server_name)}**" if server_name else ""
            return make_error_embed(
                "Premium Not Found",
                f"{member.mention} does not have **{label_of(premium_type)}** active{where}.",
            )
        return make_premium_result_embed(member, premium_type, "revoke", dm_sent, server_name)

    # -----------------------------------------------------
    # Target lookup (user ID + server ID from anywhere)
    # -----------------------------------------------------

    async def _fetch_target_user(self, user_id: int, guild: Optional[discord.Guild] = None):
        """Member from the server if possible, otherwise any Discord user by ID."""
        if guild is not None:
            member = guild.get_member(user_id)
            if member is not None:
                return member
        user = self.bot.get_user(user_id)
        if user is not None:
            return user
        try:
            return await self.bot.fetch_user(user_id)
        except discord.HTTPException:
            return None

    async def _resolve_target(self, current_guild, user_obj, user_id, server_id, default_user=None):
        """Returns (user, guild, error_embed). Exactly one of (user+guild) / error is set.

        user_obj   = a member / user picked or mentioned by the owner (or None)
        user_id    = a user ID / mention text (or None)
        server_id  = a server ID (or None -> the server the command was typed in)
        """
        # server
        if server_id not in (None, ""):
            guild_id = extract_id(server_id)
            if guild_id is None:
                return None, None, make_error_embed("Invalid Server", "That is not a valid server ID.")
        elif current_guild is not None:
            guild_id = current_guild.id
        else:
            return None, None, make_error_embed(
                "Server Required", "Add a server ID, because you are not in a server right now."
            )

        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return None, None, make_error_embed(
                "Server Not Found", "I am not in a server with that ID."
            )

        # user
        if user_obj is not None:
            user = user_obj
        elif user_id not in (None, ""):
            target_id = extract_id(user_id)
            if target_id is None:
                return None, None, make_error_embed("Invalid User", "That is not a valid user ID.")
            user = await self._fetch_target_user(target_id, guild)
            if user is None:
                return None, None, make_error_embed("User Not Found", "No Discord user has that ID.")
        elif default_user is not None:
            user = default_user
        else:
            return None, None, make_error_embed(
                "User Required", "Pick a member or paste a user ID."
            )

        return user, guild, None

    def _parse_prefix_args(self, args, need_type=True):
        """Reads the free-form prefix arguments.

        Premium type: any position.  First ID = user, second ID = server.
        Returns (premium_type, user_text, server_text, error_embed).
        """
        premium_type = None
        ids = []
        for token in args:
            low = token.lower().strip()
            if premium_type is None and low in PREFIX_ALIASES:
                premium_type = PREFIX_ALIASES[low]
                continue
            if extract_id(token) is not None:
                ids.append(token)
                continue
            return None, None, None, make_error_embed(
                "Invalid Argument", f"I could not understand `{discord.utils.escape_markdown(token)[:50]}`."
            )

        if need_type and premium_type is None:
            return None, None, None, make_error_embed(
                "Invalid Type", "Use one of: `profile`, `banner`, `noprefix`, `music`, `all`."
            )
        if len(ids) > 2:
            return None, None, None, make_error_embed(
                "Too Many IDs", "Use: user ID first, then server ID."
            )

        user_text = ids[0] if len(ids) >= 1 else None
        server_text = ids[1] if len(ids) == 2 else None
        return premium_type, user_text, server_text, None

    # =====================================================
    # SLASH: /premium
    # =====================================================

    @premium_group.command(name="grant", description="Grant Premium to a member (Bot Owner only)")
    @app_commands.describe(
        premium="Which Premium to grant",
        member="Member who receives Premium",
        user_id="Or paste a user ID (works for people who are not in this server)",
        server_id="Server ID to give Premium in (empty = this server)",
    )
    @app_commands.choices(premium=PREMIUM_CHOICES)
    async def slash_premium_grant(
        self,
        interaction: discord.Interaction,
        premium: app_commands.Choice[str],
        member: Optional[discord.User] = None,
        user_id: Optional[str] = None,
        server_id: Optional[str] = None,
    ):
        if not await self._owner_only(interaction):
            return
        await interaction.response.defer()
        user, guild, error = await self._resolve_target(
            interaction.guild, member, user_id, server_id
        )
        if error is not None:
            await interaction.followup.send(embed=error)
            return
        other_server = interaction.guild_id != guild.id
        embed = await self.run_grant(
            guild.id, user, premium.value, interaction.user.id,
            guild.name if other_server else None,
        )
        await interaction.followup.send(embed=embed)

    @premium_group.command(name="revoke", description="Revoke Premium from a member (Bot Owner only)")
    @app_commands.describe(
        premium="Which Premium to revoke",
        member="Member who loses Premium",
        user_id="Or paste a user ID (works for people who are not in this server)",
        server_id="Server ID to remove Premium in (empty = this server)",
    )
    @app_commands.choices(premium=PREMIUM_CHOICES)
    async def slash_premium_revoke(
        self,
        interaction: discord.Interaction,
        premium: app_commands.Choice[str],
        member: Optional[discord.User] = None,
        user_id: Optional[str] = None,
        server_id: Optional[str] = None,
    ):
        if not await self._owner_only(interaction):
            return
        await interaction.response.defer()
        user, guild, error = await self._resolve_target(
            interaction.guild, member, user_id, server_id
        )
        if error is not None:
            await interaction.followup.send(embed=error)
            return
        other_server = interaction.guild_id != guild.id
        embed = await self.run_revoke(
            guild.id, user, premium.value, interaction.user.id,
            guild.name if other_server else None,
        )
        await interaction.followup.send(embed=embed)

    @premium_group.command(name="status", description="Check Premium status")
    @app_commands.describe(
        member="Member to check (Bot Owner only; leave empty for yourself)",
        user_id="Or paste a user ID (Bot Owner only)",
        server_id="Server ID to check (empty = this server)",
    )
    async def slash_premium_status(
        self,
        interaction: discord.Interaction,
        member: Optional[discord.User] = None,
        user_id: Optional[str] = None,
        server_id: Optional[str] = None,
    ):
        user, guild, error = await self._resolve_target(
            interaction.guild, member, user_id, server_id, default_user=interaction.user
        )
        if error is not None:
            await self._reply(interaction, embed=error, ephemeral=True)
            return

        is_self = user.id == interaction.user.id
        if not is_self and not await self._owner_only(interaction):
            return

        await interaction.response.defer(ephemeral=is_self)
        status = await self.get_premium_status(guild.id, user.id)
        other_server = interaction.guild_id != guild.id
        await interaction.followup.send(
            embed=make_status_embed(
                user, status, self.is_bot_owner(user.id),
                guild.name if other_server else None,
            )
        )

    # =====================================================
    # SLASH: /profile
    # =====================================================

    async def _profile_gate(self, interaction, what, premium_type="profile") -> bool:
        """Call AFTER defer(ephemeral=True). Sends an error and returns False if not premium."""
        if await self.has_premium(interaction.guild_id, interaction.user.id, premium_type):
            return True
        await interaction.followup.send(
            embed=self._profile_required_embed(what, premium_type), ephemeral=True
        )
        return False

    @profile_group.command(name="show", description="Show a member's custom server profile")
    @app_commands.describe(member="Member to view (leave empty for yourself)")
    async def slash_profile_show(
        self,
        interaction: discord.Interaction,
        member: Optional[discord.Member] = None,
    ):
        await interaction.response.defer()
        member = member or interaction.user

        embed, files = await self.profile_embed_for(interaction.guild_id, member)
        await interaction.followup.send(embed=embed, files=files)

    @profile_group.command(name="nick", description="Set your custom profile nickname")
    @app_commands.describe(name="Your profile nickname (1-32 characters)")
    async def slash_profile_nick(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 32],
    ):
        await interaction.response.defer(ephemeral=True)
        if not await self._profile_gate(interaction, "change your profile nickname"):
            return
        await self.save_text(interaction.guild_id, interaction.user.id, "nickname", name)
        await interaction.followup.send(
            embed=make_success_embed(
                "Nickname Updated",
                f"Your profile nickname is now **{discord.utils.escape_markdown(name)}**.",
            ),
            ephemeral=True,
        )

    @profile_group.command(name="bio", description="Set your custom profile bio")
    @app_commands.describe(text="Your bio (1-500 characters)")
    async def slash_profile_bio(
        self,
        interaction: discord.Interaction,
        text: app_commands.Range[str, 1, 500],
    ):
        await interaction.response.defer(ephemeral=True)
        if not await self._profile_gate(interaction, "change your profile bio"):
            return
        await self.save_text(interaction.guild_id, interaction.user.id, "bio", text)
        await interaction.followup.send(
            embed=make_success_embed("Bio Updated", "Your profile bio has been updated."),
            ephemeral=True,
        )

    async def _slash_set_image(self, interaction, image, kind):
        await interaction.response.defer(ephemeral=True)
        needed = "banner" if kind == "banner" else "profile"
        if not await self._profile_gate(interaction, f"change your profile {kind}", needed):
            return
        try:
            data, extension = await read_image(image)
        except ValueError as error:
            await interaction.followup.send(
                embed=make_error_embed("Invalid Image", str(error)), ephemeral=True
            )
            return
        await self.save_image(interaction.guild_id, interaction.user.id, kind, data, extension)
        await interaction.followup.send(
            embed=make_success_embed(
                f"{kind.title()} Updated",
                f"Your profile {kind} has been updated.",
            ),
            ephemeral=True,
        )

    @profile_group.command(name="avatar", description="Set your custom profile avatar")
    @app_commands.describe(image="PNG, JPG, WEBP or GIF (max 8 MB)")
    async def slash_profile_avatar(
        self, interaction: discord.Interaction, image: discord.Attachment
    ):
        await self._slash_set_image(interaction, image, "avatar")

    @profile_group.command(name="banner", description="Set your custom profile banner")
    @app_commands.describe(image="PNG, JPG, WEBP or GIF (max 8 MB)")
    async def slash_profile_banner(
        self, interaction: discord.Interaction, image: discord.Attachment
    ):
        await self._slash_set_image(interaction, image, "banner")

    @profile_group.command(name="reset", description="Reset your custom profile")
    async def slash_profile_reset(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if not await self._profile_gate(interaction, "reset your custom profile"):
            return
        await self.reset_profile(interaction.guild_id, interaction.user.id)
        await interaction.followup.send(
            embed=make_success_embed("Profile Reset", "Your custom profile has been reset."),
            ephemeral=True,
        )

    # =====================================================
    # SLASH: /botprofile  (bot's own per-server profile)
    # =====================================================

    async def _botprofile_gate(self, interaction, premium_type="profile") -> bool:
        """Call AFTER defer(ephemeral=True)."""
        if not await self.has_premium(interaction.guild_id, interaction.user.id, premium_type):
            await interaction.followup.send(
                embed=self._profile_required_embed(
                    "edit the bot profile in this server", premium_type
                ),
                ephemeral=True,
            )
            return False

        if BOTPROFILE_REQUIRES_MANAGE_GUILD:
            allowed = (
                interaction.user.guild_permissions.manage_guild
                or await self._is_owner(interaction.user)
            )
            if not allowed:
                await interaction.followup.send(
                    embed=make_error_embed(
                        "Permission Denied",
                        "You need the **Manage Server** permission to edit the bot profile.",
                    ),
                    ephemeral=True,
                )
                return False
        return True

    async def _patch_bot_member(self, guild_id, payload):
        route = discord.http.Route(
            "PATCH",
            "/guilds/{guild_id}/members/@me",
            guild_id=guild_id,
        )
        await self.bot.http.request(route, json=payload)

    async def _apply_botprofile(self, interaction, payload, title, text):
        """Call AFTER defer + gate."""
        try:
            await self._patch_bot_member(interaction.guild_id, payload)
        except discord.Forbidden:
            await interaction.followup.send(
                embed=make_error_embed(
                    "Permission Denied",
                    "Discord rejected this change. Check the bot's permissions "
                    "(it needs Change Nickname for nicknames).",
                ),
                ephemeral=True,
            )
        except discord.HTTPException as error:
            log.warning(
                "Bot guild profile update failed in guild %s: %s",
                interaction.guild_id,
                error,
            )
            await interaction.followup.send(
                embed=make_error_embed(
                    "Update Failed",
                    f"Discord could not update the bot profile. {error.text or 'Try a different image or text.'}",
                ),
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                embed=make_success_embed(title, text), ephemeral=True
            )

    @botprofile_group.command(name="nick", description="Change the bot nickname in this server")
    @app_commands.describe(name="New bot nickname (1-32 characters)")
    async def slash_botprofile_nick(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 32],
    ):
        await interaction.response.defer(ephemeral=True)
        if not await self._botprofile_gate(interaction):
            return
        await self._apply_botprofile(
            interaction,
            {"nick": name},
            "Bot Nickname Updated",
            f"The bot nickname is now **{discord.utils.escape_markdown(name)}**.",
        )

    @botprofile_group.command(name="bio", description="Change the bot bio in this server")
    @app_commands.describe(text="New bot bio (1-190 characters)")
    async def slash_botprofile_bio(
        self,
        interaction: discord.Interaction,
        text: app_commands.Range[str, 1, 190],
    ):
        await interaction.response.defer(ephemeral=True)
        if not await self._botprofile_gate(interaction):
            return
        await self._apply_botprofile(
            interaction,
            {"bio": text},
            "Bot Bio Updated",
            "The bot bio has been changed **in this server only**.",
        )

    async def _slash_botprofile_image(self, interaction, image, kind):
        await interaction.response.defer(ephemeral=True)
        needed = "banner" if kind == "banner" else "profile"
        if not await self._botprofile_gate(interaction, needed):
            return
        try:
            data, extension = await read_image(image)
        except ValueError as error:
            await interaction.followup.send(
                embed=make_error_embed("Invalid Image", str(error)), ephemeral=True
            )
            return
        await self._apply_botprofile(
            interaction,
            {kind: to_data_uri(data, extension)},
            f"Bot {kind.title()} Updated",
            f"The bot {kind} has been changed **in this server only**.",
        )

    @botprofile_group.command(name="avatar", description="Change the bot avatar in this server")
    @app_commands.describe(image="PNG, JPG, WEBP or GIF (max 8 MB)")
    async def slash_botprofile_avatar(
        self, interaction: discord.Interaction, image: discord.Attachment
    ):
        await self._slash_botprofile_image(interaction, image, "avatar")

    @botprofile_group.command(name="banner", description="Change the bot banner in this server")
    @app_commands.describe(image="PNG, JPG, WEBP or GIF (max 8 MB)")
    async def slash_botprofile_banner(
        self, interaction: discord.Interaction, image: discord.Attachment
    ):
        await self._slash_botprofile_image(interaction, image, "banner")

    @botprofile_group.command(name="reset", description="Reset the bot profile in this server")
    async def slash_botprofile_reset(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if not await self._botprofile_gate(interaction):
            return
        await self._apply_botprofile(
            interaction,
            {"nick": None, "avatar": None, "banner": None, "bio": None},
            "Bot Profile Reset",
            "The bot's server-specific nickname, avatar, banner and bio have been reset.",
        )

    # =====================================================
    # PREFIX: premium   (works in any server and in the bot's DM)
    # =====================================================

    @commands.group(name="premium", invoke_without_command=True)
    @premium_owner_only()
    async def premium_prefix(self, ctx):
        await ctx.send(
            embed=make_embed(
                None,
                (
                    "`premium grant @member <profile|banner|noprefix|music|all>`\n"
                    "`premium revoke @member <profile|banner|noprefix|music|all>`\n"
                    "`premium status @member`\n"
                    "`premium sync`\n\n"
                    "From anywhere, with IDs (user ID first, then server ID):\n"
                    "`premium grant <type> <user_id> <server_id>`\n"
                    "`premium revoke <type> <user_id> <server_id>`\n"
                    "`premium status <user_id> <server_id>`\n\n"
                    "Slash version: `/premium grant`, `/premium revoke`, `/premium status`"
                ),
            )
        )

    @staticmethod
    def _parse_type(value: str):
        return PREFIX_ALIASES.get(value.lower().strip())

    @premium_prefix.command(name="grant")
    @premium_owner_only()
    async def prefix_premium_grant(self, ctx, *args: str):
        premium_type, user_text, server_text, error = self._parse_prefix_args(args)
        if error is not None:
            await ctx.send(embed=error)
            return

        user, guild, error = await self._resolve_target(ctx.guild, None, user_text, server_text)
        if error is not None:
            await ctx.send(embed=error)
            return

        other_server = ctx.guild is None or ctx.guild.id != guild.id
        await ctx.send(
            embed=await self.run_grant(
                guild.id, user, premium_type, ctx.author.id,
                guild.name if other_server else None,
            )
        )

    @premium_prefix.command(name="revoke")
    @premium_owner_only()
    async def prefix_premium_revoke(self, ctx, *args: str):
        premium_type, user_text, server_text, error = self._parse_prefix_args(args)
        if error is not None:
            await ctx.send(embed=error)
            return

        user, guild, error = await self._resolve_target(ctx.guild, None, user_text, server_text)
        if error is not None:
            await ctx.send(embed=error)
            return

        other_server = ctx.guild is None or ctx.guild.id != guild.id
        await ctx.send(
            embed=await self.run_revoke(
                guild.id, user, premium_type, ctx.author.id,
                guild.name if other_server else None,
            )
        )

    @premium_prefix.command(name="status")
    @premium_owner_only()
    async def prefix_premium_status(self, ctx, *args: str):
        _, user_text, server_text, error = self._parse_prefix_args(args, need_type=False)
        if error is not None:
            await ctx.send(embed=error)
            return

        user, guild, error = await self._resolve_target(
            ctx.guild, None, user_text, server_text, default_user=ctx.author
        )
        if error is not None:
            await ctx.send(embed=error)
            return

        status = await self.get_premium_status(guild.id, user.id)
        other_server = ctx.guild is None or ctx.guild.id != guild.id
        await ctx.send(
            embed=make_status_embed(
                user, status, self.is_bot_owner(user.id),
                guild.name if other_server else None,
            )
        )

    @premium_prefix.command(name="sync")
    @premium_owner_only()
    async def prefix_premium_sync(self, ctx):
        """Re-register slash commands so new options (like Banner Premium) show up"""
        try:
            synced = await self.bot.tree.sync()
        except discord.HTTPException as error:
            await ctx.send(
                embed=make_error_embed("Sync Failed", f"Discord rejected the sync: {error}")
            )
            return
        await ctx.send(
            embed=make_embed(
                None,
                f"Synced {len(synced)} slash commands. Reload Discord (Ctrl+R) to see them.",
            )
        )

    # =====================================================
    # PREFIX: profile
    # =====================================================

    async def _prefix_gate(self, ctx, what, premium_type="profile") -> bool:
        if await self.has_premium(ctx.guild.id, ctx.author.id, premium_type):
            return True
        await ctx.send(embed=self._profile_required_embed(what, premium_type))
        return False

    @commands.group(name="profile", invoke_without_command=True)
    @commands.guild_only()
    async def profile_prefix(self, ctx, member: discord.Member = None):
        member = member or ctx.author
        embed, files = await self.profile_embed_for(ctx.guild.id, member)
        await ctx.send(embed=embed, files=files)

    @profile_prefix.command(name="nick")
    @commands.guild_only()
    async def prefix_profile_nick(self, ctx, *, name: str):
        if not await self._prefix_gate(ctx, "change your profile nickname"):
            return
        if len(name) > 32:
            await ctx.send(embed=make_error_embed("Too Long", "Nickname must be 32 characters or fewer."))
            return
        await self.save_text(ctx.guild.id, ctx.author.id, "nickname", name)
        await ctx.send(embed=make_success_embed("Nickname Updated", "Your profile nickname has been updated."))

    @profile_prefix.command(name="bio")
    @commands.guild_only()
    async def prefix_profile_bio(self, ctx, *, text: str):
        if not await self._prefix_gate(ctx, "change your profile bio"):
            return
        if len(text) > 500:
            await ctx.send(embed=make_error_embed("Too Long", "Bio must be 500 characters or fewer."))
            return
        await self.save_text(ctx.guild.id, ctx.author.id, "bio", text)
        await ctx.send(embed=make_success_embed("Bio Updated", "Your profile bio has been updated."))

    async def _prefix_set_image(self, ctx, kind):
        needed = "banner" if kind == "banner" else "profile"
        if not await self._prefix_gate(ctx, f"change your profile {kind}", needed):
            return
        if not ctx.message.attachments:
            await ctx.send(
                embed=make_error_embed("Image Required", "Please attach an image with this command.")
            )
            return
        try:
            data, extension = await read_image(ctx.message.attachments[0])
        except ValueError as error:
            await ctx.send(embed=make_error_embed("Invalid Image", str(error)))
            return
        await self.save_image(ctx.guild.id, ctx.author.id, kind, data, extension)
        await ctx.send(
            embed=make_success_embed(f"{kind.title()} Updated", f"Your profile {kind} has been updated.")
        )

    @profile_prefix.command(name="avatar")
    @commands.guild_only()
    async def prefix_profile_avatar(self, ctx):
        await self._prefix_set_image(ctx, "avatar")

    @profile_prefix.command(name="banner")
    @commands.guild_only()
    async def prefix_profile_banner(self, ctx):
        await self._prefix_set_image(ctx, "banner")

    @profile_prefix.command(name="reset")
    @commands.guild_only()
    async def prefix_profile_reset(self, ctx):
        if not await self._prefix_gate(ctx, "reset your custom profile"):
            return
        await self.reset_profile(ctx.guild.id, ctx.author.id)
        await ctx.send(embed=make_success_embed("Profile Reset", "Your custom profile has been reset."))


# =========================================================
# SETUP
# =========================================================

async def setup(bot):
    await bot.add_cog(Premium(bot))