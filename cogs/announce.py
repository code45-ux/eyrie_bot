from typing import Optional

import discord
from discord.ext import commands

from core import embeds


DEFAULT_TITLE = "📢 Announcement"


class AnnounceModal(discord.ui.Modal, title="New Announcement"):
    heading = discord.ui.TextInput(
        label="Title (optional)",
        placeholder=DEFAULT_TITLE,
        required=False,
        max_length=100,
    )
    body = discord.ui.TextInput(
        label="Message",
        style=discord.TextStyle.paragraph,
        placeholder="## Heading\n> quote\n**bold**  - Enter dile notun line hobe",
        required=True,
        max_length=4000,
    )

    def __init__(self, cog, channel: discord.TextChannel, role: Optional[discord.Role]):
        super().__init__()
        self.cog = cog
        self.channel = channel
        self.role = role

    async def on_submit(self, interaction: discord.Interaction):
        try:
            await self.cog.deliver(
                interaction.guild,
                self.channel,
                self.role,
                self.body.value,
                self.heading.value,
            )
        except discord.Forbidden:
            return await interaction.response.send_message(
                f"❌ I can't send messages in {self.channel.mention}.", ephemeral=True
            )
        except discord.HTTPException as ex:
            return await interaction.response.send_message(f"❌ Failed: {ex}", ephemeral=True)
        await interaction.response.send_message(
            f"✅ Announcement sent to {self.channel.mention}.", ephemeral=True
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        if not interaction.response.is_done():
            await interaction.response.send_message("❌ Something went wrong.", ephemeral=True)


class Announce(commands.Cog):
    emoji = "📢"
    desc = "Announcements"

    def __init__(self, bot):
        self.bot = bot

    async def deliver(self, guild, channel, role, text, title=None):
        """Build the embed and send it. Nobody's name/avatar is shown."""
        text = text.replace("\\n", "\n").strip()
        e = embeds.make(self.bot, guild, text, (title or "").strip() or DEFAULT_TITLE)
        am = discord.AllowedMentions(roles=True)
        await channel.send(role.mention if role else None, embed=e, allowed_mentions=am)

    @commands.hybrid_command(name="announce")
    @commands.has_permissions(manage_guild=True)
    async def announce(
        self,
        ctx,
        channel: discord.TextChannel,
        role: Optional[discord.Role] = None,
        *,
        message: Optional[str] = None,
    ):
        """Post an announcement embed (leave message empty on slash to open a big text box)"""
        # Slash command with no message -> open a multi-line box
        if ctx.interaction and not message:
            return await ctx.interaction.response.send_modal(AnnounceModal(self, channel, role))

        if not message:
            return await embeds.ok(ctx, "Write a message to announce.", ephemeral=True)

        try:
            await self.deliver(ctx.guild, channel, role, message)
        except discord.Forbidden:
            return await ctx.send(f"❌ I can't send messages in {channel.mention}.", ephemeral=True)

        if not ctx.interaction:
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass
        await embeds.ok(ctx, f"Announcement sent to {channel.mention}.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Announce(bot))