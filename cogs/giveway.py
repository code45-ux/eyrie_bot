import base64
import io
import logging
import random
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

log = logging.getLogger(__name__)

# =========================================================
# THEME  (plain white, gift emoji only)
# =========================================================

GW_COLOR = discord.Color(0xFFFFFF)

GIFT = "\N{WRAPPED PRESENT}"

# White gift icon, built into this file (no extra file needed).
# Shown big at the top-right of the giveaway embed, and the bot also
# uploads it as an application emoji for the Entry button on startup.
GIFT_PNG_B64 = (
    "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"
    "kGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQC"
    "kGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkGQCkEwAkkwAkkwAsyp8qzRnwgQwOXuAW61TmhN3"
    "A7eUr9MEsNEUGpGZGRGxB7i6fHtg/dKMqsF+A3BTrcMmgP2zVD5fNg8ZVQttUOrnZRGxLzOXHAJM"
    "5qQC/Cuwr0kI0izGUwAXzdMBz7SIGGRmLyK+Cfx7OcF965pmsKHqAV8DPlOGrn0TwKQGV5kBnEs3"
    "IehQQLM29q/18U8jYt+8xNZcHGREDLpPcQXw5jIMGJgENCP6pU6+MyI+V3qsfRPA5IcCSxHxAeDP"
    "m7kAhwPaysDvAzuAC4BzysTf3DRMO+bpbEdEvySBt2bmj4H3AgeUE95nZRJmEbug0xwW5VC3d9HO"
    "dR3v10bozyLinDJMHcz6pb+5TQBNEuhFxF9m5leBtwPPm8eyTPK0TLFHF+VjUZNtNOf5yyX4P1uC"
    "n3kKfuY1aJrhwKXA8zPzWcDLgKcCxwIHL2Cr1AOWpxCUy3SXY/ss3r0ke4Frga/TXer7ZFmstjQv"
    "Y/61Wo75rPWZPSBr1s3MHcCRwFEL2jL1gasjYnmTzneUBHvgAnb/g255701llr+ek7kN/u3T/GX2"
    "5mHVlbZNfVvaLvUtttkbE9uxXOMOj6Zwjhf1/OY8jvMlSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIk"
    "SZIkSZIkSZIkSZIkSZIkSdLm+X90v3oK5qwpRwAAAABJRU5ErkJggg=="
)

MIN_DURATION = 10
MAX_DURATION = 30 * 86400
MAX_WINNERS = 20

UNITS = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
}


# =========================================================
# HELPERS
# =========================================================

def parse_duration(text: str) -> Optional[int]:
    text = text.lower().strip()

    if not re.fullmatch(r"(?:\d+\s*[smhdw]\s*)+", text):
        return None

    total = sum(
        int(amount) * UNITS[unit]
        for amount, unit in re.findall(
            r"(\d+)\s*([smhdw])", text
        )
    )

    if not MIN_DURATION <= total <= MAX_DURATION:
        return None

    return total


def jump_url(guild_id, channel_id, message_id):
    return (
        f"https://discord.com/channels/"
        f"{guild_id}/{channel_id}/{message_id}"
    )


def gift_bytes() -> bytes:
    return base64.b64decode(GIFT_PNG_B64)


def with_gift(embed):
    """Shows the big white gift icon (attached as gift.png) on an embed."""
    embed.set_thumbnail(url="attachment://gift.png")
    return embed


def gift_file():
    """A fresh File object for the white gift icon."""
    return discord.File(io.BytesIO(gift_bytes()), filename="gift.png")


def gift_kwargs():
    return {"file": gift_file()}


def error_embed(title, description):
    return discord.Embed(
        description=f"**{title}**\n{description}",
        color=GW_COLOR,
    )


def success_embed(title, description):
    return discord.Embed(
        description=f"**{title}**\n{description}",
        color=GW_COLOR,
    )


# =========================================================
# GIVEAWAY EMBEDS
# =========================================================

def running_embed(
    guild,
    prize,
    winners,
    host_id,
    end_time,
    entries,
    role_id=0,
    note="",
):
    end_ts = int(end_time)

    description = (
        f"**Ends:** <t:{end_ts}:R> (<t:{end_ts}:f>)\n"
        f"**Hosted by:** <@{host_id}>\n"
        f"**Winners:** {winners}\n"
        f"**Participants:** {entries}"
    )

    if role_id:
        description += f"\n**Requirement:** <@&{role_id}>"

    if note:
        description += f"\n\n{note}"

    embed = discord.Embed(
        title=prize,
        description=description,
        color=GW_COLOR,
    )

    return with_gift(embed)


