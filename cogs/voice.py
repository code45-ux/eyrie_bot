import discord
from typing import Union
from discord.ext import commands


# =========================================================
# HELPERS
# =========================================================

def make_embed(title, description, color=None):
    return discord.Embed(
        title=title,
        description=description,
        color=color or discord.Color.blurple(),
    )


async def get_owner(bot, guild_id, channel_id):
    return await bot.db.fetchone(
        "SELECT owner_id FROM temp_vcs WHERE guild_id=? AND channel_id=?",
        guild_id, channel_id,
    )


async def get_guard_owner(bot, guild_id, channel_id):
    return await bot.db.fetchone(
        """
        SELECT owner_id FROM vcguard_owners
        WHERE guild_id=? AND channel_id=?
        """,
        guild_id, channel_id,
    )


async def get_setup(bot, guild_id):
    return await bot.db.fetchone(
        "SELECT * FROM vc_setup WHERE guild_id=?",
        guild_id,
    )


async def get_waiting(bot, guild_id, channel_id):
    return await bot.db.fetchone(
        """
        SELECT waiting_id FROM temp_vc_waiting
        WHERE guild_id=? AND channel_id=?
        """,
        guild_id, channel_id,
    )


async def remove_waiting(bot, guild, channel_id):
    """Deletes the waiting room (channel + database row) of a Temporary VC."""
    row = await get_waiting(bot, guild.id, channel_id)

    if not row:
        return False

    await bot.db.execute(
        "DELETE FROM temp_vc_waiting WHERE guild_id=? AND channel_id=?",
        guild.id, channel_id,
    )

    waiting = guild.get_channel(row["waiting_id"])

    if waiting:
        try:
            await waiting.delete(reason="Waiting room removed")
        except discord.HTTPException:
            pass

    return True


async def set_overwrite(channel, target, **perms):
    """Changes only the given permissions and keeps the rest of the overwrite.

    channel.set_permissions(target, connect=False) replaces the whole
    overwrite, so e.g. Lock followed by Hide would undo the lock.
    """
    overwrite = channel.overwrites_for(target)
    overwrite.update(**perms)
    await channel.set_permissions(target, overwrite=overwrite)


# =========================================================
# TEMPVOICE PANEL EMBED
# =========================================================

# Optional: paste a direct image link here to show an image under the panel.
PANEL_IMAGE_URL = "https://cdn.discordapp.com/attachments/1574712676498538637/1574712871697383424/image.png?ex=6b06a525&is=6b0553a5&hm=4e8530f8d9a6adf43dc498c132de8e90828de8d90dd9c4e48bc03a67d2084e40&"


def panel_embed():
    embed = discord.Embed(
        title="",
        description=(
            "This interface can be used to manage temporary voice channels.\n"
            "More options are available with **/vc** commands.\n\n"
            "Press the buttons below to use the interface."
        ),
        color=discord.Color.from_rgb(35, 36, 40),
    )

    embed.set_footer(text="TempVoice System • Voice Channel Management")

    if PANEL_IMAGE_URL:
        embed.set_image(url=PANEL_IMAGE_URL)

    return embed


# =========================================================
# VC GUARD HELPERS
# =========================================================

# ---- Customize here ----
GUARD_EMOJI = "🤍"                      # custom emoji hole: "<:guard:123456789>"
GUARD_STATUS = "🤍 GUARDED"             # voice channel status (shudhu unicode emoji cholbe)
GUARD_COLOR = discord.Color.from_rgb(43, 45, 49)   # classic dark
GUARD_FOOTER = "VC Guard"


def guard_embed(ctx, title, description=None, color=None):
    embed = discord.Embed(
        title=f"{GUARD_EMOJI}  {title}",
        description=description,
        color=color or GUARD_COLOR,
    )
    embed.set_footer(text=GUARD_FOOTER)
    return embed


def guard_error(ctx, title, description):
    return guard_embed(ctx, title, description)


def fit_field(items, empty="None"):
    """Keeps embed field values under Discord's 1024 character limit."""
    if not items:
        return empty

    text = ""
    for index, item in enumerate(items):
        if len(text) + len(item) + 1 > 980:
            text += f"\n…and {len(items) - index} more"
            break
        text += ("\n" if text else "") + item

    return text


async def set_vc_status(channel, text):
    """Sets the voice channel status. Pass None to clear it.

    Needs discord.py 2.5+ and the 'Set Voice Channel Status' permission.
    """
    try:
        await channel.edit(status=text)
        return True
    except (discord.Forbidden, discord.HTTPException, TypeError):
        return False


# =========================================================
# SETUP GUIDE (shown by /vc setup)
# =========================================================

def setup_guide_embed():
    embed = discord.Embed(
        title="Setup Voice",
        description=(
            "Your first steps to get familiar with the voice system...\n\n"
            "**Step 1** — Press **Setup Voice** to create the category, "
            "the *Join to Create* channel and the control panel.\n"
            "**Step 2** — Press **New Creator** if you want one more "
            "*Join to Create* channel.\n"
            "**Step 3** — Press **New Interface** if you want one more "
            "control panel channel.\n\n"
            "More options are available with **/vc** commands."
        ),
        color=discord.Color.from_rgb(231, 76, 60),
    )
    embed.set_footer(text="WESTGUARDIAN • Voice Setup")
    return embed


class SetupGuideView(discord.ui.View):
    """Private setup menu: Setup Voice / New Creator / New Interface."""

    def __init__(self, cog, author_id):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = author_id

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ This menu is not for you.",
                ephemeral=True,
            )
            return False

        if not interaction.user.guild_permissions.manage_channels:
            await interaction.response.send_message(
                "❌ You need Manage Channels permission.",
                ephemeral=True,
            )
            return False

        return True

    @discord.ui.button(
        label="Setup Voice",
        emoji="📥",
        style=discord.ButtonStyle.danger,
    )
    async def btn_setup(self, interaction, button):
        await interaction.response.defer()

        try:
            category, hub, panel = await self.cog.setup_voice_system(
                interaction.guild
            )
        except discord.Forbidden:
            return await interaction.edit_original_response(
                content="❌ I need Manage Channels, View Channels, "
                        "Send Messages and Embed Links permissions.",
                embed=None,
                view=None,
            )
        except discord.HTTPException as error:
            return await interaction.edit_original_response(
                content=f"❌ Discord setup failed: `{error}`",
                embed=None,
                view=None,
            )

        await interaction.edit_original_response(
            content=None,
            embed=make_embed(
                "✅ Voice System Setup Complete",
                f"**Category:** {category.mention}\n"
                f"**Join to Create:** {hub.mention}\n"
                f"**Control Panel:** {panel.mention}\n\n"
                "Join the hub to create your own Temporary VC.",
                discord.Color.green(),
            ),
            view=None,
        )

    @discord.ui.button(
        label="New Creator",
        emoji="🔊",
        style=discord.ButtonStyle.secondary,
    )
    async def btn_creator(self, interaction, button):
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        setup = await get_setup(self.cog.bot, guild.id)

        category = (
            guild.get_channel(setup["category_id"])
            if setup and setup["category_id"] else None
        )

        if not isinstance(category, discord.CategoryChannel):
            return await interaction.followup.send(
                "❌ Press **Setup Voice** first.",
                ephemeral=True,
            )

        try:
            channel = await guild.create_voice_channel(
                "➕ Join to Create",
                category=category,
                reason=f"New Creator by {interaction.user}",
            )
        except discord.HTTPException:
            return await interaction.followup.send(
                "❌ I could not create the channel. "
                "Check my Manage Channels permission.",
                ephemeral=True,
            )

        await self.cog.bot.db.execute(
            """
            INSERT OR IGNORE INTO vc_creators (guild_id, channel_id)
            VALUES (?,?)
            """,
            guild.id,
            channel.id,
        )

        await interaction.followup.send(
            f"✅ New creator channel: {channel.mention}",
            ephemeral=True,
        )

    @discord.ui.button(
        label="New Interface",
        emoji="#️⃣",
        style=discord.ButtonStyle.secondary,
    )
    async def btn_interface(self, interaction, button):
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        setup = await get_setup(self.cog.bot, guild.id)

        category = (
            guild.get_channel(setup["category_id"])
            if setup and setup["category_id"] else None
        )

        if not isinstance(category, discord.CategoryChannel):
            return await interaction.followup.send(
                "❌ Press **Setup Voice** first.",
                ephemeral=True,
            )

        try:
            panel = await guild.create_text_channel(
                "vc-control",
                category=category,
                topic="WESTGUARDIAN Temporary Voice Control Panel",
                reason=f"New Interface by {interaction.user}",
            )
            await panel.send(
                embed=panel_embed(),
                view=self.cog.panel_view,
            )
        except discord.HTTPException:
            return await interaction.followup.send(
                "❌ I could not create the interface. "
                "Check my permissions.",
                ephemeral=True,
            )

        await interaction.followup.send(
            f"✅ New interface: {panel.mention}",
            ephemeral=True,
        )


