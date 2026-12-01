"""
WESTMARCH GUARDIAN - Sticky cog  (put this file at:  cogs/sticky.py)

A "sticky message" is a message (for example server rules) that always stays at
the bottom of a channel. Whenever someone sends a message, the bot deletes its old
sticky message and posts it again below the new message.

SLASH COMMANDS  (need Manage Channels)
    /sticky set channel     opens a form: Title + Message (multi-line is supported)
    /sticky remove channel  removes the sticky message from that channel
    /sticky list            shows every sticky message in this server

PREFIX COMMANDS  (need Manage Channels, use your bot prefix)
    sticky set #channel Title | Message text
    sticky set #channel Title            <- first line = title, the lines below = message
    sticky remove #channel
    sticky list

The bot needs these permissions in the channel:
    View Channel, Send Messages, Embed Links

Load it like your other cogs, for example:
    await bot.load_extension("cogs.sticky")
"""

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("WESTGUARDIAN.STICKY")

# The bot waits this many seconds after a message before moving the sticky down.
# While chat is busy this prevents the bot from re-posting on every single message.
STICKY_DELAY = 2.0

# When True, the cog syncs the slash commands with Discord by itself after the bot
# is ready, so /sticky shows up without a separate sync command.
AUTO_SYNC_SLASH_COMMANDS = False


# =========================================================
# EMBED HELPERS
# =========================================================

# Discord allows 2000 characters in one message: "# " + title (max 100) + newline + body.
MAX_TITLE_LENGTH = 100
MAX_BODY_LENGTH = 1800

NO_MENTIONS = discord.AllowedMentions.none()


def build_sticky_content(title, body):
    """Plain message with a big heading, like: # Title  then the text below it."""
    return f"# {title}\n{body}"


def make_embed(title, description, color):
    return discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=discord.utils.utcnow(),
    )


def make_error_embed(title, description):
    return make_embed(f"❌ {title}", description, discord.Color.red())


def make_success_embed(title, description):
    return make_embed(f"✅ {title}", description, discord.Color.green())


# =========================================================
# MODAL (the form that opens for /sticky set)
# =========================================================

