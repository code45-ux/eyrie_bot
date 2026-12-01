from typing import Literal, Optional

import discord
from discord.ext import commands

from core import embeds
from core.utils import group_help

LOG_KEYS = {"mod": "modlog", "jail": "jail_log", "antinuke": "antinuke_log", "error": "error_log"}


class Settings(commands.Cog):
    emoji = "⚙️"
    desc = "Prefix, colours, footer, mention reply, log channels"

    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="prefix")
    async def prefix(self, ctx, new: Optional[str] = None):
        """Show or change the command prefix"""
        if new is None:
            return await embeds.info(ctx, f"My prefix here is `{self.bot.prefix_for(ctx.guild)}` (slash commands always work with `/`).")
        if not ctx.author.guild_permissions.manage_guild:
            return await embeds.fail(ctx, "You need **Manage Server** to change the prefix.")
        if len(new) > 5 or " " in new:
            return await embeds.fail(ctx, "Prefix must be 1–5 characters with no spaces.")
        await self.bot.cfg.set(ctx.guild.id, "prefix", new)
        await embeds.ok(ctx, f"Prefix changed to `{new}`.")

    @commands.hybrid_group(name="settings", invoke_without_command=True, fallback="help")
    @commands.has_permissions(manage_guild=True)
    async def settings(self, ctx):
        """Customize the bot for this server"""
        await group_help(ctx)

    @settings.command(name="show")
    @commands.has_permissions(manage_guild=True)
    async def show(self, ctx):
        """Show the current configuration"""
        g, c = ctx.guild, self.bot.cfg

        def ch(key):
            i = c.get_int(g.id, key)
            return f"<#{i}>" if i else "not set"

        def role(key):
            i = c.get_int(g.id, key)
            return f"<@&{i}>" if i else "not set"

        lines = [
            f"**Prefix:** `{self.bot.prefix_for(g)}`",
            f"**Embed colour:** `#{c.get(g.id, 'embed_color', '5865F2')}`",
            f"**Embed footer:** {c.get(g.id, 'embed_footer') or 'default'}",
            f"**Mention reply:** {c.get(g.id, 'mention_msg') or 'default'}",
            f"**Mod log:** {ch('modlog')} • **Jail log:** {ch('jail_log')} • **AntiNuke log:** {ch('antinuke_log')}",
            f"**Error log:** {ch('error_log')} • **Announce channel:** {ch('announce_channel')}",
            f"**Nick channel:** {ch('nick_channel')} • **Level channel:** {ch('level_channel')}",
            f"**Jail role:** {role('jail_role')} • **Quarantine role:** {role('quarantine_role')}",
            f"**AntiNuke:** {'ON' if c.get(g.id, 'antinuke') == '1' else 'OFF'} "
            f"({c.get(g.id, 'antinuke_punish', 'quarantine')})",
        ]
        await ctx.send(embed=embeds.make(self.bot, g, "\n".join(lines), "⚙️ Server settings"))

    @settings.command(name="color")
    @commands.has_permissions(manage_guild=True)
    async def color(self, ctx, hex_color: str):
        """Set the embed colour (hex, e.g. #5865F2)"""
        val = embeds.parse_color(hex_color)
        if val is None:
            return await embeds.fail(ctx, "Give a 6-digit hex colour like `#5865F2`.")
        await self.bot.cfg.set(ctx.guild.id, "embed_color", f"{val:06X}")
        await ctx.send(embed=embeds.make(self.bot, ctx.guild, "Embed colour updated — this is the new look!", "🎨 Colour set"))

    @settings.command(name="footer")
    @commands.has_permissions(manage_guild=True)
    async def footer(self, ctx, *, text: str):
        """Set the footer text on every embed ('reset' to clear)"""
        if text.lower() == "reset":
            await self.bot.cfg.delete(ctx.guild.id, "embed_footer")
            return await embeds.ok(ctx, "Footer reset to default.")
        await self.bot.cfg.set(ctx.guild.id, "embed_footer", text[:100])
        await embeds.ok(ctx, "Footer updated.")

    @settings.command(name="mention")
    @commands.has_permissions(manage_guild=True)
    async def mention(self, ctx, *, text: str):
        """Set the reply when someone mentions the bot ({user} {mention} {prefix} {server})"""
        if text.lower() == "reset":
            await self.bot.cfg.delete(ctx.guild.id, "mention_msg")
            return await embeds.ok(ctx, "Mention reply reset to default.")
        await self.bot.cfg.set(ctx.guild.id, "mention_msg", text[:1500])
        await embeds.ok(ctx, "Mention reply saved. Try mentioning me!")

    @settings.command(name="log")
    @commands.has_permissions(manage_guild=True)
    async def log_(self, ctx, kind: Literal["mod", "jail", "antinuke", "error"], channel: discord.TextChannel):
        """Set a log channel (mod / jail / antinuke / error)"""
        await self.bot.cfg.set(ctx.guild.id, LOG_KEYS[kind], channel.id)
        await embeds.ok(ctx, f"**{kind}** logs will go to {channel.mention}.")

    @settings.command(name="announce")
    @commands.has_permissions(manage_guild=True)
    async def announce_channel(self, ctx, channel: discord.TextChannel):
        """Set the public channel for jail / system announcements"""
        await self.bot.cfg.set(ctx.guild.id, "announce_channel", channel.id)
        await embeds.ok(ctx, f"Announcements will go to {channel.mention}.")


async def setup(bot):
    await bot.add_cog(Settings(bot))