# =========================================================
# MODALS
# =========================================================

class RenameModal(discord.ui.Modal, title="Rename your VC"):

    name = discord.ui.TextInput(
        label="New channel name",
        max_length=100,
        required=True,
    )

    def __init__(self, channel):
        super().__init__()
        self.channel = channel
        self.name.default = channel.name

    async def on_submit(self, interaction):
        new_name = str(self.name).strip()

        if not new_name:
            return await interaction.response.send_message(
                "❌ Channel name cannot be empty.",
                ephemeral=True,
            )

        try:
            await self.channel.edit(name=new_name)
            await interaction.response.send_message(
                "✅ VC renamed successfully.",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I don't have permission to rename this VC.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Discord could not rename this VC.",
                ephemeral=True,
            )


class LimitModal(discord.ui.Modal, title="Change VC limit"):

    limit = discord.ui.TextInput(
        label="User limit (0 = unlimited)",
        placeholder="Example: 10",
        max_length=2,
        required=True,
    )

    def __init__(self, channel):
        super().__init__()
        self.channel = channel
        self.limit.default = str(channel.user_limit)

    async def on_submit(self, interaction):
        try:
            amount = int(str(self.limit).strip())

            if not 0 <= amount <= 99:
                raise ValueError

        except ValueError:
            return await interaction.response.send_message(
                "❌ Limit must be between 0 and 99.",
                ephemeral=True,
            )

        try:
            await self.channel.edit(user_limit=amount)
            await interaction.response.send_message(
                f"✅ VC limit changed to {amount or 'Unlimited'}.",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I don't have permission to change the VC limit.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Discord could not update the VC limit.",
                ephemeral=True,
            )


# =========================================================
# PANEL SUB-MENUS (private pop-ups opened by the buttons)
# =========================================================

class PrivacySelect(discord.ui.Select):

    def __init__(self, channel):
        super().__init__(
            placeholder="Choose a privacy option",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(
                    label="Lock", value="lock", emoji="🔒",
                    description="Nobody new can join your VC",
                ),
                discord.SelectOption(
                    label="Unlock", value="unlock", emoji="🔓",
                    description="Everyone can join your VC",
                ),
                discord.SelectOption(
                    label="Hide", value="hide", emoji="🙈",
                    description="Hide your VC from everyone",
                ),
                discord.SelectOption(
                    label="Unhide", value="unhide", emoji="👀",
                    description="Make your VC visible again",
                ),
            ],
        )
        self.channel = channel

    async def callback(self, interaction):
        everyone = interaction.guild.default_role
        choice = self.values[0]

        try:
            if choice == "lock":
                await set_overwrite(self.channel, everyone, connect=False)
                message = "🔒 Your VC is now locked."
            elif choice == "unlock":
                await set_overwrite(self.channel, everyone, connect=None)
                message = "🔓 Your VC is now unlocked."
            elif choice == "hide":
                await set_overwrite(self.channel, everyone, view_channel=False)
                message = "🙈 Your VC is now hidden."
            else:
                await set_overwrite(self.channel, everyone, view_channel=None)
                message = "👀 Your VC is now visible."
        except discord.Forbidden:
            message = "❌ I cannot edit this VC's permissions."
        except discord.HTTPException:
            message = "❌ Discord could not update this VC."

        await interaction.response.edit_message(content=message, view=None)


class PrivacyView(discord.ui.View):

    def __init__(self, channel):
        super().__init__(timeout=120)
        self.add_item(PrivacySelect(channel))


# (label, value, emoji) - value "auto" means automatic region
REGIONS = [
    ("Automatic", "auto", "🌐"),
    ("Brazil", "brazil", "🇧🇷"),
    ("Hong Kong", "hongkong", "🇭🇰"),
    ("India", "india", "🇮🇳"),
    ("Japan", "japan", "🇯🇵"),
    ("Rotterdam", "rotterdam", "🇳🇱"),
    ("Russia", "russia", "🇷🇺"),
    ("Singapore", "singapore", "🇸🇬"),
    ("South Africa", "southafrica", "🇿🇦"),
    ("Sydney", "sydney", "🇦🇺"),
    ("US Central", "us-central", "🇺🇸"),
    ("US East", "us-east", "🇺🇸"),
    ("US South", "us-south", "🇺🇸"),
    ("US West", "us-west", "🇺🇸"),
]


class RegionSelect(discord.ui.Select):

    def __init__(self, channel):
        super().__init__(
            placeholder="Choose a voice region",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=label, value=value, emoji=emoji)
                for label, value, emoji in REGIONS
            ],
        )
        self.channel = channel

    async def callback(self, interaction):
        value = self.values[0]
        label = next(l for l, v, _ in REGIONS if v == value)

        try:
            await self.channel.edit(
                rtc_region=None if value == "auto" else value
            )
            message = f"🌍 Voice region changed to **{label}**."
        except discord.Forbidden:
            message = "❌ I don't have permission to change the region."
        except discord.HTTPException:
            message = "❌ Discord could not change the region."

        await interaction.response.edit_message(content=message, view=None)


class RegionView(discord.ui.View):

    def __init__(self, channel):
        super().__init__(timeout=120)
        self.add_item(RegionSelect(channel))


# ---------- member pickers (Trust / Untrust / Invite / Kick / ...) ----------

async def action_trust(bot, interaction, channel, member):
    if member.id == interaction.user.id:
        return "❌ You are already the owner."

    if member.bot:
        return "❌ You cannot trust a bot."

    await set_overwrite(channel, member, view_channel=True, connect=True)
    return f"👤 {member.mention} is now trusted and can always join your VC."


async def action_untrust(bot, interaction, channel, member):
    if member.id == interaction.user.id:
        return "❌ You cannot untrust yourself."

    if channel.overwrites_for(member).connect is not True:
        return f"❌ {member.mention} is not trusted."

    await set_overwrite(channel, member, view_channel=None, connect=None)
    return f"🚫 {member.mention} is no longer trusted."


async def action_invite(bot, interaction, channel, member):
    if member.id == interaction.user.id:
        return "❌ You cannot invite yourself."

    if member.bot:
        return "❌ You cannot invite a bot."

    await set_overwrite(channel, member, view_channel=True, connect=True)

    try:
        await member.send(
            f"📞 **{interaction.user.display_name}** invited you to join "
            f"**{channel.name}** in **{interaction.guild.name}**.\n"
            f"{channel.jump_url}"
        )
        return f"📞 Invite sent to {member.mention}."
    except discord.HTTPException:
        return (
            f"⚠️ I could not DM {member.mention}, but they can now join "
            f"{channel.mention}."
        )


async def action_kick(bot, interaction, channel, member):
    if member.id == interaction.user.id:
        return "❌ You cannot kick yourself."

    if member not in channel.members:
        return f"❌ {member.mention} is not in your VC."

    await member.move_to(None, reason=f"VC kicked by {interaction.user}")
    return f"📵 {member.mention} was kicked from your VC."


async def action_block(bot, interaction, channel, member):
    if member.id == interaction.user.id:
        return "❌ You cannot block yourself."

    await set_overwrite(channel, member, connect=False)

    if member in channel.members:
        try:
            await member.move_to(
                None,
                reason=f"VC blocked by {interaction.user}",
            )
        except discord.HTTPException:
            pass

    return f"⛔ {member.mention} is blocked from your VC."