def ended_embed(
    guild,
    prize,
    host_id,
    winners,
    entries,
    rerolled=False,
):
    if winners:
        winner_text = "\n".join(
            member.mention
            for member in winners
        )
    else:
        winner_text = (
            "No valid entries. A winner could not be picked."
        )

    embed = discord.Embed(
        title=prize,
        description=(
            f"**{'Winner' if len(winners) == 1 else 'Winners'}**\n"
            f"{winner_text}\n\n"
            f"**Participants:** {entries}\n"
            f"**Hosted by:** <@{host_id}>"
        ),
        color=GW_COLOR,
    )

    return with_gift(embed)


def ended_view():
    view = discord.ui.View(timeout=None)

    view.add_item(
        discord.ui.Button(
            label="Giveaway Ended",
            style=discord.ButtonStyle.secondary,
            disabled=True,
        )
    )

    return view


def jump_view(url):
    view = discord.ui.View(timeout=None)

    view.add_item(
        discord.ui.Button(
            label="Jump to Giveaway",
            style=discord.ButtonStyle.link,
            url=url,
        )
    )

    return view


async def count_entries(bot, message_id):
    row = await bot.db.fetchone(
        """
        SELECT COUNT(*) AS c
        FROM giveaway_entries
        WHERE message_id=?
        """,
        message_id,
    )

    return row["c"] if row else 0


# =========================================================
# PERSISTENT GIVEAWAY BUTTON
# =========================================================

class GiveawayView(discord.ui.View):

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label="Entry",
        emoji=GIFT,
        style=discord.ButtonStyle.secondary,
        custom_id="westguardian:giveaway:enter",
    )
    async def enter(self, interaction, button):

        row = await self.bot.db.fetchone(
            "SELECT * FROM giveaways WHERE message_id=?",
            interaction.message.id,
        )

        if (
            not row
            or row["ended"]
            or time.time() >= row["end_time"]
        ):
            return await interaction.response.send_message(
                embed=error_embed(
                    "Giveaway ended",
                    "This giveaway is no longer accepting entries.",
                ),
                ephemeral=True,
            )

        role_id = row["required_role_id"]

        if role_id and not any(
            role.id == role_id
            for role in interaction.user.roles
        ):
            return await interaction.response.send_message(
                embed=error_embed(
                    "Requirement not met",
                    f"You need the <@&{role_id}> role to enter.",
                ),
                ephemeral=True,
            )

        existing = await self.bot.db.fetchone(
            """
            SELECT user_id FROM giveaway_entries
            WHERE message_id=? AND user_id=?
            """,
            interaction.message.id,
            interaction.user.id,
        )

        if existing:
            await self.bot.db.execute(
                """
                DELETE FROM giveaway_entries
                WHERE message_id=? AND user_id=?
                """,
                interaction.message.id,
                interaction.user.id,
            )

            reply = success_embed(
                "Entry removed",
                "You left the giveaway. Click Entry again to re-enter.",
            )

        else:
            await self.bot.db.execute(
                """
                INSERT OR IGNORE INTO giveaway_entries
                (message_id, user_id)
                VALUES (?,?)
                """,
                interaction.message.id,
                interaction.user.id,
            )

            reply = success_embed(
                "You're in!",
                f"Your entry for **{row['prize']}** has been counted.\n"
                "Good luck!",
            )

        await interaction.response.send_message(
            embed=reply,
            ephemeral=True,
        )

        try:
            entries = await count_entries(
                self.bot,
                interaction.message.id,
            )

            await interaction.message.edit(
                embed=running_embed(
                    interaction.guild,
                    row["prize"],
                    row["winners"],
                    row["host_id"],
                    row["end_time"],
                    entries,
                    row["required_role_id"],
                    row["note"],
                )
            )

        except discord.HTTPException:
            log.exception(
                "Could not update giveaway participant count."
            )


# =========================================================
# CREATE FLAGS
# =========================================================

class CreateFlags(
    commands.FlagConverter,
    case_insensitive=True,
):

    prize: str = commands.flag(
        description="What are you giving away?",
    )

    duration: str = commands.flag(
        description="Duration: 30m, 2h, 1d, 1d12h",
    )

    winners: int = commands.flag(
        default=1,
        description="Number of winners (1-20)",
    )

    channel: Optional[discord.TextChannel] = commands.flag(
        default=None,
        description="Giveaway channel",
    )

    role: Optional[discord.Role] = commands.flag(
        default=None,
        description="Required role",
    )

    note: Optional[str] = commands.flag(
        default=None,
        description="Extra giveaway text",
    )


