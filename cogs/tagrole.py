"""
Server Tag Role cog  (put this file at:  cogs/tagrole.py)

Standalone: no database or other cog required. Data is saved in data/tagrole.json.
Members who adopt the server tag automatically get a role, and lose it
when they remove the tag (checked every few minutes, and on member updates).

SLASH COMMANDS  (Manage Server permission required)
    /servertag role add role:@role   - set / change the tag role
    /servertag role remove           - stop giving the tag role
    /servertag role list             - show the current tag role
    /servertag check [member]        - check if a member is using the tag
    /servertag sync                  - re-check everyone and fix roles

PREFIX COMMANDS  (alias: tagrole)
    servertag role add @role
    servertag role remove
    servertag role list
    servertag check [@member]
    servertag sync
    servertag syncslash              (Bot Owner only)
    servertag cleanup                (Bot Owner only) remove stale slash commands

REQUIREMENTS:
    - discord.py 2.6 or newer
    - Server Members Intent enabled (Developer Portal + intents.members = True)
    - The bot's top role must be above the tag role, and it needs Manage Roles
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

log = logging.getLogger("TAGROLE")

DATA_FILE = Path("data") / "tagrole.json"
SYNC_INTERVAL_MINUTES = 5
FRESH_CHECK_DELAY = 0.25  # delay between fresh user lookups (rate limits)
ROLE_EDIT_DELAY = 0.7  # small delay between role edits to avoid rate limits


# =========================================================
# EMBEDS (simple)
# =========================================================

def embed_info(title, description):
    return discord.Embed(description=f"**{title}**\n{description}", color=discord.Color.blurple())


def embed_ok(description):
    return discord.Embed(description=f"✅ {description}", color=discord.Color.green())


def embed_err(description):
    return discord.Embed(description=f"❌ {description}", color=discord.Color.red())


# =========================================================
# TAG HELPERS
# =========================================================

def library_supports_tags() -> bool:
    return hasattr(discord, "PrimaryGuild")


def uses_server_tag(member: discord.Member, guild_id: int) -> bool:
    """True if the member has this server's tag adopted and switched on."""
    pg = getattr(member, "primary_guild", None)
    if pg is None:
        pg = getattr(getattr(member, "_user", None), "primary_guild", None)
    if pg is None:
        return False

    enabled = getattr(pg, "identity_enabled", None)
    if enabled is None:
        enabled = getattr(pg, "enabled", True)

    pg_id = getattr(pg, "id", None)
    if pg_id is None:
        pg_id = getattr(pg, "identity_guild_id", None)

    try:
        return bool(enabled) and pg_id is not None and int(pg_id) == int(guild_id)
    except (TypeError, ValueError):
        return False


def is_new_command(cmd) -> bool:
    """True if this registered command is the current /servertag role add structure."""
    if cmd.name != "servertag":
        return False
    for option in getattr(cmd, "options", []) or []:
        if option.name == "role" and any(
            sub.name == "add" for sub in (getattr(option, "options", []) or [])
        ):
            return True
    return False


def has_new_structure(commands_list) -> bool:
    """True if /servertag role add is already registered on Discord."""
    return any(is_new_command(cmd) for cmd in commands_list)


# =========================================================
# COG
# =========================================================