async def action_unblock(bot, interaction, channel, member):
    if channel.overwrites_for(member).connect is not False:
        return f"❌ {member.mention} is not blocked."

    await set_overwrite(channel, member, connect=None)
    return f"🚷 {member.mention} is unblocked."


async def action_transfer(bot, interaction, channel, member):
    if member.id == interaction.user.id:
        return "❌ You are already the owner."

    if member.bot:
        return "❌ You cannot transfer ownership to a bot."

    if member not in channel.members:
        return "❌ The member must be inside your VC."

    await set_overwrite(
        channel,
        interaction.user,
        manage_channels=None,
        move_members=None,
    )

    await set_overwrite(
        channel,
        member,
        view_channel=True,
        connect=True,
        manage_channels=True,
        move_members=True,
    )

    await bot.db.execute(
        """
        UPDATE temp_vcs SET owner_id=?
        WHERE guild_id=? AND channel_id=?
        """,
        member.id,
        interaction.guild.id,
        channel.id,
    )

    return f"<:transfer:1568284529096003704> {member.mention} is now the VC Owner."


class UserPickView(discord.ui.View):
    """Private pop-up with a member picker that runs one action."""

    def __init__(self, bot, channel, action, placeholder):
        super().__init__(timeout=120)
        self.bot = bot
        self.channel = channel
        self.action = action

        self.picker = discord.ui.UserSelect(
            placeholder=placeholder,
            min_values=1,
            max_values=1,
        )
        self.picker.callback = self.on_pick
        self.add_item(self.picker)

    async def on_pick(self, interaction):
        picked = self.picker.values[0]
        member = interaction.guild.get_member(picked.id)

        if member is None:
            return await interaction.response.edit_message(
                content="❌ That member is not in this server.",
                view=None,
            )

        try:
            message = await self.action(
                self.bot,
                interaction,
                self.channel,
                member,
            )
        except discord.Forbidden:
            message = "❌ I don't have permission to do that."
        except discord.HTTPException:
            message = "❌ Discord could not complete that action."

        await interaction.response.edit_message(content=message, view=None)


class ConfirmDeleteView(discord.ui.View):

    def __init__(self, channel):
        super().__init__(timeout=60)
        self.channel = channel

    @discord.ui.button(
        label="Yes, delete",
        emoji="<:delete:1568284563787092100>",
        style=discord.ButtonStyle.danger,
    )
    async def confirm(self, interaction, button):
        try:
            await self.channel.delete(
                reason=f"Temporary VC deleted by {interaction.user}"
            )
        except discord.HTTPException:
            return await interaction.response.edit_message(
                content="❌ I could not delete this VC.",
                view=None,
            )

        await interaction.response.edit_message(
            content="<:delete:1568284563787092100> Your VC has been deleted.",
            view=None,
        )

    @discord.ui.button(
        label="Cancel",
        style=discord.ButtonStyle.secondary,
    )
    async def cancel(self, interaction, button):
        await interaction.response.edit_message(
            content="✅ Cancelled.",
            view=None,
        )


class WaitingApprovalView(discord.ui.View):
    """Shown in the VC chat when someone joins the waiting room."""

    def __init__(self, main, waiting, member, owner_id):
        super().__init__(timeout=300)
        self.main = main
        self.waiting = waiting
        self.member = member
        self.owner_id = owner_id

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "❌ Only the VC Owner can decide this.",
                ephemeral=True,
            )
            return False
        return True

    def still_waiting(self):
        voice = self.member.voice
        return bool(voice and voice.channel and voice.channel.id == self.waiting.id)

    @discord.ui.button(
        label="Accept",
        emoji="✅",
        style=discord.ButtonStyle.success,
    )
    async def accept(self, interaction, button):
        if not self.still_waiting():
            return await interaction.response.edit_message(
                content=f"❌ {self.member.mention} left the waiting room.",
                view=None,
            )

        try:
            await set_overwrite(
                self.main,
                self.member,
                view_channel=True,
                connect=True,
            )
            await self.member.move_to(
                self.main,
                reason=f"Accepted by {interaction.user}",
            )
        except discord.HTTPException:
            return await interaction.response.edit_message(
                content="❌ I could not move that member. "
                        "Check my Move Members permission.",
                view=None,
            )

        await interaction.response.edit_message(
            content=f"✅ {self.member.mention} was accepted.",
            view=None,
        )

    @discord.ui.button(
        label="Deny",
        emoji="❌",
        style=discord.ButtonStyle.danger,
    )
    async def deny(self, interaction, button):
        if self.still_waiting():
            try:
                await self.member.move_to(
                    None,
                    reason=f"Denied by {interaction.user}",
                )
            except discord.HTTPException:
                pass

        await interaction.response.edit_message(
            content=f"❌ {self.member.mention} was denied.",
            view=None,
        )


# =========================================================
# VOICE CONTROL PANEL (TempVoice interface)
# =========================================================