# =========================================================
# GIVEAWAY COG
# =========================================================

class Giveaway(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        self.view = GiveawayView(bot)

    async def cog_load(self):

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS giveaways (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                host_id INTEGER NOT NULL,
                prize TEXT NOT NULL,
                winners INTEGER NOT NULL,
                end_time REAL NOT NULL,
                ended INTEGER NOT NULL DEFAULT 0,
                winner_ids TEXT NOT NULL DEFAULT '',
                required_role_id INTEGER NOT NULL DEFAULT 0,
                note TEXT NOT NULL DEFAULT ''
            )
        """)

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id)
            )
        """)

        for column, ddl in (
            ("required_role_id", "INTEGER NOT NULL DEFAULT 0"),
            ("note", "TEXT NOT NULL DEFAULT ''"),
        ):
            try:
                await self.bot.db.execute(
                    f"ALTER TABLE giveaways ADD COLUMN {column} {ddl}"
                )
            except Exception:
                pass

        await self.setup_button_emoji()

        self.bot.add_view(self.view)

        if not self.watcher.is_running():
            self.watcher.start()

    async def cog_unload(self):
        self.watcher.cancel()

    async def setup_button_emoji(self):
        """Uses a white gift emoji on the Entry button (falls back to the normal one)."""
        try:
            emojis = await self.bot.fetch_application_emojis()
            emoji = discord.utils.get(emojis, name="gift_white")

            if emoji is None:
                emoji = await self.bot.create_application_emoji(
                    name="gift_white",
                    image=gift_bytes(),
                )

            self.view.enter.emoji = discord.PartialEmoji(
                name=emoji.name,
                id=emoji.id,
                animated=emoji.animated,
            )

        except Exception as error:
            log.warning(
                "Could not set the white gift button emoji (needs discord.py 2.5+): %r",
                error,
            )

    # =====================================================
    # BACKGROUND WATCHER
    # =====================================================

    @tasks.loop(seconds=10)
    async def watcher(self):

        rows = await self.bot.db.fetchall(
            """
            SELECT message_id FROM giveaways
            WHERE ended=0 AND end_time<=?
            """,
            time.time(),
        )

        for row in rows:
            try:
                await self.finish(row["message_id"])
            except Exception:
                log.exception(
                    "Failed to finish giveaway %s",
                    row["message_id"],
                )

    @watcher.before_loop
    async def before_watcher(self):
        await self.bot.wait_until_ready()

    # =====================================================
    # FINISH / REROLL
    # =====================================================

    async def finish(self, message_id, reroll=False):

        row = await self.bot.db.fetchone(
            "SELECT * FROM giveaways WHERE message_id=?",
            message_id,
        )

        if not row:
            return None

        if row["ended"] and not reroll:
            return None

        guild = self.bot.get_guild(row["guild_id"])

        if guild is None:
            await self.bot.db.execute(
                "UPDATE giveaways SET ended=1 WHERE message_id=?",
                message_id,
            )
            return []

        previous = [
            int(value)
            for value in (row["winner_ids"] or "").split(",")
            if value
        ]

        entries = await self.bot.db.fetchall(
            """
            SELECT user_id FROM giveaway_entries
            WHERE message_id=?
            """,
            message_id,
        )

        required_role = row["required_role_id"]
        pool = []

        for entry in entries:

            user_id = entry["user_id"]

            if reroll and user_id in previous:
                continue

            member = guild.get_member(user_id)

            if member is None:
                try:
                    member = await guild.fetch_member(user_id)
                except discord.HTTPException:
                    continue

            if member.bot:
                continue

            if required_role and not any(
                role.id == required_role
                for role in member.roles
            ):
                continue

            pool.append(member)

        winners = random.sample(
            pool,
            min(row["winners"], len(pool)),
        )

        if reroll and not winners:
            return []

        stored = (
            previous if reroll else []
        ) + [
            member.id for member in winners
        ]

        await self.bot.db.execute(
            """
            UPDATE giveaways
            SET ended=1, winner_ids=?
            WHERE message_id=?
            """,
            ",".join(str(user_id) for user_id in stored),
            message_id,
        )

        channel = guild.get_channel_or_thread(
            row["channel_id"]
        )

        if channel is None:
            return winners

        total_entries = len(entries)

        try:
            message = await channel.fetch_message(message_id)

            await message.edit(
                embed=ended_embed(
                    guild,
                    row["prize"],
                    row["host_id"],
                    winners,
                    total_entries,
                    rerolled=reroll,
                ),
                view=ended_view(),
                attachments=[gift_file()],
            )

        except discord.HTTPException:
            log.exception(
                "Could not edit ended giveaway message %s",
                message_id,
            )

        url = jump_url(
            guild.id,
            channel.id,
            message_id,
        )

        try:
            if winners:

                mentions = ", ".join(
                    member.mention
                    for member in winners
                )

                heading = (
                    "New winner"
                    if reroll
                    else "Congratulations"
                )

                await channel.send(
                    f"{heading} {mentions}! "
                    f"You won **{row['prize']}**!",
                    view=jump_view(url),
                )

            else:
                await channel.send(
                    f"No valid entries for **{row['prize']}**. "
                    "A winner could not be picked.",
                    view=jump_view(url),
                )

        except discord.HTTPException:
            log.exception("Could not announce giveaway result.")

        for member in winners:
            try:
                await member.send(
                    embed=success_embed(
                        "You won a giveaway!",
                        f"You won **{row['prize']}** in **{guild.name}**.\n"
                        f"Contact <@{row['host_id']}> to claim it.",
                    ),
                    view=jump_view(url),
                )
            except discord.HTTPException:
                pass

        return winners

    # =====================================================
    # RESOLVE HELPER
    # =====================================================

    async def resolve(self, ctx, message_id, ended):

        if message_id:
            try:
                mid = int(message_id)
            except ValueError:
                await ctx.send(
                    embed=error_embed(
                        "Invalid message ID",
                        "Pick a giveaway or provide its message ID.",
                    ),
                    ephemeral=True,
                )
                return None

            row = await self.bot.db.fetchone(
                """
                SELECT * FROM giveaways
                WHERE message_id=? AND guild_id=?
                """,
                mid,
                ctx.guild.id,
            )

        else:
            row = await self.bot.db.fetchone(
                """
                SELECT * FROM giveaways
                WHERE guild_id=? AND ended=?
                ORDER BY message_id DESC
                LIMIT 1
                """,
                ctx.guild.id,
                1 if ended else 0,
            )

        if not row:
            await ctx.send(
                embed=error_embed(
                    "Giveaway not found",
                    "No matching giveaway was found in this server.",
                ),
                ephemeral=True,
            )
            return None

        if bool(row["ended"]) != ended:
            await ctx.send(
                embed=error_embed(
                    "Wrong giveaway state",
                    (
                        "This giveaway has already ended."
                        if not ended
                        else "This giveaway has not ended yet."
                    ),
                ),
                ephemeral=True,
            )
            return None

        return row

    async def giveaway_choices(
        self,
        interaction,
        current,
        ended,
    ):

        if not interaction.guild_id:
            return []

        rows = await self.bot.db.fetchall(
            """
            SELECT message_id, prize FROM giveaways
            WHERE guild_id=? AND ended=?
            ORDER BY message_id DESC
            LIMIT 25
            """,
            interaction.guild_id,
            ended,
        )

        current = current.lower()
        choices = []

        for row in rows:

            label = (
                f"{row['prize'][:70]} • {row['message_id']}"
            )

            if current in label.lower():
                choices.append(
                    app_commands.Choice(
                        name=label[:100],
                        value=str(row["message_id"]),
                    )
                )

        return choices[:25]

    # =====================================================
    # COMMANDS
    # =====================================================

    @commands.hybrid_group(
        name="giveaway",
        aliases=["gw"],
        invoke_without_command=True,
        description="Create and manage giveaways.",
    )
    @commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def giveaway(self, ctx):

        embed = discord.Embed(
            title="Giveaway Commands",
            description=(
                "`/giveaway create`\n"
                "Start a giveaway.\n\n"

                "`/giveaway end`\n"
                "End a giveaway right now.\n\n"

                "`/giveaway reroll`\n"
                "Pick new winner(s).\n\n"

                "`/giveaway cancel`\n"
                "Cancel a running giveaway.\n\n"

                "`/giveaway list`\n"
                "Show running giveaways.\n\n"

                "**Time format:** `30s` `10m` `2h` `1d` `1w`\n"
                "**Mixed format:** `1d12h`\n\n"

                "**Prefix example:**\n"
                "`giveaway create prize: Nitro duration: 1h winners: 1`"
            ),
            color=GW_COLOR,
        )

        await ctx.send(embed=with_gift(embed), **gift_kwargs())

    # =====================================================
    # CREATE
    # =====================================================

    @giveaway.command(
        name="create",
        aliases=["start"],
        description="Start a new giveaway.",
    )
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def giveaway_create(self, ctx, *, options: CreateFlags):

        await ctx.defer(ephemeral=True)

        seconds = parse_duration(options.duration)

        if seconds is None:
            return await ctx.send(
                embed=error_embed(
                    "Invalid duration",
                    "Use a time between 10 seconds and 30 days.\n"
                    "Examples: `30m`, `2h`, `1d`, `1d12h`.",
                ),
                ephemeral=True,
            )

        if not 1 <= options.winners <= MAX_WINNERS:
            return await ctx.send(
                embed=error_embed(
                    "Invalid winner count",
                    f"Winners must be between 1 and {MAX_WINNERS}.",
                ),
                ephemeral=True,
            )

        target = options.channel or ctx.channel

        if not isinstance(
            target,
            (discord.TextChannel, discord.Thread),
        ):
            return await ctx.send(
                embed=error_embed(
                    "Invalid channel",
                    "Pick a text channel for the giveaway.",
                ),
                ephemeral=True,
            )

        permissions = target.permissions_for(ctx.guild.me)

        if not (
            permissions.view_channel
            and permissions.send_messages
            and permissions.embed_links
        ):
            return await ctx.send(
                embed=error_embed(
                    "Missing permissions",
                    f"I need **View Channel**, **Send Messages** "
                    f"and **Embed Links** in {target.mention}.",
                ),
                ephemeral=True,
            )

        prize = options.prize.strip()[:200]
        note = (options.note or "").strip()[:300]
        role_id = options.role.id if options.role else 0

        end_time = time.time() + seconds

        try:
            message = await target.send(
                embed=running_embed(
                    ctx.guild,
                    prize,
                    options.winners,
                    ctx.author.id,
                    end_time,
                    0,
                    role_id,
                    note,
                ),
                view=self.view,
                **gift_kwargs(),
            )

        except discord.HTTPException:
            return await ctx.send(
                embed=error_embed(
                    "Could not post giveaway",
                    f"Discord refused the message in {target.mention}.",
                ),
                ephemeral=True,
            )

        await self.bot.db.execute(
            """
            INSERT INTO giveaways
            (
                message_id, guild_id, channel_id, host_id, prize,
                winners, end_time, ended, winner_ids,
                required_role_id, note
            )
            VALUES (?,?,?,?,?,?,?,0,'',?,?)
            """,
            message.id,
            ctx.guild.id,
            target.id,
            ctx.author.id,
            prize,
            options.winners,
            end_time,
            role_id,
            note,
        )

        url = jump_url(
            ctx.guild.id,
            target.id,
            message.id,
        )

        if not ctx.interaction and target.id == ctx.channel.id:
            try:
                await ctx.message.delete()
                return
            except discord.HTTPException:
                pass

        await ctx.send(
            embed=success_embed(
                "Giveaway started",
                f"Your giveaway for **{prize}** is live in "
                f"{target.mention}.\n"
                f"It ends <t:{int(end_time)}:R>.",
            ),
            view=jump_view(url),
            ephemeral=True,
        )

    # =====================================================
    # END
    # =====================================================

    @giveaway.command(
        name="end",
        description="End a running giveaway right now.",
    )
    @app_commands.describe(
        message_id="Pick the giveaway to end"
    )
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def giveaway_end(
        self,
        ctx,
        message_id: Optional[str] = None,
    ):

        row = await self.resolve(
            ctx,
            message_id,
            ended=False,
        )

        if not row:
            return

        await self.finish(row["message_id"])

        await ctx.send(
            embed=success_embed(
                "Giveaway ended",
                f"**{row['prize']}** has been ended and the winner(s) picked.",
            ),
            ephemeral=True,
        )

    @giveaway_end.autocomplete("message_id")
    async def end_autocomplete(self, interaction, current: str):
        return await self.giveaway_choices(
            interaction,
            current,
            0,
        )

    # =====================================================
    # REROLL
    # =====================================================

    @giveaway.command(
        name="reroll",
        description="Pick new winner(s) for an ended giveaway.",
    )
    @app_commands.describe(
        message_id="Pick the giveaway to reroll"
    )
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def giveaway_reroll(
        self,
        ctx,
        message_id: Optional[str] = None,
    ):

        row = await self.resolve(
            ctx,
            message_id,
            ended=True,
        )

        if not row:
            return

        winners = await self.finish(
            row["message_id"],
            reroll=True,
        )

        if not winners:
            return await ctx.send(
                embed=error_embed(
                    "No other entries",
                    "There are no other valid entries to pick from.",
                ),
                ephemeral=True,
            )

        await ctx.send(
            embed=success_embed(
                "Giveaway rerolled",
                f"New winner(s) were picked for **{row['prize']}**.",
            ),
            ephemeral=True,
        )

    @giveaway_reroll.autocomplete("message_id")
    async def reroll_autocomplete(self, interaction, current: str):
        return await self.giveaway_choices(
            interaction,
            current,
            1,
        )

    # =====================================================
    # CANCEL
    # =====================================================

    @giveaway.command(
        name="cancel",
        description="Cancel and delete a running giveaway.",
    )
    @app_commands.describe(
        message_id="Pick the giveaway to cancel"
    )
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def giveaway_cancel(
        self,
        ctx,
        message_id: Optional[str] = None,
    ):

        row = await self.resolve(
            ctx,
            message_id,
            ended=False,
        )

        if not row:
            return

        await self.bot.db.execute(
            "DELETE FROM giveaway_entries WHERE message_id=?",
            row["message_id"],
        )

        await self.bot.db.execute(
            "DELETE FROM giveaways WHERE message_id=?",
            row["message_id"],
        )

        channel = ctx.guild.get_channel_or_thread(
            row["channel_id"]
        )

        if channel:
            try:
                message = await channel.fetch_message(
                    row["message_id"]
                )
                await message.delete()
            except discord.HTTPException:
                pass

        await ctx.send(
            embed=success_embed(
                "Giveaway cancelled",
                f"**{row['prize']}** was cancelled and its entries were removed.",
            ),
            ephemeral=True,
        )

    @giveaway_cancel.autocomplete("message_id")
    async def cancel_autocomplete(self, interaction, current: str):
        return await self.giveaway_choices(
            interaction,
            current,
            0,
        )

    # =====================================================
    # LIST
    # =====================================================

    @giveaway.command(
        name="list",
        description="Show running giveaways in this server.",
    )
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def giveaway_list(self, ctx):

        rows = await self.bot.db.fetchall(
            """
            SELECT * FROM giveaways
            WHERE guild_id=? AND ended=0
            ORDER BY end_time ASC
            LIMIT 10
            """,
            ctx.guild.id,
        )

        embed = with_gift(
            discord.Embed(
                title="Running Giveaways",
                color=GW_COLOR,
            )
        )

        if not rows:
            embed.description = (
                "There are no running giveaways right now."
            )

            return await ctx.send(
                embed=embed,
                ephemeral=True,
                **gift_kwargs(),
            )

        lines = []

        for row in rows:

            entries = await count_entries(
                self.bot,
                row["message_id"],
            )

            url = jump_url(
                ctx.guild.id,
                row["channel_id"],
                row["message_id"],
            )

            lines.append(
                f"**[{row['prize']}]({url})**\n"
                f"Ends <t:{int(row['end_time'])}:R> • "
                f"`{row['winners']}` winner(s) • "
                f"`{entries}` participants"
            )

        embed.description = "\n\n".join(lines)

        await ctx.send(
            embed=embed,
            ephemeral=True,
            **gift_kwargs(),
        )

    # =====================================================
    # SLASH COMMAND SYNC
    # =====================================================

    @commands.command(
        name="gwsync",
        hidden=True,
    )
    @commands.is_owner()
    async def gwsync(self, ctx):

        try:
            synced = await self.bot.tree.sync()

        except discord.HTTPException as error:
            return await ctx.send(
                embed=error_embed(
                    "Sync failed",
                    f"`{error}`",
                )
            )

        await ctx.send(
            embed=success_embed(
                "Slash commands synced",
                f"`{len(synced)}` command(s) were registered.\n"
                "If they do not show up, restart your Discord client.",
            )
        )


# =========================================================
# EXTENSION SETUP
# =========================================================

async def setup(bot):
    await bot.add_cog(Giveaway(bot))