class StickyModal(discord.ui.Modal, title="Sticky Message"):
    def __init__(self, cog, channel, current=None):
        super().__init__()
        self.cog = cog
        self.channel = channel

        self.title_field = discord.ui.TextInput(
            label="Title",
            max_length=MAX_TITLE_LENGTH,
            default=current["title"] if current else None,
        )
        self.body_field = discord.ui.TextInput(
            label="Message",
            style=discord.TextStyle.paragraph,
            placeholder="1. First rule\n2. Second rule\n3. Third rule",
            max_length=MAX_BODY_LENGTH,
            default=current["body"] if current else None,
        )
        self.add_item(self.title_field)
        self.add_item(self.body_field)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            await self.cog.set_sticky(
                self.channel,
                self.title_field.value.strip(),
                self.body_field.value.strip(),
            )
        except discord.Forbidden:
            await interaction.followup.send(
                embed=make_error_embed(
                    "Missing Permissions",
                    f"I cannot send messages or embeds in {self.channel.mention}. "
                    "Please give me **View Channel**, **Send Messages** and **Embed Links** there.",
                ),
                ephemeral=True,
            )
            return
        except discord.HTTPException as error:
            log.warning("Could not post sticky in %s: %s", self.channel.id, error)
            await interaction.followup.send(
                embed=make_error_embed("Failed", "Discord could not post the sticky message."),
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            embed=make_success_embed(
                "Sticky Message Set",
                f"The sticky message in {self.channel.mention} is now active. "
                "It will stay at the bottom of the channel.",
            ),
            ephemeral=True,
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.error("Sticky modal error: %r", error, exc_info=error)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(
                    embed=make_error_embed("Something went wrong", "Please try again."),
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    embed=make_error_embed("Something went wrong", "Please try again."),
                    ephemeral=True,
                )
        except discord.HTTPException:
            pass


# =========================================================
# COG
# =========================================================

class Sticky(commands.Cog):
    """Sticky messages that always stay at the bottom of a channel."""

    sticky_group = app_commands.Group(
        name="sticky",
        description="Sticky messages that stay at the bottom of a channel",
        guild_only=True,
    )

    def __init__(self, bot):
        self.bot = bot
        self.cache = {}     # channel_id -> {"guild_id", "title", "body", "message_id"}
        self.waiting = set()  # channel ids that already have a re-post scheduled
        self.locks = {}     # channel_id -> asyncio.Lock
        self.tasks = set()  # running re-post tasks
        self._sync_task = None

    # -----------------------------------------------------
    # Setup / teardown
    # -----------------------------------------------------

    async def cog_load(self):
        db = self.bot.db
        await db.execute("""
            CREATE TABLE IF NOT EXISTS sticky_messages (
                channel_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                message_id INTEGER
            )
        """)

        rows = await db.fetchall(
            "SELECT channel_id, guild_id, title, body, message_id FROM sticky_messages"
        )
        for row in rows:
            self.cache[row["channel_id"]] = {
                "guild_id": row["guild_id"],
                "title": row["title"],
                "body": row["body"],
                "message_id": row["message_id"],
            }
        log.info("Sticky database initialized (%s sticky messages).", len(self.cache))

        if AUTO_SYNC_SLASH_COMMANDS:
            self._sync_task = asyncio.create_task(self._auto_sync())

    async def _auto_sync(self):
        try:
            await self.bot.wait_until_ready()
            synced = await self.bot.tree.sync()
            names = ", ".join(f"/{command.name}" for command in synced) or "none"
            print(f"[STICKY] Slash commands synced ({len(synced)}): {names}")
            log.info("Slash commands synced (%s): %s", len(synced), names)
        except asyncio.CancelledError:
            raise
        except discord.HTTPException as error:
            print(f"[STICKY] Slash sync FAILED: {error.text or error}")
            log.error("Slash command sync failed: %s", error.text or error)
        except Exception:
            log.exception("Slash command sync failed.")

    async def cog_unload(self):
        if self._sync_task is not None:
            self._sync_task.cancel()
        for task in list(self.tasks):
            task.cancel()
        self.tasks.clear()
        self.waiting.clear()

    # -----------------------------------------------------
    # Helpers
    # -----------------------------------------------------

    def _lock(self, channel_id):
        lock = self.locks.get(channel_id)
        if lock is None:
            lock = self.locks[channel_id] = asyncio.Lock()
        return lock

    @staticmethod
    async def _delete_message(channel, message_id):
        if not message_id:
            return
        try:
            await channel.get_partial_message(message_id).delete()
        except discord.HTTPException:
            # Already deleted (NotFound) or no permission: nothing else to do.
            pass

    async def cog_app_command_error(self, interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            embed = make_error_embed(
                "Permission Denied", "You need the **Manage Channels** permission."
            )
        else:
            original = getattr(error, "original", error)
            log.error(
                "Sticky slash command error (/%s): %r",
                getattr(interaction.command, "qualified_name", "?"),
                original,
                exc_info=original,
            )
            embed = make_error_embed("Something went wrong", "The command failed. Please try again.")

        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            pass

    # -----------------------------------------------------
    # Core logic
    # -----------------------------------------------------

    async def set_sticky(self, channel, title, body):
        """Create or replace the sticky message of a channel (posts it immediately)."""
        async with self._lock(channel.id):
            old = self.cache.get(channel.id)
            message = await channel.send(
                content=build_sticky_content(title, body),
                allowed_mentions=NO_MENTIONS,
            )
            if old:
                await self._delete_message(channel, old["message_id"])

            await self.bot.db.execute(
                """
                INSERT INTO sticky_messages (channel_id, guild_id, title, body, message_id)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel_id)
                DO UPDATE SET
                    title=excluded.title,
                    body=excluded.body,
                    message_id=excluded.message_id
                """,
                channel.id,
                channel.guild.id,
                title,
                body,
                message.id,
            )
            self.cache[channel.id] = {
                "guild_id": channel.guild.id,
                "title": title,
                "body": body,
                "message_id": message.id,
            }

    async def remove_sticky(self, channel):
        """Remove the sticky message of a channel. Returns False if it had none."""
        async with self._lock(channel.id):
            data = self.cache.pop(channel.id, None)
            if data is None:
                return False
            await self._delete_message(channel, data["message_id"])
            await self.bot.db.execute(
                "DELETE FROM sticky_messages WHERE channel_id=?", channel.id
            )
            return True

    async def _repost(self, channel_id):
        try:
            await asyncio.sleep(STICKY_DELAY)
            # From here on, new messages may schedule another re-post.
            self.waiting.discard(channel_id)

            async with self._lock(channel_id):
                data = self.cache.get(channel_id)
                if data is None:
                    return

                channel = self.bot.get_channel(channel_id)
                if channel is None:
                    return

                try:
                    message = await channel.send(
                        content=build_sticky_content(data["title"], data["body"]),
                        allowed_mentions=NO_MENTIONS,
                    )
                except discord.HTTPException as error:
                    log.warning("Could not re-post sticky in %s: %s", channel_id, error)
                    return

                await self._delete_message(channel, data["message_id"])
                data["message_id"] = message.id
                await self.bot.db.execute(
                    "UPDATE sticky_messages SET message_id=? WHERE channel_id=?",
                    message.id,
                    channel_id,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Sticky re-post failed in channel %s", channel_id)
        finally:
            self.waiting.discard(channel_id)

    # -----------------------------------------------------
    # Listener
    # -----------------------------------------------------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None:
            return
        if message.channel.id not in self.cache:
            return
        if self.bot.user and message.author.id == self.bot.user.id:
            return
        if message.channel.id in self.waiting:
            return

        self.waiting.add(message.channel.id)
        task = asyncio.create_task(self._repost(message.channel.id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    # =====================================================
    # SLASH: /sticky
    # =====================================================

    @sticky_group.command(name="set", description="Create or replace a sticky message in a channel")
    @app_commands.describe(channel="Channel where the message should always stay at the bottom")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def slash_sticky_set(
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ):
        await interaction.response.send_modal(
            StickyModal(self, channel, self.cache.get(channel.id))
        )

    @sticky_group.command(name="remove", description="Remove the sticky message from a channel")
    @app_commands.describe(channel="Channel to remove the sticky message from")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def slash_sticky_remove(
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ):
        await interaction.response.defer(ephemeral=True)

        data = self.cache.get(channel.id)
        if data is None:
            await interaction.followup.send(
                embed=make_error_embed(
                    "Not Found", f"{channel.mention} does not have a sticky message."
                ),
                ephemeral=True,
            )
            return

        await self.remove_sticky(channel)

        await interaction.followup.send(
            embed=make_success_embed(
                "Sticky Message Removed",
                f"The sticky message in {channel.mention} has been removed.",
            ),
            ephemeral=True,
        )

    @sticky_group.command(name="list", description="List every sticky message in this server")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def slash_sticky_list(self, interaction: discord.Interaction):
        items = [
            (channel_id, data)
            for channel_id, data in self.cache.items()
            if data["guild_id"] == interaction.guild_id
        ]
        if not items:
            await interaction.response.send_message(
                embed=make_error_embed(
                    "No Sticky Messages", "This server does not have any sticky messages."
                ),
                ephemeral=True,
            )
            return

        lines = [f"<#{channel_id}> — **{data['title']}**" for channel_id, data in items]
        await interaction.response.send_message(
            embed=make_embed("📌 Sticky Messages", "\n".join(lines)[:4000], discord.Color.blurple()),
            ephemeral=True,
        )


    # =====================================================
    # PREFIX: sticky
    # =====================================================

    PREFIX_USAGE = (
        "`sticky set #channel Title | Message text`\n"
        "`sticky set #channel Title` (then write the message on the next lines)\n"
        "`sticky remove #channel`\n"
        "`sticky list`\n\n"
        "Slash version: `/sticky set`, `/sticky remove`, `/sticky list`"
    )

    async def cog_command_error(self, ctx, error):
        error = getattr(error, "original", error)
        if isinstance(error, commands.MissingPermissions):
            await ctx.send(
                embed=make_error_embed(
                    "Permission Denied", "You need the **Manage Channels** permission."
                )
            )
        elif isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            await ctx.send(embed=make_error_embed("Invalid Usage", self.PREFIX_USAGE))
        elif isinstance(error, commands.CheckFailure):
            return
        else:
            log.error(
                "Sticky prefix command error (%s): %r",
                getattr(ctx.command, "qualified_name", "?"),
                error,
                exc_info=error,
            )
            await ctx.send(
                embed=make_error_embed("Something went wrong", "The command failed. Please try again.")
            )

    @staticmethod
    def _split_text(text):
        """Splits 'Title | Message' or 'Title<newline>Message' into (title, body)."""
        text = text.strip()
        if "\n" in text:
            title, _, body = text.partition("\n")
        elif "|" in text:
            title, _, body = text.partition("|")
        else:
            return text, ""
        return title.strip(), body.strip()

    @commands.group(name="sticky", invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def sticky_prefix(self, ctx):
        await ctx.send(
            embed=make_embed("📌 Sticky Messages", self.PREFIX_USAGE, discord.Color.blurple())
        )

    @sticky_prefix.command(name="set")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def prefix_sticky_set(self, ctx, channel: discord.TextChannel, *, text: str):
        title, body = self._split_text(text)
        if not title or not body:
            await ctx.send(embed=make_error_embed("Invalid Usage", self.PREFIX_USAGE))
            return
        if len(title) > MAX_TITLE_LENGTH:
            await ctx.send(
                embed=make_error_embed(
                    "Too Long", f"The title must be {MAX_TITLE_LENGTH} characters or fewer."
                )
            )
            return
        if len(body) > MAX_BODY_LENGTH:
            await ctx.send(
                embed=make_error_embed(
                    "Too Long", f"The message must be {MAX_BODY_LENGTH} characters or fewer."
                )
            )
            return

        try:
            await self.set_sticky(channel, title, body)
        except discord.Forbidden:
            await ctx.send(
                embed=make_error_embed(
                    "Missing Permissions",
                    f"I cannot send messages or embeds in {channel.mention}. "
                    "Please give me **View Channel**, **Send Messages** and **Embed Links** there.",
                )
            )
            return
        except discord.HTTPException as error:
            log.warning("Could not post sticky in %s: %s", channel.id, error)
            await ctx.send(embed=make_error_embed("Failed", "Discord could not post the sticky message."))
            return

        await ctx.send(
            embed=make_success_embed(
                "Sticky Message Set",
                f"The sticky message in {channel.mention} is now active. "
                "It will stay at the bottom of the channel.",
            )
        )

    @sticky_prefix.command(name="remove")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def prefix_sticky_remove(self, ctx, channel: discord.TextChannel):
        if not await self.remove_sticky(channel):
            await ctx.send(
                embed=make_error_embed(
                    "Not Found", f"{channel.mention} does not have a sticky message."
                )
            )
            return
        await ctx.send(
            embed=make_success_embed(
                "Sticky Message Removed",
                f"The sticky message in {channel.mention} has been removed.",
            )
        )

    @sticky_prefix.command(name="list")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def prefix_sticky_list(self, ctx):
        lines = [
            f"<#{channel_id}> — **{data['title']}**"
            for channel_id, data in self.cache.items()
            if data["guild_id"] == ctx.guild.id
        ]
        if not lines:
            await ctx.send(
                embed=make_error_embed(
                    "No Sticky Messages", "This server does not have any sticky messages."
                )
            )
            return
        await ctx.send(
            embed=make_embed("📌 Sticky Messages", "\n".join(lines)[:4000], discord.Color.blurple())
        )


    @sticky_prefix.command(name="debug")
    @commands.guild_only()
    @commands.is_owner()
    async def prefix_sticky_debug(self, ctx):
        """Owner only: shows why /sticky is (not) visible in Discord."""
        tree = self.bot.tree

        def names(items):
            return ", ".join(f"/{item.name}" for item in items) or "none"

        lines = [
            f"**In bot code (global):** {names(tree.get_commands())}",
            f"**In bot code (this server):** {names(tree.get_commands(guild=ctx.guild))}",
        ]

        try:
            synced = await tree.sync()
            lines.append(f"**Sync result:** {names(synced)}")
        except discord.HTTPException as error:
            lines.append(f"**Sync FAILED:** {(error.text or str(error))[:800]}")

        try:
            lines.append(f"**Discord has (global):** {names(await tree.fetch_commands())}")
            lines.append(
                f"**Discord has (this server):** "
                f"{names(await tree.fetch_commands(guild=ctx.guild))}"
            )
        except discord.HTTPException as error:
            lines.append(f"**Fetch FAILED:** {(error.text or str(error))[:300]}")

        await ctx.send("\n".join(lines)[:1990])


# =========================================================
# SETUP
# =========================================================

async def setup(bot):
    await bot.add_cog(Sticky(bot))