class VCPanel(discord.ui.View):

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    async def get_user_vc(self, interaction):
        if not interaction.guild:
            await interaction.response.send_message(
                "❌ This panel can only be used in a server.",
                ephemeral=True,
            )
            return None

        voice_state = interaction.user.voice

        if not voice_state or not voice_state.channel:
            await interaction.response.send_message(
                "❌ Join your Temporary VC first.",
                ephemeral=True,
            )
            return None

        channel = voice_state.channel

        row = await get_owner(
            self.bot,
            interaction.guild.id,
            channel.id,
        )

        if not row:
            await interaction.response.send_message(
                "❌ You are not inside a Temporary VC.",
                ephemeral=True,
            )
            return None

        if row["owner_id"] != interaction.user.id:
            await interaction.response.send_message(
                "❌ Only the VC Owner can use this button.",
                ephemeral=True,
            )
            return None

        return channel

    async def open_picker(self, interaction, action, placeholder, text):
        channel = await self.get_user_vc(interaction)

        if not channel:
            return

        await interaction.response.send_message(
            text,
            view=UserPickView(self.bot, channel, action, placeholder),
            ephemeral=True,
        )

    # ---------------- ROW 0 ----------------

    @discord.ui.button(
        emoji="<:rename:1568283861635571712>",
        style=discord.ButtonStyle.secondary, row=0,
        custom_id="westguardian:vc:name",
    )
    async def btn_name(self, interaction, button):
        channel = await self.get_user_vc(interaction)
        if channel:
            await interaction.response.send_modal(RenameModal(channel))

    @discord.ui.button(
        emoji="<:limit:1568283907021996124>",
        style=discord.ButtonStyle.secondary, row=0,
        custom_id="westguardian:vc:limit",
    )
    async def btn_limit(self, interaction, button):
        channel = await self.get_user_vc(interaction)
        if channel:
            await interaction.response.send_modal(LimitModal(channel))

    @discord.ui.button(
        emoji="<:privacy:1568284026274582660>",
        style=discord.ButtonStyle.secondary, row=0,
        custom_id="westguardian:vc:privacy",
    )
    async def btn_privacy(self, interaction, button):
        channel = await self.get_user_vc(interaction)
        if channel:
            await interaction.response.send_message(
                "<:privacy:1568284026274582660> Choose a privacy option for your VC:",
                view=PrivacyView(channel),
                ephemeral=True,
            )

    @discord.ui.button(
        emoji="<:waiting_room:1568283961539432538>",
        style=discord.ButtonStyle.secondary, row=0,
        custom_id="westguardian:vc:waiting",
    )
    async def btn_waiting(self, interaction, button):
        channel = await self.get_user_vc(interaction)
        if not channel:
            return

        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild

        try:
            if await get_waiting(self.bot, guild.id, channel.id):
                await remove_waiting(self.bot, guild, channel.id)
                return await interaction.followup.send(
                    "<:waiting_room:1568283961539432538> Waiting room disabled.\n"
                    "Use **PRIVACY → Unlock** if you want everyone to be "
                    "able to join directly.",
                    ephemeral=True,
                )

            waiting = await guild.create_voice_channel(
                name=f"⏳ {channel.name}"[:100],
                category=channel.category,
                overwrites={
                    guild.default_role: discord.PermissionOverwrite(
                        view_channel=True,
                        connect=True,
                        speak=False,
                    ),
                },
                reason="WESTGUARDIAN waiting room created",
            )

            await self.bot.db.execute(
                """
                INSERT OR REPLACE INTO temp_vc_waiting
                (guild_id, channel_id, waiting_id)
                VALUES (?,?,?)
                """,
                guild.id,
                channel.id,
                waiting.id,
            )

            await set_overwrite(channel, guild.default_role, connect=False)

            await interaction.followup.send(
                f"<:waiting_room:1568283961539432538> Waiting room created: {waiting.mention}\n"
                "Your VC is now locked. When someone joins the waiting room, "
                "you will get **Accept / Deny** buttons in your VC chat.",
                ephemeral=True,
            )

        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I need Manage Channels permission for this.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.followup.send(
                "❌ Discord could not update the waiting room.",
                ephemeral=True,
            )

    @discord.ui.button(
        emoji="<:chat:1568284129865244784>",
        style=discord.ButtonStyle.secondary, row=0,
        custom_id="westguardian:vc:chat",
    )
    async def btn_chat(self, interaction, button):
        channel = await self.get_user_vc(interaction)
        if not channel:
            return

        everyone = interaction.guild.default_role
        closed = channel.overwrites_for(everyone).send_messages is False

        try:
            await set_overwrite(
                channel,
                everyone,
                send_messages=None if closed else False,
            )
            await interaction.response.send_message(
                "<:chat:1568284129865244784> VC chat enabled." if closed else "🔇 VC chat disabled.",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I cannot edit this VC's permissions.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Discord could not update the VC chat.",
                ephemeral=True,
            )

    # ---------------- ROW 1 ----------------

    @discord.ui.button(
        emoji="<:trust:1568284187503366256>",
        style=discord.ButtonStyle.secondary, row=1,
        custom_id="westguardian:vc:trust",
    )
    async def btn_trust(self, interaction, button):
        await self.open_picker(
            interaction, action_trust,
            "Select a member to trust",
            "<:trust:1568284187503366256> Choose who to **trust**:",
        )

    @discord.ui.button(
        emoji="<:block:1568284282508542133>",
        style=discord.ButtonStyle.secondary, row=1,
        custom_id="westguardian:vc:untrust",
    )
    async def btn_untrust(self, interaction, button):
        await self.open_picker(
            interaction, action_untrust,
            "Select a member to untrust",
            "<:untrust:1568284233124937760> Choose who to **untrust**:",
        )

    @discord.ui.button(
        emoji="<:invite:1568284364121579520>",
        style=discord.ButtonStyle.secondary, row=1,
        custom_id="westguardian:vc:invite",
    )
    async def btn_invite(self, interaction, button):
        await self.open_picker(
            interaction, action_invite,
            "Select a member to invite",
            "<:invite:1568284364121579520> Choose who to **invite**:",
        )

    @discord.ui.button(
        emoji="<:kick:1568284397076221972>",
        style=discord.ButtonStyle.secondary, row=1,
        custom_id="westguardian:vc:kick",
    )
    async def btn_kick(self, interaction, button):
        await self.open_picker(
            interaction, action_kick,
            "Select a member to kick",
            "<:kick:1568284397076221972> Choose who to **kick**:",
        )

    @discord.ui.button(
        emoji="<:region:1568284434916970576>",
        style=discord.ButtonStyle.secondary, row=1,
        custom_id="westguardian:vc:region",
    )
    async def btn_region(self, interaction, button):
        channel = await self.get_user_vc(interaction)
        if channel:
            await interaction.response.send_message(
                "<:region:1568284434916970576> Choose a voice region:",
                view=RegionView(channel),
                ephemeral=True,
            )

    # ---------------- ROW 2 ----------------

    @discord.ui.button(
        emoji="<:block:1568284282508542133>",
        style=discord.ButtonStyle.secondary, row=2,
        custom_id="westguardian:vc:block",
    )
    async def btn_block(self, interaction, button):
        await self.open_picker(
            interaction, action_block,
            "Select a member to block",
            "<:block:1568284282508542133> Choose who to **block**:",
        )

    @discord.ui.button(
        emoji="<:unblock:1568284327132008539>",
        style=discord.ButtonStyle.secondary, row=2,
        custom_id="westguardian:vc:unblock",
    )
    async def btn_unblock(self, interaction, button):
        await self.open_picker(
            interaction, action_unblock,
            "Select a member to unblock",
            "<:unblock:1568284327132008539> Choose who to **unblock**:",
        )

    @discord.ui.button(
        emoji="<:claim:1568284468353966200>",
        style=discord.ButtonStyle.secondary, row=2,
        custom_id="westguardian:vc:claim",
    )
    async def btn_claim(self, interaction, button):
        if not interaction.guild:
            return await interaction.response.send_message(
                "❌ Use this inside a server.",
                ephemeral=True,
            )

        voice_state = interaction.user.voice

        if not voice_state or not voice_state.channel:
            return await interaction.response.send_message(
                "❌ Join the Temporary VC first.",
                ephemeral=True,
            )

        channel = voice_state.channel

        row = await get_owner(
            self.bot,
            interaction.guild.id,
            channel.id,
        )

        if not row:
            return await interaction.response.send_message(
                "❌ This is not a Temporary VC.",
                ephemeral=True,
            )

        if row["owner_id"] == interaction.user.id:
            return await interaction.response.send_message(
                "❌ You are already the owner.",
                ephemeral=True,
            )

        if any(member.id == row["owner_id"] for member in channel.members):
            return await interaction.response.send_message(
                "❌ The current owner is still in this VC.",
                ephemeral=True,
            )

        try:
            await set_overwrite(
                channel,
                interaction.user,
                view_channel=True,
                connect=True,
                manage_channels=True,
                move_members=True,
            )

            await self.bot.db.execute(
                """
                UPDATE temp_vcs SET owner_id=?
                WHERE guild_id=? AND channel_id=?
                """,
                interaction.user.id,
                interaction.guild.id,
                channel.id,
            )

            await interaction.response.send_message(
                "<:claim:1568284468353966200> You are now the VC Owner.",
                ephemeral=True,
            )

        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I cannot update this VC's permissions.",
                ephemeral=True,
            )

    @discord.ui.button(
        emoji="<:transfer:1568284529096003704>",
        style=discord.ButtonStyle.secondary, row=2,
        custom_id="westguardian:vc:transfer",
    )
    async def btn_transfer(self, interaction, button):
        await self.open_picker(
            interaction, action_transfer,
            "Select the new owner",
            "<:transfer:1568284529096003704> Choose the **new owner** (must be inside your VC):",
        )

    @discord.ui.button(
        emoji="<:delete:1568284563787092100>",
        style=discord.ButtonStyle.danger, row=2,
        custom_id="westguardian:vc:delete",
    )
    async def btn_delete(self, interaction, button):
        channel = await self.get_user_vc(interaction)
        if channel:
            await interaction.response.send_message(
                f"<:delete:1568284563787092100> Delete **{channel.name}**? This cannot be undone.",
                view=ConfirmDeleteView(channel),
                ephemeral=True,
            )


def simple_embed(text):
    """Plain embed: only a short line, no title, no emoji."""
    return discord.Embed(description=text)


