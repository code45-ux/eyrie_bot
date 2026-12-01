import asyncio
import io
import json
import os
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

DATA_FILE = "data/tickets.json"
WHITE = discord.Color.from_rgb(255, 255, 255)


# ---------------------------------------------------------------- storage
def _load() -> dict:
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save(data: dict) -> None:
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def get_cfg(guild_id: int) -> Optional[dict]:
    return _load().get(str(guild_id))


def set_cfg(guild_id: int, cfg: dict) -> None:
    data = _load()
    data[str(guild_id)] = cfg
    _save(data)


# ---------------------------------------------------------------- helpers
def is_staff(member: discord.Member, cfg: Optional[dict]) -> bool:
    if member.guild_permissions.administrator:
        return True
    if cfg and cfg.get("support_role"):
        return any(r.id == cfg["support_role"] for r in member.roles)
    return False


def owner_id_of(channel: discord.TextChannel) -> Optional[int]:
    # ticket owner id is stored in the channel topic: "ticket_owner:123"
    if channel.topic and channel.topic.startswith("ticket_owner:"):
        try:
            return int(channel.topic.split(":")[1])
        except ValueError:
            return None
    return None


async def build_transcript(channel: discord.TextChannel) -> discord.File:
    lines = []
    async for m in channel.history(limit=None, oldest_first=True):
        ts = m.created_at.strftime("%Y-%m-%d %H:%M:%S")
        content = m.content or ""
        if m.embeds:
            content += " [embed]"
        for a in m.attachments:
            content += f" [file: {a.url}]"
        lines.append(f"[{ts}] {m.author} ({m.author.id}): {content}")
    text = "\n".join(lines) or "No messages."
    return discord.File(io.BytesIO(text.encode("utf-8")), filename=f"transcript-{channel.name}.txt")


# ---------------------------------------------------------------- views
class OpenTicketView(discord.ui.View):
    """Panel button: 'Open Ticket'"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Open Ticket", emoji="🎫", style=discord.ButtonStyle.secondary,
                       custom_id="ticket:open")
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        cfg = get_cfg(guild.id)
        if not cfg:
            return await interaction.response.send_message("The ticket system has not been set up yet.", ephemeral=True)

        category = guild.get_channel(cfg["category"])
        if not isinstance(category, discord.CategoryChannel):
            return await interaction.response.send_message("Ticket category not found.", ephemeral=True)

        # already has an open ticket?
        for ch in category.text_channels:
            if owner_id_of(ch) == interaction.user.id:
                return await interaction.response.send_message(
                    f"You already have an open ticket: {ch.mention}", ephemeral=True)

        # hidden from everyone except the opener, the bot and the support role (Administrators can always see it)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
        }
        if cfg.get("support_role"):
            role = guild.get_role(cfg["support_role"])
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True)

        await interaction.response.defer(ephemeral=True)
        channel = await guild.create_text_channel(
            name=f"ticket-{interaction.user.name}"[:90],
            category=category,
            overwrites=overwrites,
            topic=f"ticket_owner:{interaction.user.id}",
        )

        embed = discord.Embed(
            title="Support Ticket",
            description=f"Hello {interaction.user.mention}, please describe your issue.\n"
                        f"Our support team will reply shortly.",
            color=WHITE,
        )
        await channel.send(content=interaction.user.mention, embed=embed, view=CloseView())
        await interaction.followup.send(f"Your ticket has been created: {channel.mention}", ephemeral=True)


class CloseView(discord.ui.View):
    """Inside the ticket: 'Close' button"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger,
                       custom_id="ticket:close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = get_cfg(interaction.guild.id)
        channel = interaction.channel
        owner_id = owner_id_of(channel)

        if interaction.user.id != owner_id and not is_staff(interaction.user, cfg):
            return await interaction.response.send_message("You can't close this ticket.", ephemeral=True)

        await interaction.response.defer()

        # remove the opener's send permission (they can still view the channel)
        owner = interaction.guild.get_member(owner_id) if owner_id else None
        if owner:
            await channel.set_permissions(owner, view_channel=True, send_messages=False,
                                          read_message_history=True)

        button.disabled = True
        await interaction.message.edit(view=self)

        embed = discord.Embed(description=f"Ticket Closed by {interaction.user.mention}", color=WHITE)
        embed2 = discord.Embed(description="`Support team ticket controls`", color=WHITE)
        await channel.send(embeds=[embed, embed2], view=ControlsView())


class ControlsView(discord.ui.View):
    """After close: Transcript / Open / Delete (staff only)"""

    def __init__(self):
        super().__init__(timeout=None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if is_staff(interaction.user, get_cfg(interaction.guild.id)):
            return True
        await interaction.response.send_message("Only the support team can use this.", ephemeral=True)
        return False

    @discord.ui.button(label="Transcript", emoji="📄", style=discord.ButtonStyle.secondary,
                       custom_id="ticket:transcript")
    async def transcript(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        file = await build_transcript(interaction.channel)
        await interaction.followup.send("Transcript:", file=file, ephemeral=True)

    @discord.ui.button(label="Open", emoji="🔓", style=discord.ButtonStyle.secondary,
                       custom_id="ticket:reopen")
    async def reopen(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        owner_id = owner_id_of(channel)
        owner = interaction.guild.get_member(owner_id) if owner_id else None
        if owner:
            await channel.set_permissions(owner, view_channel=True, send_messages=True,
                                          read_message_history=True, attach_files=True)
        await interaction.response.send_message(
            embed=discord.Embed(description=f"Ticket Reopened by {interaction.user.mention}", color=WHITE))
        await interaction.message.edit(view=None)
        await channel.send(view=CloseView())

    @discord.ui.button(label="Delete", emoji="⛔", style=discord.ButtonStyle.secondary,
                       custom_id="ticket:delete")
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            embed=discord.Embed(description="This ticket will be deleted in 5 seconds...", color=WHITE))
        await asyncio.sleep(5)
        await interaction.channel.delete(reason=f"Ticket deleted by {interaction.user}")


# ---------------------------------------------------------------- cog
class Tickets(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        # keep buttons working after a restart
        self.bot.add_view(OpenTicketView())
        self.bot.add_view(CloseView())
        self.bot.add_view(ControlsView())

    @commands.hybrid_command(name="ticket-setup", aliases=["ticket", "ticketsetup"], description="Set up the ticket panel")
    @app_commands.describe(
        panel_channel="Channel where the 'Open Ticket' panel will be sent",
        category="Category where ticket channels will be created",
        support_role="(optional) Extra role that can see tickets besides Administrators",
    )
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def ticket_setup(
        self,
        ctx: commands.Context,
        panel_channel: discord.TextChannel,
        category: discord.CategoryChannel,
        support_role: Optional[discord.Role] = None,
    ):
        set_cfg(ctx.guild.id, {
            "category": category.id,
            "support_role": support_role.id if support_role else None,
        })
        embed = discord.Embed(
            title="Support",
            description="Need help? Click the button below to open a ticket.",
            color=WHITE,
        )
        await panel_channel.send(embed=embed, view=OpenTicketView())

        # delete the invoking message when used as a prefix command
        if ctx.interaction is None:
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass
        await ctx.send(f"Ticket panel sent to {panel_channel.mention}.", ephemeral=True, delete_after=10)


async def setup(bot: commands.Bot):
    await bot.add_cog(Tickets(bot))