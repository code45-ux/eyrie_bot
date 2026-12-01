from typing import Optional

import discord
from discord.ext import commands

from core import embeds


class LogSetup(commands.Cog):
    emoji = "📜"
    desc = "Set up the server log channel"

    def __init__(self, bot):
        self.bot = bot

    def panel(self, ctx):
        p = ctx.clean_prefix
        lines = [
            f"`{p}setlog channel [#channel]`",
            f"`{p}setlog create [name]`",
            f"`{p}setlog show`",
            f"`{p}setlog off`",
        ]
        e = discord.Embed(
            title="📜 Log Setup",
            description="\n".join(lines),
            color=0x5865F2,
        )
        e.set_footer(text="[] = optional")
        return e

    async def make_channel(self, ctx, name):
        overwrites = {
            ctx.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            ctx.guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, embed_links=True
            ),
        }
        return await ctx.guild.create_text_channel(
            name,
            overwrites=overwrites,
            topic="WESTMARCH GUARDIAN logs",
            reason=f"Log channel created by {ctx.author}",
        )

    async def activate(self, ctx, channel, created=False):
        await self.bot.cfg.set(ctx.guild.id, "modlog", channel.id)
        if created:
            msg = f"Created {channel.mention} and set it as the log channel."
        else:
            msg = f"Logs will now be sent to {channel.mention}."
        await embeds.ok(ctx, msg)
        await channel.send(embed=discord.Embed(
            title="📜 Log channel set",
            description="All logs will appear here.",
            color=0x2ECC71,
        ))

    # Base command: wrong / missing subcommand shows the list
    @commands.hybrid_group(name="setlog", aliases=["setlogchannel"], invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    async def setlog(self, ctx):
        """Set up the log channel"""
        await ctx.send(embed=self.panel(ctx))

    @setlog.command(name="channel")
    @commands.has_permissions(manage_guild=True)
    async def setlog_channel(self, ctx, channel: Optional[discord.TextChannel] = None):
        """Use an existing channel for logs (empty = this channel)"""
        channel = channel or ctx.channel
        await self.activate(ctx, channel)

    @setlog.command(name="create")
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(manage_channels=True)
    async def setlog_create(self, ctx, *, name: str = "westmarch-logs"):
        """Create a private log channel automatically"""
        channel = await self.make_channel(ctx, name[:90])
        await self.activate(ctx, channel, created=True)

    @setlog.command(name="show")
    @commands.has_permissions(manage_guild=True)
    async def setlog_show(self, ctx):
        """Show the current log channel"""
        cid = self.bot.cfg.get(ctx.guild.id, "modlog", 0)
        channel = ctx.guild.get_channel(int(cid)) if cid else None
        if channel:
            await embeds.ok(ctx, f"Current log channel: {channel.mention}")
        else:
            await embeds.fail(ctx, "No log channel set yet.")

    @setlog.command(name="off")
    @commands.has_permissions(manage_guild=True)
    async def setlog_off(self, ctx):
        """Turn logging off"""
        await self.bot.cfg.set(ctx.guild.id, "modlog", 0)
        await embeds.ok(ctx, "Logging turned off.")


async def setup(bot):
    await bot.add_cog(LogSetup(bot))