class SummonView(discord.ui.View):
    """Asks the summoned member to accept before they are moved."""

    def __init__(self, author, target, channel):
        super().__init__(timeout=60)
        self.author = author
        self.target = target
        self.channel = channel
        self.message = None

    async def interaction_check(self, interaction):
        if interaction.user.id != self.target.id:
            await interaction.response.send_message(
                "❌ Only the summoned member can answer this.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(
                    content=None,
                    embed=simple_embed(
                        f"Summon for {self.target.mention} expired."
                    ),
                    view=None,
                )
            except discord.HTTPException:
                pass

    @discord.ui.button(
        label="Accept",
        emoji="✅",
        style=discord.ButtonStyle.success,
    )
    async def accept(self, interaction, button):
        voice = self.target.voice

        if not voice or not voice.channel:
            return await interaction.response.edit_message(
                content=f"❌ {self.target.mention} is not in a voice channel anymore.",
                view=None,
            )

        limit = self.channel.user_limit

        if limit and len(self.channel.members) >= limit:
            return await interaction.response.edit_message(
                content=f"❌ {self.channel.mention} is full.",
                view=None,
            )

        try:
            await self.target.move_to(
                self.channel,
                reason=f"Summoned by {self.author}",
            )
        except discord.HTTPException:
            return await interaction.response.edit_message(
                content="❌ I could not move that member. "
                        "Check my Move Members permission.",
                view=None,
            )

        await interaction.response.edit_message(
            content=None,
            embed=simple_embed(
                f"{self.target.mention} joined {self.channel.mention}."
            ),
            view=None,
        )
        self.stop()

    @discord.ui.button(
        label="Decline",
        emoji="❌",
        style=discord.ButtonStyle.danger,
    )
    async def decline(self, interaction, button):
        await interaction.response.edit_message(
            content=None,
            embed=simple_embed(
                f"{self.target.mention} declined the summon."
            ),
            view=None,
        )
        self.stop()


# =========================================================
# VOICE COG
# =========================================================

