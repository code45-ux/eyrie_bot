import logging
from typing import Optional

import discord
from discord.ext import commands

from core import embeds

log = logging.getLogger("amythical")

# Optional link buttons under the message. Leave "" to hide a button.
SUPPORT_URL = ""   # e.g. "https://discord.gg/yourserver"
INVITE_URL = ""    # e.g. your bot invite link


class Invite(commands.Cog):
    emoji = "💌"
    desc = "Sends a thank-you message when the bot is added to a server"

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        print("[Invite] cog loaded")

    # ---------- helpers ----------
    async def get_owner(self, guild: discord.Guild) -> Optional[discord.abc.User]:
        if guild.owner:
            return guild.owner
        try:
            return await self.bot.fetch_user(guild.owner_id)
        except discord.HTTPException:
            return None

    async def find_inviter(self, guild: discord.Guild) -> Optional[discord.abc.User]:
        """Who added the bot? Audit log first, server owner as fallback."""
        me = guild.me
        if me and me.guild_permissions.view_audit_log:
            try:
                async for entry in guild.audit_logs(limit=10, action=discord.AuditLogAction.bot_add):
                    if entry.target and entry.target.id == self.bot.user.id:
                        return entry.user
            except discord.HTTPException as e:
                print(f"[Invite] audit log read failed: {e}")
        return await self.get_owner(guild)

    def build_embed(self, guild: discord.Guild) -> discord.Embed:
        name = self.bot.user.display_name
        e = discord.Embed(
            title=f"Thanks for adding {name}!",
            color=embeds.BRAND_COLOR,
            description=(
                f"**{name}** is now in **{guild.name}**. Here is how to get started:\n\n"
                "**Help menu:** `/help`\n"
                "**Welcome messages:** `/welcome panel`\n"
                "**Server management:** use the commands in the help menu\n\n"
                "Make sure my role is above the roles I need to manage, "
                "and that I can see the channels I should work in."
            ),
        )
        e.set_thumbnail(url=self.bot.user.display_avatar.url)
        e.set_footer(text=f"{name} • Setup guide")
        return e

    def build_view(self) -> Optional[discord.ui.View]:
        if not (SUPPORT_URL or INVITE_URL):
            return None
        view = discord.ui.View(timeout=None)
        if SUPPORT_URL:
            view.add_item(discord.ui.Button(label="Support Server", url=SUPPORT_URL))
        if INVITE_URL:
            view.add_item(discord.ui.Button(label="Invite Me", url=INVITE_URL))
        return view

    def message_kwargs(self, guild) -> dict:
        kw = {"embed": self.build_embed(guild)}
        view = self.build_view()
        if view:
            kw["view"] = view
        return kw

    async def send_dm(self, user, guild) -> bool:
        try:
            await user.send(**self.message_kwargs(guild))
            print(f"[Invite] DM sent to {user}")
            return True
        except discord.HTTPException as e:
            print(f"[Invite] DM to {user} failed: {e}")
            return False

    async def send_in_server(self, guild) -> bool:
        """Last resort: post in the system channel or the first channel the bot can write in."""
        me = guild.me
        channels = [guild.system_channel] + list(guild.text_channels)
        for ch in channels:
            if not ch:
                continue
            perms = ch.permissions_for(me)
            if perms.send_messages and perms.embed_links:
                try:
                    await ch.send(**self.message_kwargs(guild))
                    print(f"[Invite] message sent in #{ch.name}")
                    return True
                except discord.HTTPException as e:
                    print(f"[Invite] send in #{ch.name} failed: {e}")
        return False

    # ---------- event ----------
    @commands.Cog.listener()
    async def on_guild_join(self, guild):
        print(f"[Invite] joined {guild.name} ({guild.id})")
        try:
            inviter = await self.find_inviter(guild)
            print(f"[Invite] inviter: {inviter}")
            sent = False
            if inviter:
                sent = await self.send_dm(inviter, guild)
            if not sent:
                owner = await self.get_owner(guild)
                if owner and (not inviter or owner.id != inviter.id):
                    sent = await self.send_dm(owner, guild)
            if not sent:
                sent = await self.send_in_server(guild)
            if not sent:
                print(f"[Invite] could not send any message for {guild.name}")
        except Exception:
            log.exception("Invite on_guild_join crashed")

    # ---------- test command ----------
    @commands.command(name="invitetest", hidden=True)
    @commands.has_permissions(administrator=True)
    async def invitetest(self, ctx):
        """Send yourself the invite message to preview it"""
        if not ctx.guild:
            return
        if await self.send_dm(ctx.author, ctx.guild):
            await ctx.send("Sent you a DM.")
        else:
            await ctx.send("I couldn't DM you. Open your DMs for this server and try again.")


async def setup(bot):
    await bot.add_cog(Invite(bot))