class TagRole(commands.Cog):
    """Gives a role to members who adopt the server tag."""

    servertag_group = app_commands.Group(
        name="servertag",
        description="Server tag role settings (role for members who adopt the server tag)",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )
    role_group = app_commands.Group(
        name="role",
        description="Server tag role (given to members who adopt the server tag)",
        parent=servertag_group,
    )

    def __init__(self, bot):
        self.bot = bot
        self.data: dict = {}  # {"guild_id": {"role_id": int, "enabled": bool}}
        self._auto_synced = False
        self._tasks: set = set()  # background tasks (kept so they are not garbage collected)

    # -----------------------------------------------------
    # Load / unload
    # -----------------------------------------------------

    async def cog_load(self):
        self._load_data()
        if not library_supports_tags():
            log.warning(
                "This discord.py version has no server tag support. "
                "Run: pip install -U discord.py  (2.6+ required)"
            )
        if not self.periodic_sync.is_running():
            self.periodic_sync.start()
        log.info("TagRole cog loaded.")

    async def cog_unload(self):
        self.periodic_sync.cancel()
        for task in list(self._tasks):
            task.cancel()

    # -----------------------------------------------------
    # JSON storage
    # -----------------------------------------------------

    def _load_data(self):
        try:
            self.data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.data = {}
        except (json.JSONDecodeError, OSError) as error:
            log.warning("Could not read tagrole.json (%r). Starting fresh.", error)
            self.data = {}

    def _save_data(self):
        try:
            DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = DATA_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            tmp.replace(DATA_FILE)
        except OSError as error:
            log.error("Could not save tagrole.json: %r", error)

    def get_config(self, guild_id: int):
        """Returns (role_id, enabled) or None."""
        entry = self.data.get(str(guild_id))
        if not entry:
            return None
        return int(entry["role_id"]), bool(entry.get("enabled", True))

    def set_role(self, guild_id: int, role_id: int):
        self.data[str(guild_id)] = {"role_id": int(role_id), "enabled": True}
        self._save_data()

    def disable(self, guild_id: int):
        entry = self.data.get(str(guild_id))
        if entry:
            entry["enabled"] = False
            self._save_data()

    # -----------------------------------------------------
    # Core logic
    # -----------------------------------------------------

    @staticmethod
    def role_problem(guild: discord.Guild, role: discord.Role) -> Optional[str]:
        """Returns the reason a role cannot be given, or None if it is fine."""
        if role.is_default():
            return "You can't use the @everyone role."
        if role.managed:
            return "That role is managed by a bot/integration and can't be assigned."
        me = guild.me
        if me is None or not me.guild_permissions.manage_roles:
            return "I need the **Manage Roles** permission."
        if role >= me.top_role:
            return "Move my top role **above** that role, otherwise I can't assign it."
        return None

    async def sync_member(
        self, member: discord.Member, role: discord.Role, fresh: bool = True
    ) -> Optional[str]:
        """Syncs one member. Returns 'added', 'removed' or None."""
        if member.bot:
            return None

        has_tag = uses_server_tag(member, member.guild.id)
        has_role = role in member.roles

        # The cache can be out of date (Discord has no tag-change event), so before
        # keeping or removing a role, ask Discord for the member's current tag.
        if has_role and fresh:
            try:
                user = await self.bot.fetch_user(member.id)
                has_tag = uses_server_tag(user, member.guild.id)
                await asyncio.sleep(FRESH_CHECK_DELAY)
            except discord.HTTPException as error:
                log.warning("Could not fetch fresh data for %s: %s", member.id, error)

        try:
            if has_tag and not has_role:
                await member.add_roles(role, reason="Server tag adopted")
                return "added"
            if not has_tag and has_role:
                await member.remove_roles(role, reason="Server tag removed")
                return "removed"
        except discord.HTTPException as error:
            log.warning("Role update failed for %s: %s", member.id, error)
        return None

    async def sync_guild(self, guild: discord.Guild):
        """Syncs the whole server. Returns (added, removed)."""
        cfg = self.get_config(guild.id)
        if cfg is None or not cfg[1]:
            return 0, 0

        role = guild.get_role(cfg[0])
        if role is None or self.role_problem(guild, role):
            return 0, 0

        added = removed = 0
        for member in list(guild.members):
            result = await self.sync_member(member, role)
            if result == "added":
                added += 1
            elif result == "removed":
                removed += 1
            if result:
                await asyncio.sleep(ROLE_EDIT_DELAY)
        return added, removed

    async def _sync_one(self, member: discord.Member):
        cfg = self.get_config(member.guild.id)
        if cfg is None or not cfg[1]:
            return
        role = member.guild.get_role(cfg[0])
        if role is not None:
            await self.sync_member(member, role)

    # -----------------------------------------------------
    # Auto slash sync (syncs by itself if the commands are missing on Discord)
    # -----------------------------------------------------

    async def _auto_sync(self) -> int:
        """
        Removes stale / duplicate /servertag commands from Discord, then syncs
        the new commands if they are missing. Returns how many were deleted.
        """
        deleted = 0
        try:
            global_cmds = await self.bot.tree.fetch_commands()
        except discord.HTTPException as error:
            log.warning("Could not fetch slash command list: %r", error)
            return 0

        uses_global = bool(global_cmds)
        guild_cmds_map = {}
        for guild in self.bot.guilds:
            try:
                guild_cmds_map[guild] = await self.bot.tree.fetch_commands(guild=guild)
            except discord.HTTPException:
                guild_cmds_map[guild] = []
        guilds_with_cmds = [g for g, cmds in guild_cmds_map.items() if cmds]

        # Old first-version /tagrole slash command (no longer exists in this cog)
        for cmd in list(global_cmds):
            if cmd.name == "tagrole" and self.bot.tree.get_command("tagrole") is None:
                try:
                    await cmd.delete()
                    global_cmds.remove(cmd)
                    deleted += 1
                except discord.HTTPException as error:
                    log.warning("Could not delete old /tagrole: %r", error)

        global_has_new = has_new_structure(global_cmds)

        # Server-level leftovers: old structure, or duplicates of the global command
        for guild, cmds in guild_cmds_map.items():
            for cmd in list(cmds):
                remove = False
                if cmd.name == "tagrole" and self.bot.tree.get_command("tagrole", guild=guild) is None:
                    remove = True
                elif cmd.name == "servertag" and (not is_new_command(cmd) or global_has_new):
                    remove = True
                if remove:
                    try:
                        await cmd.delete()
                        cmds.remove(cmd)
                        deleted += 1
                    except discord.HTTPException as error:
                        log.warning("Could not delete stale command in %s: %r", guild.id, error)

        registered = global_has_new or any(
            has_new_structure(cmds) for cmds in guild_cmds_map.values()
        )
        if registered:
            log.info("/servertag role add is registered. Removed %s stale command(s).", deleted)
            return deleted

        try:
            if uses_global or not guilds_with_cmds:
                synced = await self.bot.tree.sync()
                log.info("Global slash sync done (%s commands).", len(synced))
            else:
                # The bot uses guild-wise sync: sync in every server that had commands
                for guild in guilds_with_cmds:
                    self.bot.tree.copy_global_to(guild=guild)
                    await self.bot.tree.sync(guild=guild)
                    log.info("Guild slash sync done in %s.", guild.id)
        except discord.HTTPException as error:
            log.warning("Auto slash sync failed: %r", error)
        return deleted

    # -----------------------------------------------------
    # Events
    # -----------------------------------------------------

    @commands.Cog.listener()
    async def on_ready(self):
        if self._auto_synced:
            return
        self._auto_synced = True
        await self._auto_sync()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        await self._sync_one(member)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        await self._sync_one(after)

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User):
        for guild in self.bot.guilds:
            member = guild.get_member(after.id)
            if member is not None:
                await self._sync_one(member)

    @tasks.loop(minutes=SYNC_INTERVAL_MINUTES)
    async def periodic_sync(self):
        for guild in self.bot.guilds:
            try:
                await self.sync_guild(guild)
            except Exception as error:
                log.warning("Periodic tag sync failed in %s: %r", guild.id, error)

    @periodic_sync.before_loop
    async def before_periodic_sync(self):
        await self.bot.wait_until_ready()

    # -----------------------------------------------------
    # Shared command logic
    # -----------------------------------------------------

    async def _apply_role_change(self, guild: discord.Guild, old, role: discord.Role):
        """Runs in the background so the command can reply instantly."""
        try:
            # If the role changed, take the old role away from members using the tag
            if old and old[0] != role.id:
                old_role = guild.get_role(old[0])
                if old_role is not None:
                    for member in list(old_role.members):
                        if uses_server_tag(member, guild.id):
                            try:
                                await member.remove_roles(old_role, reason="Tag role changed")
                                await asyncio.sleep(ROLE_EDIT_DELAY)
                            except discord.HTTPException:
                                pass
            await self.sync_guild(guild)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.warning("Background role update failed in %s: %r", guild.id, error)

    async def do_add(self, guild: discord.Guild, role: discord.Role) -> discord.Embed:
        problem = self.role_problem(guild, role)
        if problem:
            return embed_err(problem)

        old = self.get_config(guild.id)
        self.set_role(guild.id, role.id)

        task = asyncio.create_task(self._apply_role_change(guild, old, role))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

        return embed_ok(
            f"Tag role set to {role.mention}.\n"
            f"Members who adopt the server tag will get this role automatically.\n"
            f"Members already using the tag are being updated in the background."
        )

    async def do_list(self, guild: discord.Guild) -> discord.Embed:
        cfg = self.get_config(guild.id)
        if cfg is None:
            return embed_info("Server Tag Role", "No tag role has been set yet.")
        role = guild.get_role(cfg[0])
        role_text = role.mention if role else f"`{cfg[0]}` (role not found)"
        status = "Enabled" if cfg[1] else "Disabled"
        return embed_info("Server Tag Role", f"**Role:** {role_text}\n**Status:** {status}")

    async def do_check(self, member: discord.Member) -> discord.Embed:
        if not library_supports_tags():
            return embed_err(
                "This discord.py version is too old. **2.6 or newer** is required: "
                "`pip install -U discord.py`"
            )
        cfg = self.get_config(member.guild.id)
        has_tag = uses_server_tag(member, member.guild.id)
        has_role = False
        if cfg:
            role = member.guild.get_role(cfg[0])
            has_role = role is not None and role in member.roles
        return embed_info(
            "Tag Check",
            f"**Member:** {member.mention}\n"
            f"**Server tag:** {'In use' if has_tag else 'Not in use'}\n"
            f"**Role:** {'Has it' if has_role else 'Does not have it'}",
        )

    async def do_remove(self, guild: discord.Guild) -> discord.Embed:
        cfg = self.get_config(guild.id)
        if cfg is None or not cfg[1]:
            return embed_err("No tag role is set.")
        self.disable(guild.id)
        return embed_ok("Tag role turned off. Members who already have the role will keep it.")

    async def do_sync(self, guild: discord.Guild) -> discord.Embed:
        cfg = self.get_config(guild.id)
        if cfg is None or not cfg[1]:
            return embed_err("Set a role first with `/servertag role add`.")
        added, removed = await self.sync_guild(guild)
        return embed_ok(
            f"Sync complete. Role given to **{added}** member(s), removed from **{removed}** member(s)."
        )

    # =====================================================
    # SLASH COMMANDS
    # =====================================================

    @staticmethod
    def _can_manage(interaction: discord.Interaction) -> bool:
        perms = getattr(interaction.user, "guild_permissions", None)
        return bool(perms and perms.manage_guild)

    @staticmethod
    async def _deny(interaction: discord.Interaction):
        await interaction.response.send_message(
            embed=embed_err("You need the **Manage Server** permission."), ephemeral=True
        )

    @role_group.command(name="add", description="Add the role given to members who adopt the server tag")
    @app_commands.describe(role="The role to give to members who adopt the server tag")
    async def slash_role_add(self, interaction: discord.Interaction, role: discord.Role):
        if not self._can_manage(interaction):
            return await self._deny(interaction)
        await interaction.response.defer()
        await interaction.followup.send(embed=await self.do_add(interaction.guild, role))

    @role_group.command(name="remove", description="Remove the server tag role (stop giving it)")
    async def slash_role_remove(self, interaction: discord.Interaction):
        if not self._can_manage(interaction):
            return await self._deny(interaction)
        await interaction.response.send_message(embed=await self.do_remove(interaction.guild))

    @role_group.command(name="list", description="Show the current server tag role")
    async def slash_role_list(self, interaction: discord.Interaction):
        if not self._can_manage(interaction):
            return await self._deny(interaction)
        await interaction.response.send_message(embed=await self.do_list(interaction.guild))

    @servertag_group.command(name="check", description="Check if a member is using the server tag")
    @app_commands.describe(member="Member to check (leave empty for yourself)")
    async def slash_check(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        if not self._can_manage(interaction):
            return await self._deny(interaction)
        await interaction.response.send_message(embed=await self.do_check(member or interaction.user))

    @servertag_group.command(name="sync", description="Re-check all members and fix server tag roles")
    async def slash_sync(self, interaction: discord.Interaction):
        if not self._can_manage(interaction):
            return await self._deny(interaction)
        await interaction.response.defer()
        await interaction.followup.send(embed=await self.do_sync(interaction.guild))

    async def cog_app_command_error(self, interaction: discord.Interaction, error):
        original = getattr(error, "original", error)
        log.error("Servertag slash error: %r", original, exc_info=original)
        embed = embed_err("The command failed. Please try again.")
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            pass

    # =====================================================
    # PREFIX COMMANDS
    # =====================================================

    @commands.group(name="servertag", aliases=["tagrole"], invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def servertag_prefix(self, ctx: commands.Context):
        await ctx.send(
            embed=embed_info(
                "Server Tag Role",
                "`servertag role add @role`\n"
                "`servertag role remove`\n"
                "`servertag role list`\n"
                "`servertag check [@member]`\n"
                "`servertag sync`",
            )
        )

    @servertag_prefix.group(name="role", invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def prefix_role(self, ctx: commands.Context):
        await ctx.send(
            embed=embed_info(
                "Server Tag Role",
                "`servertag role add @role`\n`servertag role remove`\n`servertag role list`",
            )
        )

    @prefix_role.command(name="add", aliases=["set"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def prefix_role_add(self, ctx: commands.Context, role: discord.Role):
        async with ctx.typing():
            embed = await self.do_add(ctx.guild, role)
        await ctx.send(embed=embed)

    @prefix_role.command(name="remove", aliases=["off", "disable"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def prefix_role_remove(self, ctx: commands.Context):
        await ctx.send(embed=await self.do_remove(ctx.guild))

    @prefix_role.command(name="list", aliases=["show"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def prefix_role_list(self, ctx: commands.Context):
        await ctx.send(embed=await self.do_list(ctx.guild))

    @servertag_prefix.command(name="check")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def prefix_check(self, ctx: commands.Context, member: discord.Member = None):
        await ctx.send(embed=await self.do_check(member or ctx.author))

    @servertag_prefix.command(name="sync")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def prefix_sync(self, ctx: commands.Context):
        async with ctx.typing():
            embed = await self.do_sync(ctx.guild)
        await ctx.send(embed=embed)

    @servertag_prefix.command(name="syncslash")
    @commands.guild_only()
    async def prefix_syncslash(self, ctx: commands.Context):
        """Bot Owner only: syncs slash commands with Discord."""
        try:
            is_owner = await self.bot.is_owner(ctx.author)
        except Exception:
            is_owner = False
        if not is_owner:
            await ctx.send(embed=embed_err("Only the Bot Owner can use this."))
            return
        try:
            synced = await self.bot.tree.sync()
        except discord.HTTPException as error:
            await ctx.send(embed=embed_err(f"Sync failed: `{error}`"))
            return
        await ctx.send(
            embed=embed_ok(
                f"Synced **{len(synced)}** slash command(s).\n"
                "Reload Discord (`Ctrl + R`) and `/servertag role add` will show up."
            )
        )

    @servertag_prefix.command(name="cleanup")
    @commands.guild_only()
    async def prefix_cleanup(self, ctx: commands.Context):
        """Bot Owner only: removes stale/duplicate /servertag commands."""
        try:
            is_owner = await self.bot.is_owner(ctx.author)
        except Exception:
            is_owner = False
        if not is_owner:
            await ctx.send(embed=embed_err("Only the Bot Owner can use this."))
            return
        async with ctx.typing():
            deleted = await self._auto_sync()
        await ctx.send(
            embed=embed_ok(
                f"Cleanup done. Removed **{deleted}** stale command(s).\n"
                "Reload Discord (`Ctrl + R`) to see the change."
            )
        )

    async def cog_command_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send(embed=embed_err("You need the **Manage Server** permission."))
        elif isinstance(error, (commands.RoleNotFound, commands.MissingRequiredArgument, commands.BadArgument)):
            await ctx.send(embed=embed_err("Please give a valid role. Example: `servertag role add @role`"))
        elif isinstance(error, commands.NoPrivateMessage):
            await ctx.send(embed=embed_err("This command can only be used in a server."))
        elif isinstance(error, commands.CheckFailure):
            pass
        else:
            log.error("Servertag prefix error: %r", error, exc_info=error)


# =========================================================
# SETUP
# =========================================================

async def setup(bot):
    await bot.add_cog(TagRole(bot))