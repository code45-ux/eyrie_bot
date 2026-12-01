"""
cogs/ownerlog.py - Owner-only log system (v3)

One command (`ownerlog setup`) creates a private "Bot Logs" category with all
the log channels in your official server. Only the bot owner can see them.

The slash command (/ownerlog ...) exists ONLY in the official server and is not
shown in any other server. Nobody except the owner can use it.

What gets logged (no other cog needs to be edited):
    - Every command the owner runs (noprefix, premium, everything) -> auto log
    - Bot added to / removed from a server
    - Command errors
    - Every log is also copied to an `all-logs` channel (see everything in one place)

Commands (owner only):
    ownerlog setup    - create the log channels in the official server
    ownerlog status   - show where each log channel is
    ownerlog test     - send a test log to every channel
    ownerlog reset    - forget the saved setup (channels are not deleted)

To send a log manually from another cog:
    from cogs.ownerlog import owner_log
    await owner_log(self.bot, "noprefix", "No-prefix Added",
                    fields=[("User", f"{user} (`{user.id}`)", True)])
"""

import json
import traceback
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from discord.ext.commands.hybrid import HybridAppCommand

OFFICIAL_GUILD_ID = 1572261450137731082  # your fixed official server ID
DATA_FILE = "owner_log.json"
CATEGORY_NAME = "Bot Logs"

LOG_ALL_USERS = False  # set to True to log commands from everyone, not just the owner
IGNORED_COGS = {"OwnerLog"}  # commands from these cogs are not logged (e.g. add "Music")

# kind -> (channel name, topic, embed color)
LOG_TYPES: dict[str, tuple[str, str, int]] = {
    "all":      ("all-logs", "All logs in one place", 0x95A5A6),
    "noprefix": ("noprefix-logs", "No-prefix access added / removed", 0x6C3BD1),
    "premium":  ("premium-logs", "Premium added / removed / expired", 0xF1C40F),
    "commands": ("owner-commands", "Commands run by the owner", 0x3498DB),
    "guilds":   ("guild-logs", "Bot server join / leave", 0x2ECC71),
    "errors":   ("error-logs", "Command errors", 0xE74C3C),
    "general":  ("general-logs", "Other owner actions", 0x1ABC9C),
}


# ----------------------------------------------------------------- storage
def load_data() -> dict:
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_data(data: dict) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def err_embed(text: str) -> discord.Embed:
    return discord.Embed(description=text, color=0xE74C3C)


# ----------------------------------------------------------------- helper
async def owner_log(
    bot: commands.Bot,
    kind: str,
    title: str,
    description: Optional[str] = None,
    *,
    fields: Optional[list[tuple[str, str, bool]]] = None,
    user: Optional[discord.abc.User] = None,
) -> bool:
    """Call this from any other cog to send a log. It never raises, so it can't break the bot."""
    cog = bot.get_cog("OwnerLog")
    if cog is None:
        return False
    return await cog.log(kind, title, description, fields=fields, user=user)


