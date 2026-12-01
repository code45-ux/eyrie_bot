import sqlite3
from pathlib import Path

import discord
from discord.ext import commands
from discord import app_commands


# =========================================================
# WESTMARCH GUARDIAN - MENTION AUTORESPONDER
# discord.py 2.x
# Database: SQLite
# =========================================================

DB_DIR = Path("data")
DB_FILE = DB_DIR / "autoresponder.sqlite3"

BRAND = "Eyrie Bot"


class MentionAutoresponder(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

        DB_DIR.mkdir(parents=True, exist_ok=True)

        self.db = sqlite3.connect(DB_FILE)
        self.db.execute("PRAGMA journal_mode=WAL")

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS autoresponders (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                response TEXT NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
        """)

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS autoresponder_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1
            )
        """)

        self.db.commit()

    # =====================================================
    # EMBED / RESPONSE HELPERS
    # =====================================================

    def make_embed(self, title, description=None, color=None):
        embed = discord.Embed(
            title=title,
            description=description,
            color=color or discord.Color.blurple(),
            timestamp=discord.utils.utcnow()
        )

        embed.set_footer(
            text=f"{BRAND} • Mention Autoresponder"
        )

        return embed

    async def send(self, ctx, content=None, embed=None):
        kwargs = {
            "allowed_mentions": discord.AllowedMentions.none()
        }

        if content is not None:
            kwargs["content"] = content

        if embed is not None:
            kwargs["embed"] = embed

        if ctx.interaction:
            kwargs["ephemeral"] = True

        await ctx.send(**kwargs)

    def is_enabled(self, guild_id):
        row = self.db.execute("""
            SELECT enabled
            FROM autoresponder_settings
            WHERE guild_id = ?
        """, (guild_id,)).fetchone()

        # Enabled by default
        return row is None or bool(row[0])

    # =====================================================
    # MAIN COMMAND GROUP
    # =====================================================

    @commands.hybrid_group(
        name="autoresponder",
        description="Manage mention autoresponder",
        invoke_without_command=True
    )
    @commands.guild_only()
    async def autoresponder(self, ctx):

        embed = self.make_embed(
            "⚙️ Mention Autoresponder",
            "Manage your server's automatic mention replies.",
            discord.Color.blurple()
        )

        embed.add_field(
            name="📝 Create",
            value="`/autoresponder create`",
            inline=True
        )

        embed.add_field(
            name="✏️ Edit",
            value="`/autoresponder edit`",
            inline=True
        )

        embed.add_field(
            name="🗑️ Delete",
            value="`/autoresponder delete`",
            inline=True
        )

        embed.add_field(
            name="📋 List",
            value="`/autoresponder list`",
            inline=True
        )

        embed.add_field(
            name="🟢 Enable",
            value="`/autoresponder enable`",
            inline=True
        )

        embed.add_field(
            name="🔴 Disable",
            value="`/autoresponder disable`",
            inline=True
        )

        await self.send(ctx, embed=embed)

    # =====================================================
    # CREATE
    # =====================================================

    @autoresponder.command(
        name="create",
        description="Create a member mention autoresponder"
    )
    @app_commands.describe(
        member="Member who will trigger the automatic reply",
        response="Message the bot should send"
    )
    @commands.has_permissions(manage_guild=True)
    async def create(
        self,
        ctx,
        member: discord.Member,
        *,
        response: str
    ):

        response = response.strip()

        if member.bot:
            embed = self.make_embed(
                "❌ Invalid Member",
                "You cannot create an autoresponder for a bot.",
                discord.Color.red()
            )
            return await self.send(ctx, embed=embed)

        if not response:
            embed = self.make_embed(
                "❌ Empty Response",
                "Please provide a valid response message.",
                discord.Color.red()
            )
            return await self.send(ctx, embed=embed)

        if len(response) > 1800:
            embed = self.make_embed(
                "❌ Response Too Long",
                "Your response must be 1800 characters or fewer.",
                discord.Color.red()
            )
            return await self.send(ctx, embed=embed)

        self.db.execute("""
            INSERT INTO autoresponders (
                guild_id, user_id, response
            )
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, user_id)
            DO UPDATE SET response = excluded.response
        """, (
            ctx.guild.id,
            member.id,
            response
        ))

        self.db.commit()

        embed = self.make_embed(
            "✅ Autoresponder Successfully Created",
            "The mention autoresponder has been saved successfully.",
            discord.Color.green()
        )

        embed.add_field(
            name="👤 Target Member",
            value=member.mention,
            inline=True
        )

        embed.add_field(
            name="📡 Status",
            value="🟢 Active",
            inline=True
        )

        embed.add_field(
            name="💬 Automatic Response",
            value=response[:1021] + ("..." if len(response) > 1021 else ""),
            inline=False
        )

        embed.add_field(
            name="💡 Trigger",
            value=f"When someone mentions {member.mention}, I will automatically reply.",
            inline=False
        )

        await self.send(ctx, embed=embed)

    # =====================================================
    # EDIT
    # =====================================================

    @autoresponder.command(
        name="edit",
        description="Edit an existing autoresponder"
    )
    @app_commands.describe(
        member="Member whose autoresponder you want to edit",
        response="New automatic response"
    )
    @commands.has_permissions(manage_guild=True)
    async def edit(
        self,
        ctx,
        member: discord.Member,
        *,
        response: str
    ):

        response = response.strip()

        if not response or len(response) > 1800:
            return await self.send(
                ctx,
                embed=self.make_embed(
                    "❌ Invalid Response",
                    "Response must contain 1–1800 characters.",
                    discord.Color.red()
                )
            )

        cursor = self.db.execute("""
            UPDATE autoresponders
            SET response = ?
            WHERE guild_id = ? AND user_id = ?
        """, (
            response,
            ctx.guild.id,
            member.id
        ))

        self.db.commit()

        if cursor.rowcount == 0:
            return await self.send(
                ctx,
                embed=self.make_embed(
                    "❌ Not Found",
                    "No autoresponder exists for this member.",
                    discord.Color.red()
                )
            )

        embed = self.make_embed(
            "✅ Autoresponder Updated",
            f"The automatic response for {member.mention} has been updated.",
            discord.Color.green()
        )

        embed.add_field(
            name="💬 New Response",
            value=response[:1021] + ("..." if len(response) > 1021 else ""),
            inline=False
        )

        await self.send(ctx, embed=embed)

    # =====================================================
    # DELETE
    # =====================================================

    @autoresponder.command(
        name="delete",
        description="Delete a member autoresponder"
    )
    @app_commands.describe(
        member="Member whose autoresponder you want to delete"
    )
    @commands.has_permissions(manage_guild=True)
    async def delete(self, ctx, member: discord.Member):

        cursor = self.db.execute("""
            DELETE FROM autoresponders
            WHERE guild_id = ? AND user_id = ?
        """, (
            ctx.guild.id,
            member.id
        ))

        self.db.commit()

        if cursor.rowcount == 0:
            return await self.send(
                ctx,
                embed=self.make_embed(
                    "❌ Autoresponder Not Found",
                    "This member does not have an autoresponder.",
                    discord.Color.red()
                )
            )

        embed = self.make_embed(
            "🗑️ Autoresponder Deleted",
            f"The autoresponder for {member.mention} has been removed.",
            discord.Color.red()
        )

        await self.send(ctx, embed=embed)

    # =====================================================
    # LIST
    # =====================================================

    @autoresponder.command(
        name="list",
        description="View all configured autoresponders"
    )
    @commands.has_permissions(manage_guild=True)
    async def list(self, ctx):

        rows = self.db.execute("""
            SELECT user_id, response
            FROM autoresponders
            WHERE guild_id = ?
            ORDER BY user_id
        """, (ctx.guild.id,)).fetchall()

        if not rows:
            return await self.send(
                ctx,
                embed=self.make_embed(
                    "📋 No Autoresponders Found",
                    "This server has no configured mention autoresponders.",
                    discord.Color.orange()
                )
            )

        embed = self.make_embed(
            "📋 Server Mention Autoresponders",
            f"Total configured: **{len(rows)}**",
            discord.Color.blurple()
        )

        for user_id, response in rows[:10]:

            member = ctx.guild.get_member(user_id)

            member_name = (
                member.mention
                if member
                else f"Unknown Member ({user_id})"
            )

            embed.add_field(
                name=f"👤 {member_name}",
                value=response[:397] + ("..." if len(response) > 397 else ""),
                inline=False
            )

        if len(rows) > 10:
            embed.add_field(
                name="📌 More Entries",
                value=f"{len(rows) - 10} additional entries are not displayed.",
                inline=False
            )

        embed.add_field(
            name="⚙️ System Status",
            value="🟢 Enabled" if self.is_enabled(ctx.guild.id) else "🔴 Disabled",
            inline=False
        )

        await self.send(ctx, embed=embed)

    # =====================================================
    # ENABLE
    # =====================================================

    @autoresponder.command(
        name="enable",
        description="Enable mention autoresponder"
    )
    @commands.has_permissions(manage_guild=True)
    async def enable(self, ctx):

        self.db.execute("""
            INSERT INTO autoresponder_settings (guild_id, enabled)
            VALUES (?, 1)
            ON CONFLICT(guild_id)
            DO UPDATE SET enabled = 1
        """, (ctx.guild.id,))

        self.db.commit()

        embed = self.make_embed(
            "🟢 Autoresponder Enabled",
            "Mention autoresponder is now active in this server.",
            discord.Color.green()
        )

        await self.send(ctx, embed=embed)

    # =====================================================
    # DISABLE
    # =====================================================

    @autoresponder.command(
        name="disable",
        description="Disable mention autoresponder"
    )
    @commands.has_permissions(manage_guild=True)
    async def disable(self, ctx):

        self.db.execute("""
            INSERT INTO autoresponder_settings (guild_id, enabled)
            VALUES (?, 0)
            ON CONFLICT(guild_id)
            DO UPDATE SET enabled = 0
        """, (ctx.guild.id,))

        self.db.commit()

        embed = self.make_embed(
            "🔴 Autoresponder Disabled",
            "Mention autoresponder has been disabled in this server.",
            discord.Color.red()
        )

        await self.send(ctx, embed=embed)

    # =====================================================
    # MENTION DETECTION (direct @mentions only, NOT replies)
    # =====================================================

    @commands.Cog.listener()
    async def on_message(self, message):

        if message.author.bot:
            return

        if not message.guild:
            return

        # Ignore bot commands
        context = await self.bot.get_context(message)

        if context.valid:
            return

        # Check server settings
        if not self.is_enabled(message.guild.id):
            return

        # Only count users whose @mention is actually typed in the message text.
        # A reply with the ping ON adds the replied author to message.mentions,
        # but NOT to raw_mentions, so replies are ignored here.
        typed_ids = set(message.raw_mentions)

        targets = [m for m in message.mentions if m.id in typed_ids]

        if not targets:
            return

        for member in targets:

            row = self.db.execute("""
                SELECT response
                FROM autoresponders
                WHERE guild_id = ? AND user_id = ?
            """, (
                message.guild.id,
                member.id
            )).fetchone()

            if row is None:
                continue

            response = row[0]

            # Dynamic placeholders
            response = (
                response
                .replace("{mention}", message.author.mention)
                .replace("{user}", message.author.display_name)
                .replace("{server}", message.guild.name)
                .replace("{target}", member.display_name)
            )

            await message.channel.send(
                response,
                allowed_mentions=discord.AllowedMentions(
                    users=True,
                    roles=False,
                    everyone=False,
                    replied_user=False
                )
            )

            # Only one autoresponder per message
            break

    # =====================================================
    # CLEANUP
    # =====================================================

    def cog_unload(self):
        self.db.close()


# =========================================================
# EXTENSION SETUP
# =========================================================

async def setup(bot):
    await bot.add_cog(MentionAutoresponder(bot))