class Voice(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        self.panel_view = VCPanel(bot)
        self._panels_refreshed = False

    async def cog_load(self):

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS temp_vcs (
                channel_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL
            )
        """)

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS temp_vc_waiting (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                waiting_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, channel_id)
            )
        """)

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS vcguard_owners (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, channel_id)
            )
        """)

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS vcguard_whitelist (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                is_role INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, channel_id, target_id, is_role)
            )
        """)

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS guarded_vcs (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, channel_id)
            )
        """)

        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS vc_setup (
                guild_id INTEGER PRIMARY KEY,
                category_id INTEGER,
                hub_id INTEGER,
                panel_channel_id INTEGER,
                panel_message_id INTEGER
            )
        """)

        # Extra "Join to Create" channels made with the New Creator button.
        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS vc_creators (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, channel_id)
            )
        """)

        # Persistent buttons survive bot restarts.
        self.bot.add_view(self.panel_view)

    # =====================================================
    # AUTO-REFRESH OLD PANELS ON START
    # =====================================================

    @commands.Cog.listener()
    async def on_ready(self):
        """Re-edits every saved control panel so it always shows the
        newest buttons (old labels disappear without deleting anything)."""

        if self._panels_refreshed:
            return

        self._panels_refreshed = True

        rows = await self.bot.db.fetchall(
            "SELECT guild_id, panel_channel_id, panel_message_id FROM vc_setup"
        )

        done = 0

        for row in rows:
            guild = self.bot.get_guild(row["guild_id"])

            if not guild or not row["panel_channel_id"] or not row["panel_message_id"]:
                continue

            channel = guild.get_channel(row["panel_channel_id"])

            if not isinstance(channel, discord.TextChannel):
                continue

            try:
                message = await channel.fetch_message(row["panel_message_id"])
                await message.edit(embed=panel_embed(), view=self.panel_view)
                done += 1
            except discord.HTTPException:
                continue

        print(f"[voice] panels refreshed: {done}")

    # =====================================================
    # SETUP HELPERS
    # =====================================================

    async def setup_voice_system(self, guild):

        saved = await get_setup(self.bot, guild.id)

        category = (
            guild.get_channel(saved["category_id"])
            if saved and saved["category_id"] else None
        )

        hub = (
            guild.get_channel(saved["hub_id"])
            if saved and saved["hub_id"] else None
        )

        panel_channel = (
            guild.get_channel(saved["panel_channel_id"])
            if saved and saved["panel_channel_id"] else None
        )

        if not isinstance(category, discord.CategoryChannel):
            category = await guild.create_category(
                "Voice Channels",
                reason="WESTGUARDIAN voice setup",
            )

        if not isinstance(hub, discord.VoiceChannel):
            hub = await guild.create_voice_channel(
                "➕ Join to Create",
                category=category,
                reason="WESTGUARDIAN voice setup",
            )
        elif hub.category_id != category.id:
            await hub.edit(category=category)

        if not isinstance(panel_channel, discord.TextChannel):
            panel_channel = await guild.create_text_channel(
                "vc-control",
                category=category,
                topic="WESTGUARDIAN Temporary Voice Control Panel",
                reason="WESTGUARDIAN voice setup",
            )
        elif panel_channel.category_id != category.id:
            await panel_channel.edit(category=category)

        embed = panel_embed()

        message = None

        if saved and saved["panel_message_id"]:
            try:
                message = await panel_channel.fetch_message(
                    saved["panel_message_id"]
                )
            except discord.NotFound:
                message = None
            except discord.HTTPException:
                message = None

        if message:
            await message.edit(embed=embed, view=self.panel_view)
        else:
            message = await panel_channel.send(
                embed=embed,
                view=self.panel_view,
            )

        await self.bot.db.execute(
            """
            INSERT OR REPLACE INTO vc_setup
            (guild_id, category_id, hub_id, panel_channel_id, panel_message_id)
            VALUES (?,?,?,?,?)
            """,
            guild.id,
            category.id,
            hub.id,
            panel_channel.id,
            message.id,
        )

        # Keep compatibility with the existing guild config.
        await self.bot.cfg.set(guild.id, "vc_hub", hub.id)

        return category, hub, panel_channel

    # =====================================================
    # OWNER CHECKS
    # =====================================================

    async def owned(self, ctx):

        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("❌ Join your Temporary VC first.")
            return None

        channel = ctx.author.voice.channel

        row = await get_owner(
            self.bot,
            ctx.guild.id,
            channel.id,
        )

        if not row:
            await ctx.send("❌ This is not a Temporary VC.")
            return None

        if row["owner_id"] != ctx.author.id:
            await ctx.send("❌ Only the VC Owner can do this.")
            return None

        return channel

    async def current_vc(self, ctx):

        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("❌ Join a voice channel first.")
            return None

        return ctx.author.voice.channel

    async def guard_owned(self, ctx):

        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send(embed=guard_error(
                ctx,
                "Not in a voice channel",
                "Join the guarded voice channel first, then try again.",
            ))
            return None

        channel = ctx.author.voice.channel

        row = await get_guard_owner(self.bot, ctx.guild.id, channel.id)

        if not row:
            await ctx.send(embed=guard_error(
                ctx,
                "Guard is not enabled",
                f"{channel.mention} is not protected.\n"
                "Use `vcguard add` to enable it.",
            ))
            return None

        if row["owner_id"] != ctx.author.id:
            await ctx.send(embed=guard_error(
                ctx,
                "Access denied",
                f"Only the Guard Owner (<@{row['owner_id']}>) can do this.",
            ))
            return None

        return channel

    # =====================================================
    # CREATE TEMP VC
    # =====================================================

    async def create_for(self, member, hub, name=None):

        guild = member.guild

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
            ),
            member: discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
                manage_channels=True,
                move_members=True,
            ),
        }

        channel = await guild.create_voice_channel(
            name=(name or f"{member.display_name}'s VC")[:100],
            category=hub.category,
            overwrites=overwrites,
            reason="WESTGUARDIAN temporary VC created",
        )

        await self.bot.db.execute(
            """
            INSERT OR REPLACE INTO temp_vcs
            (channel_id, guild_id, owner_id)
            VALUES (?,?,?)
            """,
            channel.id,
            guild.id,
            member.id,
        )

        try:
            await member.move_to(
                channel,
                reason="Moving member to their new Temporary VC",
            )
        except (discord.Forbidden, discord.HTTPException):
            await self.bot.db.execute(
                "DELETE FROM temp_vcs WHERE channel_id=?",
                channel.id,
            )

            try:
                await channel.delete(
                    reason="Could not move member to Temporary VC"
                )
            except discord.HTTPException:
                pass

            raise

        # Send the control panel into the VC's own text chat.
        try:
            await channel.send(
                content=f"{member.mention}",
                embed=panel_embed(),
                view=self.panel_view,
            )
        except discord.HTTPException:
            # Chat message failed, but the VC itself is fine.
            pass

        return channel

    # =====================================================
    # VOICE STATE UPDATE
    # =====================================================

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):

        if member.bot:
            return

        guild = member.guild

        # Create a Temporary VC when joining the hub or an extra creator.
        if after.channel and (
            before.channel is None
            or before.channel.id != after.channel.id
        ):

            hub_id = self.bot.cfg.get_int(guild.id, "vc_hub")

            extra = await self.bot.db.fetchone(
                """
                SELECT channel_id FROM vc_creators
                WHERE guild_id=? AND channel_id=?
                """,
                guild.id,
                after.channel.id,
            )

            if (hub_id and after.channel.id == hub_id) or extra:
                try:
                    await self.create_for(member, after.channel)
                except discord.HTTPException:
                    pass
            else:
                await self.waiting_check(member, after.channel)
                await self.guard_check(member, after.channel)

        # Delete an empty Temporary VC after its last member leaves.
        if before.channel and before.channel != after.channel:

            channel = before.channel
            row = await get_owner(
                self.bot,
                guild.id,
                channel.id,
            )

            if row and not channel.members:
                await remove_waiting(self.bot, guild, channel.id)
                await self.cleanup_vc(guild.id, channel.id)

                try:
                    await channel.delete(
                        reason="Temporary VC is empty"
                    )
                except discord.HTTPException:
                    pass

    async def cleanup_vc(self, guild_id, channel_id):

        await self.bot.db.execute(
            "DELETE FROM temp_vcs WHERE guild_id=? AND channel_id=?",
            guild_id,
            channel_id,
        )

        await self.bot.db.execute(
            """
            DELETE FROM temp_vc_waiting
            WHERE guild_id=? AND (channel_id=? OR waiting_id=?)
            """,
            guild_id,
            channel_id,
            channel_id,
        )

        await self.bot.db.execute(
            "DELETE FROM guarded_vcs WHERE guild_id=? AND channel_id=?",
            guild_id,
            channel_id,
        )

        await self.bot.db.execute(
            "DELETE FROM vcguard_owners WHERE guild_id=? AND channel_id=?",
            guild_id,
            channel_id,
        )

        await self.bot.db.execute(
            "DELETE FROM vcguard_whitelist WHERE guild_id=? AND channel_id=?",
            guild_id,
            channel_id,
        )

    # =====================================================
    # WAITING ROOM CHECK
    # =====================================================

    async def waiting_check(self, member, channel):

        row = await self.bot.db.fetchone(
            """
            SELECT channel_id FROM temp_vc_waiting
            WHERE guild_id=? AND waiting_id=?
            """,
            member.guild.id,
            channel.id,
        )

        if not row:
            return

        main = member.guild.get_channel(row["channel_id"])
        owner = await get_owner(self.bot, member.guild.id, row["channel_id"])

        if not isinstance(main, discord.VoiceChannel) or not owner:
            return

        overwrite = main.overwrites_for(member)

        # Blocked members cannot wait.
        if overwrite.connect is False:
            try:
                await member.move_to(
                    None,
                    reason="Waiting room: member is blocked",
                )
            except discord.HTTPException:
                pass
            return

        # The owner and trusted members skip the waiting room.
        if overwrite.connect is True or owner["owner_id"] == member.id:
            try:
                await member.move_to(
                    main,
                    reason="Waiting room: trusted member",
                )
            except discord.HTTPException:
                pass
            return

        view = WaitingApprovalView(main, channel, member, owner["owner_id"])

        try:
            await main.send(
                f"🕒 {member.mention} is waiting to join.\n"
                f"<@{owner['owner_id']}>, please accept or deny.",
                view=view,
            )
        except discord.HTTPException:
            pass

    # =====================================================
    # VC GUARD CHECK
    # =====================================================

    async def guard_check(self, member, channel):

        row = await get_guard_owner(
            self.bot,
            member.guild.id,
            channel.id,
        )

        if not row:
            return

        # Discord clears the status when a VC becomes empty,
        # so it is re-applied whenever someone joins a guarded VC.
        if getattr(channel, "status", None) != GUARD_STATUS:
            await set_vc_status(channel, GUARD_STATUS)

        if row["owner_id"] == member.id:
            return

        allowed = await self.bot.db.fetchone(
            """
            SELECT target_id FROM vcguard_whitelist
            WHERE guild_id=? AND channel_id=?
            AND target_id=? AND is_role=0
            """,
            member.guild.id,
            channel.id,
            member.id,
        )

        if allowed:
            return

        role_ids = [role.id for role in member.roles]

        if role_ids:
            placeholders = ",".join("?" for _ in role_ids)

            role_allowed = await self.bot.db.fetchone(
                f"""
                SELECT target_id FROM vcguard_whitelist
                WHERE guild_id=? AND channel_id=?
                AND is_role=1
                AND target_id IN ({placeholders})
                """,
                member.guild.id,
                channel.id,
                *role_ids,
            )

            if role_allowed:
                return

        try:
            await member.move_to(
                None,
                reason="VC Guard: Member is not whitelisted",
            )
        except discord.HTTPException:
            pass

    # =====================================================
    # CHANNEL DELETE CLEANUP
    # =====================================================

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):

        if not isinstance(channel, discord.VoiceChannel):
            return

        await remove_waiting(self.bot, channel.guild, channel.id)

        await self.cleanup_vc(
            channel.guild.id,
            channel.id,
        )

        await self.bot.db.execute(
            "DELETE FROM vc_creators WHERE guild_id=? AND channel_id=?",
            channel.guild.id,
            channel.id,
        )

    # =====================================================
    # VC COMMAND GROUP
    # =====================================================

    @commands.hybrid_group(
        name="vc",
        invoke_without_command=True,
    )
    async def vc(self, ctx):
        embed = make_embed(
            "🎙️ Voice Commands",
            (
                "`vc setup`\n"
                "`vc create [name]`\n"
                "`vc panel`\n"
                "`vc lock`\n"
                "`vc unlock`\n"
                "`vc hide`\n"
                "`vc unhide`\n"
                "`vc rename [name]`\n"
                "`vc limit [number]`\n"
                "`vc claim`\n"
                "`vc transfer @member`\n"
                "`vc kick @member`\n"
                "`vc permit @member`\n"
                "`vc reject @member`\n"
                "`vc summon @member`\n"
                "`vc guard`"
            ),
        )
        await ctx.send(embed=embed)

    @vc.command(name="setup")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_channels=True)
    async def vc_setup(self, ctx):

        # Only the person who ran the command sees this when it is used
        # as a slash command (/vc setup). With a prefix command Discord
        # cannot hide messages, so it is a normal message there.
        await ctx.send(
            embed=setup_guide_embed(),
            view=SetupGuideView(self, ctx.author.id),
            ephemeral=True,
        )

    @vc.command(name="create")
    async def vc_create(self, ctx, *, name: str = None):

        hub_id = self.bot.cfg.get_int(
            ctx.guild.id,
            "vc_hub",
        )

        hub = ctx.guild.get_channel(hub_id) if hub_id else None

        if not isinstance(hub, discord.VoiceChannel):
            return await ctx.send(
                "❌ Voice system is not configured. Run `vc setup` first."
            )

        if ctx.author.voice and ctx.author.voice.channel:
            current = ctx.author.voice.channel
            row = await get_owner(
                self.bot,
                ctx.guild.id,
                current.id,
            )

            if row and row["owner_id"] == ctx.author.id:
                if name:
                    await current.edit(name=name[:100])
                return await ctx.send(
                    f"✅ Your VC: {current.mention}"
                )

        try:
            channel = await self.create_for(
                ctx.author,
                hub,
                name,
            )
            await ctx.send(
                f"✅ Your Temporary VC has been created: {channel.mention}"
            )
        except discord.Forbidden:
            await ctx.send(
                "❌ I cannot create the VC or move you. Check my permissions."
            )
        except discord.HTTPException:
            await ctx.send("❌ Could not create your Temporary VC.")

    @vc.command(name="panel")
    async def vc_panel(self, ctx):

        setup = await get_setup(self.bot, ctx.guild.id)

        if not setup:
            return await ctx.send(
                "❌ Run `vc setup` first."
            )

        panel = ctx.guild.get_channel(
            setup["panel_channel_id"]
        )

        if not isinstance(panel, discord.TextChannel):
            return await ctx.send(
                "❌ Control Panel channel was not found. Run `vc setup` again."
            )

        await panel.send(
            embed=panel_embed(),
            view=self.panel_view,
        )

        await ctx.send(
            f"✅ Control panel sent to {panel.mention}."
        )

    @vc.command(name="lock")
    async def vc_lock(self, ctx):
        channel = await self.owned(ctx)
        if not channel:
            return

        await set_overwrite(
            channel,
            ctx.guild.default_role,
            connect=False,
        )
        await ctx.send("🔒 VC locked.")

    @vc.command(name="unlock")
    async def vc_unlock(self, ctx):
        channel = await self.owned(ctx)
        if not channel:
            return

        await set_overwrite(
            channel,
            ctx.guild.default_role,
            connect=None,
        )
        await ctx.send("🔓 VC unlocked.")

    @vc.command(name="hide")
    async def vc_hide(self, ctx):
        channel = await self.owned(ctx)
        if not channel:
            return

        await set_overwrite(
            channel,
            ctx.guild.default_role,
            view_channel=False,
        )
        await ctx.send("🙈 VC hidden.")

    @vc.command(name="unhide")
    async def vc_unhide(self, ctx):
        channel = await self.owned(ctx)
        if not channel:
            return

        await set_overwrite(
            channel,
            ctx.guild.default_role,
            view_channel=None,
        )
        await ctx.send("👀 VC visible.")

    @vc.command(name="rename")
    async def vc_rename(self, ctx, *, name: str):
        channel = await self.owned(ctx)
        if not channel:
            return

        try:
            await channel.edit(name=name[:100])
            await ctx.send("✅ VC renamed.")
        except discord.Forbidden:
            await ctx.send("❌ I cannot rename this VC.")

    @vc.command(name="limit")
    async def vc_limit(self, ctx, amount: int):
        channel = await self.owned(ctx)
        if not channel:
            return

        if not 0 <= amount <= 99:
            return await ctx.send(
                "❌ Limit must be between 0 and 99."
            )

        await channel.edit(user_limit=amount)
        await ctx.send(
            f"✅ VC limit: {amount or 'Unlimited'}"
        )

    @vc.command(name="claim")
    async def vc_claim(self, ctx):

        if not ctx.author.voice:
            return await ctx.send(
                "❌ Join a Temporary VC first."
            )

        channel = ctx.author.voice.channel

        row = await get_owner(
            self.bot,
            ctx.guild.id,
            channel.id,
        )

        if not row:
            return await ctx.send(
                "❌ This is not a Temporary VC."
            )

        if row["owner_id"] == ctx.author.id:
            return await ctx.send(
                "❌ You are already the owner."
            )

        if any(member.id == row["owner_id"] for member in channel.members):
            return await ctx.send(
                "❌ The current owner is still in this VC."
            )

        try:
            await channel.set_permissions(
                ctx.author,
                view_channel=True,
                connect=True,
                manage_channels=True,
                move_members=True,
            )

            await self.bot.db.execute(
                """
                UPDATE temp_vcs SET owner_id=?
                WHERE guild_id=? AND channel_id=?
                """,
                ctx.author.id,
                ctx.guild.id,
                channel.id,
            )

            await ctx.send(
                f"👑 {ctx.author.mention} is now the VC Owner."
            )

        except discord.Forbidden:
            await ctx.send(
                "❌ I cannot update this VC's permissions."
            )

    @vc.command(name="transfer")
    async def vc_transfer(self, ctx, member: discord.Member):

        channel = await self.owned(ctx)
        if not channel:
            return

        if member == ctx.author:
            return await ctx.send(
                "❌ You are already the owner."
            )

        if member not in channel.members:
            return await ctx.send(
                "❌ Member must be inside your VC."
            )

        try:
            await channel.set_permissions(
                ctx.author,
                manage_channels=None,
                move_members=None,
            )

            await channel.set_permissions(
                member,
                view_channel=True,
                connect=True,
                manage_channels=True,
                move_members=True,
            )

            await self.bot.db.execute(
                """
                UPDATE temp_vcs SET owner_id=?
                WHERE guild_id=? AND channel_id=?
                """,
                member.id,
                ctx.guild.id,
                channel.id,
            )

            await ctx.send(
                f"👑 {member.mention} is now the VC Owner."
            )

        except discord.Forbidden:
            await ctx.send(
                "❌ I cannot transfer ownership permissions."
            )

    @vc.command(name="kick")
    async def vc_kick(self, ctx, member: discord.Member):

        channel = await self.owned(ctx)
        if not channel:
            return

        if member == ctx.author:
            return await ctx.send(
                "❌ You cannot kick yourself."
            )

        if member not in channel.members:
            return await ctx.send(
                "❌ Member is not in your VC."
            )

        try:
            await member.move_to(
                None,
                reason=f"VC kicked by {ctx.author}",
            )
            await ctx.send(
                f"✅ {member.mention} kicked."
            )
        except discord.Forbidden:
            await ctx.send(
                "❌ I cannot move that member."
            )

    @vc.command(name="permit")
    async def vc_permit(self, ctx, member: discord.Member):

        channel = await self.owned(ctx)
        if not channel:
            return

        await channel.set_permissions(
            member,
            view_channel=True,
            connect=True,
        )

        await ctx.send(
            f"✅ {member.mention} permitted."
        )

    @vc.command(name="reject")
    async def vc_reject(self, ctx, member: discord.Member):

        channel = await self.owned(ctx)
        if not channel:
            return

        await channel.set_permissions(
            member,
            connect=False,
        )

        if member in channel.members:
            try:
                await member.move_to(
                    None,
                    reason=f"VC rejected by {ctx.author}",
                )
            except discord.HTTPException:
                pass

        await ctx.send(
            f"✅ {member.mention} rejected."
        )

    @vc.command(name="summon")
    @commands.guild_only()
    async def vc_summon(self, ctx, member: discord.Member):
        """Call a member from another voice channel into your VC"""

        voice = ctx.author.voice

        if not voice or not voice.channel:
            return await ctx.send("❌ Join a voice channel first.")

        channel = voice.channel

        if member.bot:
            return await ctx.send("❌ You cannot summon a bot.")

        if member.id == ctx.author.id:
            return await ctx.send("❌ You cannot summon yourself.")

        if not member.voice or not member.voice.channel:
            return await ctx.send(
                f"❌ {member.mention} is not in a voice channel."
            )

        if member.voice.channel.id == channel.id:
            return await ctx.send(
                f"❌ {member.mention} is already in your VC."
            )

        can_move = ctx.author.guild_permissions.move_members

        # In a Temporary VC only the owner (or staff) can summon people.
        row = await get_owner(self.bot, ctx.guild.id, channel.id)

        if row and row["owner_id"] != ctx.author.id and not can_move:
            return await ctx.send(
                "❌ Only the VC Owner can summon people into this VC."
            )

        # Blocked members cannot be summoned.
        if channel.overwrites_for(member).connect is False:
            return await ctx.send(
                f"❌ {member.mention} is blocked from this VC."
            )

        if channel.user_limit and len(channel.members) >= channel.user_limit:
            return await ctx.send("❌ Your VC is full.")

        # Staff with Move Members can move directly.
        if can_move:
            try:
                await member.move_to(
                    channel,
                    reason=f"Summoned by {ctx.author}",
                )
            except discord.HTTPException:
                return await ctx.send(
                    "❌ I could not move that member. "
                    "Check my Move Members permission."
                )

            return await ctx.send(embed=simple_embed(
                f"{member.mention} was summoned to {channel.mention}."
            ))

        # Everyone else: the member must accept first.
        view = SummonView(ctx.author, member, channel)
        view.message = await ctx.send(
            content=member.mention,
            embed=simple_embed(
                f"{ctx.author.display_name} is calling you to {channel.mention}."
            ),
            view=view,
        )

    # =====================================================
    # VC GUARD — CORE LOGIC (shared by "vcguard" and "vc guard")
    # =====================================================

    async def _guard_help(self, ctx):
        embed = guard_embed(
            ctx,
            "VC Guard",
            "Protect your voice channel. Only whitelisted members "
            "and roles can stay inside.",
        )
        embed.add_field(
            name="Commands",
            value=(
                "`vcguard add` — Enable guard on your current VC\n"
                "`vcguard remove` — Disable guard and clear the whitelist\n"
                "`vcguard allow @member / @role` — Add to the whitelist\n"
                "`vcguard revoke @member / @role` — Remove from the whitelist\n"
                "`vcguard whitelist` — View the whitelist"
            ),
            inline=False,
        )
        embed.add_field(
            name="Note",
            value="`vc guard ...` works the same as `vcguard ...`.",
            inline=False,
        )
        await ctx.send(embed=embed)

    async def _guard_add(self, ctx):

        if not ctx.author.voice or not ctx.author.voice.channel:
            return await ctx.send(embed=guard_error(
                ctx,
                "Not in a voice channel",
                "Join the voice channel you want to protect, "
                "then run `vcguard add` again.",
            ))

        channel = ctx.author.voice.channel

        existing = await get_guard_owner(self.bot, ctx.guild.id, channel.id)

        if existing:
            return await ctx.send(embed=guard_error(
                ctx,
                "Already protected",
                f"Guard is already enabled for {channel.mention}.",
            ))

        await self.bot.db.execute(
            """
            INSERT INTO vcguard_owners (guild_id, channel_id, owner_id)
            VALUES (?,?,?)
            """,
            ctx.guild.id, channel.id, ctx.author.id,
        )

        await self.bot.db.execute(
            """
            INSERT OR IGNORE INTO guarded_vcs (guild_id, channel_id)
            VALUES (?,?)
            """,
            ctx.guild.id, channel.id,
        )

        status_ok = await set_vc_status(channel, GUARD_STATUS)

        embed = guard_embed(
            ctx,
            "Guard Enabled",
            f"{channel.mention} is now protected.\n"
            "Anyone who is not whitelisted will be disconnected.",
        )
        embed.add_field(name="Owner", value=ctx.author.mention, inline=True)
        embed.add_field(name="Channel", value=channel.mention, inline=True)
        embed.add_field(
            name="Next step",
            value="Use `vcguard allow @member` or `vcguard allow @role`.",
            inline=False,
        )

        if not status_ok:
            embed.add_field(
                name="Voice status",
                value="Could not set it. Give me the "
                      "**Set Voice Channel Status** permission.",
                inline=False,
            )

        await ctx.send(embed=embed)

    async def _guard_allow(self, ctx, target):

        channel = await self.guard_owned(ctx)
        if not channel:
            return

        is_role = 1 if isinstance(target, discord.Role) else 0

        await self.bot.db.execute(
            """
            INSERT OR IGNORE INTO vcguard_whitelist
            (guild_id, channel_id, target_id, is_role)
            VALUES (?,?,?,?)
            """,
            ctx.guild.id, channel.id, target.id, is_role,
        )

        try:
            await channel.set_permissions(
                target, view_channel=True, connect=True,
            )
        except discord.Forbidden:
            pass

        embed = guard_embed(
            ctx,
            "Added to Whitelist",
            f"{target.mention} can now join {channel.mention}.",
        )

        if not is_role:
            embed.set_thumbnail(url=target.display_avatar.url)

        await ctx.send(embed=embed)

    async def _guard_revoke(self, ctx, target):

        channel = await self.guard_owned(ctx)
        if not channel:
            return

        is_role = 1 if isinstance(target, discord.Role) else 0

        await self.bot.db.execute(
            """
            DELETE FROM vcguard_whitelist
            WHERE guild_id=? AND channel_id=? AND target_id=? AND is_role=?
            """,
            ctx.guild.id, channel.id, target.id, is_role,
        )

        try:
            await channel.set_permissions(
                target, view_channel=None, connect=None,
            )
        except discord.Forbidden:
            pass

        embed = guard_embed(
            ctx,
            "Removed from Whitelist",
            f"{target.mention} was removed from the whitelist of "
            f"{channel.mention}.",
        )

        if not is_role:
            embed.set_thumbnail(url=target.display_avatar.url)

        await ctx.send(embed=embed)

    async def _guard_whitelist(self, ctx):

        channel = await self.guard_owned(ctx)
        if not channel:
            return

        owner_row = await get_guard_owner(self.bot, ctx.guild.id, channel.id)

        rows = await self.bot.db.fetchall(
            """
            SELECT target_id, is_role FROM vcguard_whitelist
            WHERE guild_id=? AND channel_id=?
            """,
            ctx.guild.id, channel.id,
        )

        members = []
        roles = []

        for row in rows:
            if row["is_role"]:
                role = ctx.guild.get_role(row["target_id"])
                if role:
                    roles.append(role.mention)
            else:
                members.append(f"<@{row['target_id']}>")

        embed = guard_embed(
            ctx,
            "Whitelist",
            f"Access list for {channel.mention}",
        )
        embed.add_field(
            name="Owner",
            value=f"<@{owner_row['owner_id']}>",
            inline=False,
        )
        embed.add_field(
            name=f"Members ({len(members)})",
            value=fit_field(members),
            inline=True,
        )
        embed.add_field(
            name=f"Roles ({len(roles)})",
            value=fit_field(roles),
            inline=True,
        )

        await ctx.send(embed=embed)

    async def _guard_remove(self, ctx):

        channel = await self.guard_owned(ctx)
        if not channel:
            return

        for table in ("vcguard_owners", "vcguard_whitelist", "guarded_vcs"):
            await self.bot.db.execute(
                f"DELETE FROM {table} WHERE guild_id=? AND channel_id=?",
                ctx.guild.id, channel.id,
            )

        await set_vc_status(channel, None)

        await ctx.send(embed=guard_embed(
            ctx,
            "Guard Disabled",
            f"{channel.mention} is no longer protected.\n"
            "The whitelist has been cleared.",
        ))

    # =====================================================
    # VC GUARD COMMANDS:  vcguard ...
    # =====================================================

    @commands.hybrid_group(
        name="vcguard",
        aliases=["vcg"],
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def vcguard(self, ctx):
        await self._guard_help(ctx)

    @vcguard.command(name="add")
    async def vcguard_add(self, ctx):
        await self._guard_add(ctx)

    @vcguard.command(name="remove")
    async def vcguard_remove(self, ctx):
        await self._guard_remove(ctx)

    @vcguard.command(name="allow", aliases=["allowuser", "allowrole"])
    async def vcguard_allow(self, ctx, target: Union[discord.Member, discord.Role]):
        await self._guard_allow(ctx, target)

    @vcguard.command(name="revoke", aliases=["revokerole"])
    async def vcguard_revoke(self, ctx, target: Union[discord.Member, discord.Role]):
        await self._guard_revoke(ctx, target)

    @vcguard.command(name="whitelist")
    async def vcguard_whitelist(self, ctx):
        await self._guard_whitelist(ctx)

    # =====================================================
    # VC GUARD COMMANDS:  vc guard ...  (same as vcguard)
    # =====================================================

    @vc.group(name="guard", invoke_without_command=True)
    @commands.guild_only()
    async def vc_guard(self, ctx):
        await self._guard_help(ctx)

    @vc_guard.command(name="add")
    async def vc_guard_add(self, ctx):
        await self._guard_add(ctx)

    @vc_guard.command(name="remove")
    async def vc_guard_remove(self, ctx):
        await self._guard_remove(ctx)

    @vc_guard.command(name="allow", aliases=["allowuser", "allowrole"])
    async def vc_guard_allow(self, ctx, target: Union[discord.Member, discord.Role]):
        await self._guard_allow(ctx, target)

    @vc_guard.command(name="revoke", aliases=["revokerole"])
    async def vc_guard_revoke(self, ctx, target: Union[discord.Member, discord.Role]):
        await self._guard_revoke(ctx, target)

    @vc_guard.command(name="whitelist")
    async def vc_guard_whitelist(self, ctx):
        await self._guard_whitelist(ctx)


# =========================================================
# EXTENSION SETUP
# =========================================================

async def setup(bot):
    await bot.add_cog(Voice(bot))