# --------------------------------------------------------------------- cog
class OwnerLog(commands.Cog):
    """Owner-only logs"""

    # slash group: only exists in the official server, hidden from non-admins
    slash = app_commands.Group(
        name="ownerlog",
        description="Owner log system",
        guild_ids=[OFFICIAL_GUILD_ID],
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data: dict = load_data()  # {"guild_id", "category_id", "channels": {kind: id}}

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    # ------------------------------------------------------------ core
    def get_channel(self, kind: str) -> Optional[discord.TextChannel]:
        channel_id = self.data.get("channels", {}).get(kind)
        if not channel_id:
            return None
        channel = self.bot.get_channel(channel_id)
        return channel if isinstance(channel, discord.TextChannel) else None

    async def log(
        self,
        kind: str,
        title: str,
        description: Optional[str] = None,
        *,
        fields: Optional[list[tuple[str, str, bool]]] = None,
        user: Optional[discord.abc.User] = None,
    ) -> bool:
        # the specific channel (or general if missing), then a copy in all-logs
        targets: list[discord.TextChannel] = []
        specific = self.get_channel(kind) or self.get_channel("general")
        if specific:
            targets.append(specific)
        everything = self.get_channel("all")
        if everything and everything not in targets:
            targets.append(everything)
        if not targets:
            return False

        color = LOG_TYPES.get(kind, LOG_TYPES["general"])[2]
        embed = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=datetime.now(timezone.utc),
        )
        for name, value, inline in fields or []:
            embed.add_field(name=name, value=str(value)[:1024] or "-", inline=inline)
        if user is not None:
            embed.set_thumbnail(url=user.display_avatar.url)
        embed.set_footer(text=f"{kind.capitalize()} log")

        sent = False
        for channel in targets:
            try:
                await channel.send(embed=embed)
                sent = True
            except Exception:
                traceback.print_exc()
        return sent

    @staticmethod
    def kind_for(cog_name: str, command_name: str) -> str:
        """Decide which log channel a command goes to"""
        name = f"{cog_name} {command_name}".lower()
        if "noprefix" in name:
            return "noprefix"
        if "premium" in name:
            return "premium"
        return "commands"

    # ------------------------------------------------------------ shared logic
    async def _run_setup(self, guild: discord.Guild, user: discord.abc.User) -> discord.Embed:
        if guild.id != OFFICIAL_GUILD_ID:
            return err_embed("This can only be run in the official server.")
        me = guild.me
        if not me.guild_permissions.manage_channels:
            return err_embed("I need the **Manage Channels** permission.")

        # only the owners (and the bot) can see the channels
        overwrites: dict = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, embed_links=True, read_message_history=True),
        }
        for owner_id in self.bot.owner_ids or []:
            member = guild.get_member(owner_id)
            if member:
                overwrites[member] = discord.PermissionOverwrite(
                    view_channel=True, read_message_history=True, send_messages=False)

        same_guild = self.data.get("guild_id") == guild.id

        # category
        category = guild.get_channel(self.data.get("category_id", 0)) if same_guild else None
        if not isinstance(category, discord.CategoryChannel):
            category = discord.utils.get(guild.categories, name=CATEGORY_NAME)
        if category is None:
            category = await guild.create_category(
                CATEGORY_NAME, overwrites=overwrites, reason="Owner log setup")
        else:
            await category.edit(overwrites=overwrites)

        saved = self.data.get("channels", {}) if same_guild else {}
        channels: dict[str, int] = {}
        for kind, (name, topic, _color) in LOG_TYPES.items():
            channel = guild.get_channel(saved.get(kind, 0))
            if not isinstance(channel, discord.TextChannel):
                channel = discord.utils.get(category.text_channels, name=name)
            if channel is None:
                channel = await guild.create_text_channel(
                    name, category=category, topic=topic,
                    overwrites=overwrites, reason="Owner log setup")
            else:
                await channel.edit(category=category, overwrites=overwrites, topic=topic)
            channels[kind] = channel.id

        self.data = {"guild_id": guild.id, "category_id": category.id, "channels": channels}
        save_data(self.data)

        await self.log("general", "Log system ready",
                       f"Setup by {user.mention} in **{guild.name}**.", user=user)

        lines = [f"• {LOG_TYPES[k][1]} → <#{cid}>" for k, cid in channels.items()]
        return discord.Embed(title="Owner logs ready", description="\n".join(lines), color=0x2ECC71)

    def _status_embed(self) -> discord.Embed:
        if not self.data.get("channels"):
            return err_embed("Not set up yet. Run `ownerlog setup` in the official server.")
        lines = []
        for kind in LOG_TYPES:
            channel = self.get_channel(kind)
            lines.append(f"• **{kind}** → {channel.mention if channel else '`missing` (run setup again)'}")
        return discord.Embed(title="Owner log status", description="\n".join(lines), color=0x6C3BD1)

    async def _run_test(self, user: discord.abc.User) -> discord.Embed:
        if not self.data.get("channels"):
            return err_embed("Run `ownerlog setup` first.")
        sent = 0
        for kind in LOG_TYPES:
            if kind == "all":
                continue
            ok = await self.log(kind, "Test log", f"Triggered by {user.mention}.", user=user)
            sent += int(ok)
        return discord.Embed(
            description=f"Test log sent to **{sent}/{len(LOG_TYPES) - 1}** channels (all of them also appear in `all-logs`).",
            color=0x6C3BD1)

    def _reset(self) -> discord.Embed:
        self.data = {}
        save_data(self.data)
        return discord.Embed(
            description="Log setup has been reset. The channels were not deleted, you can delete them manually.",
            color=0x6C3BD1)

    # ------------------------------------------------------------ prefix commands
    @commands.group(name="ownerlog", hidden=True, invoke_without_command=True)
    async def ownerlog(self, ctx: commands.Context):
        await ctx.send(embed=discord.Embed(
            description="`ownerlog setup` • `ownerlog status` • `ownerlog test` • `ownerlog reset`",
            color=0x6C3BD1))

    @ownerlog.command(name="setup")
    @commands.guild_only()
    async def prefix_setup(self, ctx: commands.Context):
        async with ctx.typing():
            embed = await self._run_setup(ctx.guild, ctx.author)
        await ctx.send(embed=embed)

    @ownerlog.command(name="status")
    async def prefix_status(self, ctx: commands.Context):
        await ctx.send(embed=self._status_embed())

    @ownerlog.command(name="test")
    async def prefix_test(self, ctx: commands.Context):
        await ctx.send(embed=await self._run_test(ctx.author))

    @ownerlog.command(name="reset")
    async def prefix_reset(self, ctx: commands.Context):
        await ctx.send(embed=self._reset())

    # ------------------------------------------------------------ slash commands
    async def _owner_only(self, interaction: discord.Interaction) -> bool:
        if await self.bot.is_owner(interaction.user):
            return True
        await interaction.response.send_message(
            embed=err_embed("This is for the bot owner only."), ephemeral=True)
        return False

    @slash.command(name="setup", description="Create the log channels")
    async def slash_setup(self, interaction: discord.Interaction):
        if not await self._owner_only(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        embed = await self._run_setup(interaction.guild, interaction.user)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @slash.command(name="status", description="Show the log channels")
    async def slash_status(self, interaction: discord.Interaction):
        if not await self._owner_only(interaction):
            return
        await interaction.response.send_message(embed=self._status_embed(), ephemeral=True)

    @slash.command(name="test", description="Send a test log to every log channel")
    async def slash_test(self, interaction: discord.Interaction):
        if not await self._owner_only(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(embed=await self._run_test(interaction.user), ephemeral=True)

    @slash.command(name="reset", description="Forget the saved log setup")
    async def slash_reset(self, interaction: discord.Interaction):
        if not await self._owner_only(interaction):
            return
        await interaction.response.send_message(embed=self._reset(), ephemeral=True)

    # ------------------------------------------------------------ auto logs
    async def _log_command(self, user, cog_name: str, command_name: str, shown: str,
                           guild: Optional[discord.Guild], channel) -> None:
        if cog_name in IGNORED_COGS or command_name.startswith("ownerlog"):
            return
        if not LOG_ALL_USERS and not await self.bot.is_owner(user):
            return
        kind = self.kind_for(cog_name, command_name)
        await self.log(kind, "Command used", fields=[
            ("User", f"{user} (`{user.id}`)", True),
            ("Command", f"`{command_name}`", True),
            ("Server", f"{guild.name} (`{guild.id}`)" if guild else "DM", True),
            ("Channel", getattr(channel, "mention", "-"), True),
            ("Input", f"```{shown[:900]}```", False),
        ], user=user)

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context):
        """Prefix commands + hybrid (slash) commands"""
        if ctx.command is None:
            return
        if ctx.interaction is not None:
            parts = [str(a) for a in ctx.args[2:]] + [f"{k}: {v}" for k, v in ctx.kwargs.items()]
            shown = f"/{ctx.command.qualified_name} " + " ".join(parts)
        else:
            shown = ctx.message.content
        await self._log_command(ctx.author, ctx.command.cog_name or "", ctx.command.qualified_name,
                                shown.strip(), ctx.guild, ctx.channel)

    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction: discord.Interaction, command):
        """Pure slash commands only (hybrid commands are already caught by the listener above)"""
        if isinstance(command, HybridAppCommand):
            return
        binding = getattr(command, "binding", None)
        cog_name = getattr(binding, "qualified_name", "") or ""
        parts = [f"{k}: {v}" for k, v in interaction.namespace]
        shown = f"/{command.qualified_name} " + " ".join(parts)
        await self._log_command(interaction.user, cog_name, command.qualified_name,
                                shown.strip(), interaction.guild, interaction.channel)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        await self.log("guilds", "Bot added to a server", fields=[
            ("Server", f"{guild.name} (`{guild.id}`)", False),
            ("Members", str(guild.member_count), True),
            ("Owner", f"{guild.owner} (`{guild.owner_id}`)", True),
            ("Total servers", str(len(self.bot.guilds)), True),
        ])

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        await self.log("guilds", "Bot removed from a server", fields=[
            ("Server", f"{guild.name} (`{guild.id}`)", False),
            ("Members", str(guild.member_count), True),
            ("Total servers", str(len(self.bot.guilds)), True),
        ])

    @commands.Cog.listener()
    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
        # only real code errors are logged, not user input mistakes
        if not isinstance(error, commands.CommandInvokeError):
            return
        original = error.original
        await self.log("errors", "Command error", fields=[
            ("Command", f"`{ctx.command}`", True),
            ("User", f"{ctx.author} (`{ctx.author.id}`)", True),
            ("Server", f"{ctx.guild.name if ctx.guild else 'DM'}", True),
            ("Error", f"```{type(original).__name__}: {str(original)[:900]}```", False),
        ])


async def setup(bot: commands.Bot):
    await bot.add_cog(OwnerLog(bot))