import json
import logging
import os
from typing import Literal, Optional

import discord
from discord.ext import commands

from core import embeds
from core.config import DB_PATH
from core.utils import fill, group_help

log = logging.getLogger("amythical")

IMG_DIR = os.path.join(os.path.dirname(DB_PATH) or ".", "welcome")
EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

DEFAULT_TEXT = "{user} Welcome to **{server}**!"
DEFAULT_TITLE = "Welcome to {server}!"
DEFAULT_DESC = "Hello {user}, Welcome to your new family.\n\nMake sure to check the rules channel."
DEFAULT_FOOTER = "Member #{count} • {server} Welcome"
AUTODEL_STEPS = [0, 60, 300, 1800, 3600]

PLACEHOLDERS = ("`{user}` mention • `{name}` display name • `{username}` username • "
                "`{server}` server name • `{count}` member number • `{id}` user ID")


def fmt_del(sec: int) -> str:
    if not sec:
        return "Off"
    return f"{sec // 3600}h" if sec >= 3600 else f"{sec // 60}m"


def parse_buttons(raw: str):
    """'Label | https://link' per line -> ([[label, url], ...], error)"""
    out = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        label, sep, url = line.partition("|")
        label, url = label.strip(), url.strip()
        if not sep or not label or not url.startswith(("http://", "https://")):
            return None, f"Bad line: `{line[:40]}` — use `Label | https://link`"
        out.append([label[:80], url])
    if len(out) > 5:
        return None, "Maximum 5 buttons."
    return out, None


# ====================== PANEL UI ======================
class PanelModal(discord.ui.Modal):
    def __init__(self, panel, title, inputs, apply):
        super().__init__(title=title)
        self.panel, self.inputs, self.apply = panel, inputs, apply
        for i in inputs:
            self.add_item(i)

    async def on_submit(self, interaction):
        err = self.apply({i.custom_id: (i.value or "").strip() for i in self.inputs})
        if err:
            return await interaction.response.send_message(f"❌ {err}", ephemeral=True)
        await self.panel.refresh(interaction)


def ti(label, key, default="", style=discord.TextStyle.short, max_length=200, required=False, placeholder=None):
    return discord.ui.TextInput(label=label[:45], custom_id=key, default=default[:max_length] or None,
                                style=style, max_length=max_length, required=required, placeholder=placeholder)


class WelcomePanel(discord.ui.View):
    def __init__(self, cog, ctx):
        super().__init__(timeout=900)
        self.cog, self.ctx = cog, ctx
        self.s = cog.load_settings(ctx.guild)
        self.dirty = False
        self.message = None
        self._links = []

    # ----- plumbing -----
    async def interaction_check(self, interaction):
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("This panel belongs to someone else — run `welcome panel` yourself.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    def info_embed(self):
        """Compact status box: plain text, no emojis, no fields."""
        s, g = self.s, self.ctx.guild
        ch = g.get_channel(s["channel"]) if s["channel"] else None
        status = "ON" if s["on"] == "1" else "OFF"
        mode = "Rich Embed" if s["mode"] == "embed" else "Text only"
        saved = "Unsaved changes" if self.dirty else "Saved"
        return discord.Embed(
            title="Welcome Panel",
            color=embeds.BRAND_COLOR,
            description=(
                f"**Status:** `{status}` • **Channel:** {ch.mention if ch else '`Not set`'}\n"
                f"**Mode:** `{mode}` • **Auto-delete:** `{fmt_del(s['autodel'])}`\n"
                f"**Link buttons:** `{len(s['buttons'])}` • **State:** `{saved}`"
            ),
        )

    def sync(self):
        s = self.s
        self.b_mode.label = "Mode: Rich Embed" if s["mode"] == "embed" else "Mode: Text Only"
        self.b_buttons.label = f"Buttons ({len(s['buttons'])})"
        self.b_autodel.label = f"Auto-Del: {fmt_del(s['autodel'])}"
        on = s["on"] == "1"
        self.b_status.label = "Welcome: ON" if on else "Welcome: OFF"
        self.b_status.style = discord.ButtonStyle.success if on else discord.ButtonStyle.secondary
        g = self.ctx.guild
        ch = g.get_channel(s["channel"]) if s["channel"] else None
        self.channel_select.placeholder = f"Channel: #{ch.name}" if ch else "Select Welcome Announcement Channel…"
        for it in self._links:
            self.remove_item(it)
        self._links = []
        for label, url in s["buttons"][:5]:
            b = discord.ui.Button(label=label, url=url, row=4)
            self.add_item(b)
            self._links.append(b)

    async def render(self):
        content, _embed, _file = self.cog.build_from(self.ctx.author, self.s)
        self.sync()
        # Only the status box is shown; the full preview is sent by "Send Test".
        return content, [self.info_embed()], []

    async def autosave(self):
        """Save current panel settings to the database right away."""
        try:
            await self.cog.save_settings(self.ctx.guild, self.s)
            self.dirty = False
            return True
        except Exception:
            log.exception("Welcome auto-save failed")
            self.dirty = True
            return False

    async def refresh(self, interaction, dirty=True):
        ok = True
        if dirty:
            # every change is saved immediately so the join event always sees the latest settings
            ok = await self.autosave()
        content, embs, files = await self.render()
        await interaction.response.edit_message(
            content=content, embeds=embs, attachments=files, view=self,
            allowed_mentions=discord.AllowedMentions.none())
        if not ok:
            await interaction.followup.send("❌ Auto-save failed. Check the bot console for the error.", ephemeral=True)

    # ----- row 0: channel -----
    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text],
                       placeholder="Select Welcome Announcement Channel…", row=0)
    async def channel_select(self, interaction, select):
        self.s["channel"] = select.values[0].id
        await self.refresh(interaction)

    # ----- row 1 -----
    @discord.ui.button(label="Mode: Rich Embed", style=discord.ButtonStyle.primary, row=1)
    async def b_mode(self, interaction, button):
        self.s["mode"] = "text" if self.s["mode"] == "embed" else "embed"
        await self.refresh(interaction)

    @discord.ui.button(label="Message Text", style=discord.ButtonStyle.secondary, row=1)
    async def b_text(self, interaction, button):
        def apply(v):
            self.s["text"] = v["text"] or "off"

        await interaction.response.send_modal(PanelModal(self, "Message text", [
            ti("Text above the embed ('off' = hide)", "text", self.s["text"], discord.TextStyle.paragraph, 1000,
               placeholder="{user} Welcome to **{server}**!")], apply))

    @discord.ui.button(label="Title & Desc", style=discord.ButtonStyle.secondary, row=1)
    async def b_title(self, interaction, button):
        def apply(v):
            self.s["title"] = v["title"] or DEFAULT_TITLE
            self.s["desc"] = v["desc"] or DEFAULT_DESC

        await interaction.response.send_modal(PanelModal(self, "Title & description", [
            ti("Title", "title", self.s["title"], max_length=200),
            ti("Description (\\n = new line)", "desc", self.s["desc"], discord.TextStyle.paragraph, 2000)], apply))

    @discord.ui.button(label="Color & Media", style=discord.ButtonStyle.secondary, row=1)
    async def b_media(self, interaction, button):
        def apply(v):
            if v["color"] and embeds.parse_color(v["color"]) is None:
                return "Colour must be a hex code like `#00FFAA`."
            if v["image"] and not v["image"].startswith(("http://", "https://")):
                return "Banner must be an image link starting with https://"
            if v["thumb"].lower() not in ("on", "off", ""):
                return "Thumbnail must be `on` or `off`."
            self.s["color"] = f"{embeds.parse_color(v['color']):06X}" if v["color"] else ""
            if v["image"]:
                self.s["image_url"], self.s["image_file"] = v["image"], None
            elif not self.s["image_file"]:
                self.s["image_url"] = ""
            self.s["thumb"] = "0" if v["thumb"].lower() == "off" else "1"

        await interaction.response.send_modal(PanelModal(self, "Colour & media", [
            ti("Colour (hex, empty = server colour)", "color", self.s["color"] and f"#{self.s['color']}", placeholder="#00FFAA"),
            ti("Banner image link (upload: welcome image)", "image", self.s["image_url"], max_length=500,
               placeholder="https://..."),
            ti("Avatar thumbnail (on/off)", "thumb", "on" if self.s["thumb"] == "1" else "off", max_length=3)], apply))

    @discord.ui.button(label="Author & Footer", style=discord.ButtonStyle.secondary, row=1)
    async def b_footer(self, interaction, button):
        def apply(v):
            if v["author"].lower() not in ("on", "off", ""):
                return "Author line must be `on` or `off`."
            self.s["footer"] = v["footer"] or DEFAULT_FOOTER
            self.s["author"] = "0" if v["author"].lower() == "off" else "1"

        await interaction.response.send_modal(PanelModal(self, "Author & footer", [
            ti("Footer text", "footer", self.s["footer"], max_length=200),
            ti("Show member name on top (on/off)", "author", "on" if self.s["author"] == "1" else "off", max_length=3)], apply))

    # ----- row 2 -----
    @discord.ui.button(label="Buttons (0)", style=discord.ButtonStyle.secondary, row=2)
    async def b_buttons(self, interaction, button):
        def apply(v):
            btns, err = parse_buttons(v["btns"])
            if err:
                return err
            self.s["buttons"] = btns

        current = "\n".join(f"{a} | {b}" for a, b in self.s["buttons"])
        await interaction.response.send_modal(PanelModal(self, "Link buttons", [
            ti("One per line: Label | https://link", "btns", current, discord.TextStyle.paragraph, 1000,
               placeholder="Rules | https://discord.com/channels/...")], apply))

    @discord.ui.button(label="Auto-Del: Off", style=discord.ButtonStyle.secondary, row=2)
    async def b_autodel(self, interaction, button):
        i = AUTODEL_STEPS.index(self.s["autodel"]) if self.s["autodel"] in AUTODEL_STEPS else 0
        self.s["autodel"] = AUTODEL_STEPS[(i + 1) % len(AUTODEL_STEPS)]
        await self.refresh(interaction)

    @discord.ui.button(label="Save", style=discord.ButtonStyle.primary, row=2)
    async def b_save(self, interaction, button):
        ok = await self.autosave()
        await self.refresh(interaction, dirty=False)
        s, g = self.s, self.ctx.guild
        if ok:
            ch = g.get_channel(s["channel"]) if s["channel"] else None
            on = s["on"] == "1"
            e = discord.Embed(
                title="Settings Saved",
                color=embeds.BRAND_COLOR,
                description=(
                    f"**Status:** `{'ON' if on else 'OFF'}` • **Channel:** {ch.mention if ch else '`Not set`'}\n"
                    f"**Mode:** `{'Rich Embed' if s['mode'] == 'embed' else 'Text only'}` • "
                    f"**Auto-delete:** `{fmt_del(s['autodel'])}`"
                ),
            )
        else:
            e = discord.Embed(
                title="Save Failed",
                color=embeds.BRAND_COLOR,
                description="Something went wrong. Check the bot console for the error.",
            )
        await interaction.followup.send(embed=e, ephemeral=True)

    @discord.ui.button(label="Send Test", style=discord.ButtonStyle.success, row=2)
    async def b_test(self, interaction, button):
        ch = interaction.guild.get_channel(self.s["channel"]) if self.s["channel"] else interaction.channel
        await interaction.response.defer(ephemeral=True)
        try:
            await ch.send(**self.cog.message_kwargs(interaction.user, self.s))
        except discord.HTTPException as e:
            return await interaction.followup.send(f"❌ Couldn't send in {ch.mention}: {e}", ephemeral=True)
        await interaction.followup.send(f"Test welcome sent in {ch.mention}.", ephemeral=True)

    @discord.ui.button(label="Placeholders", style=discord.ButtonStyle.secondary, row=2)
    async def b_placeholders(self, interaction, button):
        e = discord.Embed(title="Placeholders", color=embeds.BRAND_COLOR, description=(
            "Use these in any text field:\n\n"
            "`{user}` → mention the new member\n`{name}` → display name\n`{username}` → username\n"
            "`{server}` → server name\n`{count}` → member number (e.g. 1015)\n`{id}` → user ID\n\n"
            "Channel link: put `<#CHANNEL_ID>` in the text (right-click channel → Copy Channel ID).\n"
            "New line: write `\\n`."))
        await interaction.response.send_message(embed=e, ephemeral=True)

    # ----- row 3 -----
    @discord.ui.button(label="Reset", style=discord.ButtonStyle.danger, row=3)
    async def b_reset(self, interaction, button):
        self.s = self.cog.defaults(channel=self.s["channel"], on=self.s["on"])
        await self.refresh(interaction)

    @discord.ui.button(label="Welcome: OFF", style=discord.ButtonStyle.secondary, row=3)
    async def b_status(self, interaction, button):
        self.s["on"] = "0" if self.s["on"] == "1" else "1"
        await self.refresh(interaction)


# ====================== COG ======================
class Welcome(commands.Cog):
    emoji = "👋"
    desc = "Welcome panel: embed, banner, buttons, auto-delete"

    def __init__(self, bot):
        self.bot = bot

    # ---------- settings ----------
    def defaults(self, channel=None, on="0"):
        return {"on": on, "channel": channel, "mode": "embed", "text": DEFAULT_TEXT, "title": DEFAULT_TITLE,
                "desc": DEFAULT_DESC, "footer": DEFAULT_FOOTER, "color": "", "thumb": "1", "author": "1",
                "image_url": "", "image_file": None, "buttons": [], "autodel": 0}

    def load_settings(self, g):
        c, d = self.bot.cfg, self.defaults()
        try:
            buttons = json.loads(c.get(g.id, "wl_buttons", "[]"))
        except ValueError:
            buttons = []
        path = c.get(g.id, "wl_image_file")
        try:
            autodel = int(c.get(g.id, "wl_autodel", "0") or 0)
        except ValueError:
            autodel = 0
        return {
            "on": str(c.get(g.id, "wl_on", "0")), "channel": c.get_int(g.id, "wl_channel"),
            "mode": c.get(g.id, "wl_mode", d["mode"]), "text": c.get(g.id, "wl_text", d["text"]),
            "title": c.get(g.id, "wl_title", d["title"]), "desc": c.get(g.id, "wl_desc", d["desc"]),
            "footer": c.get(g.id, "wl_footer", d["footer"]), "color": c.get(g.id, "wl_color", ""),
            "thumb": c.get(g.id, "wl_thumb", "1"), "author": c.get(g.id, "wl_author", "1"),
            "image_url": c.get(g.id, "wl_image_url", ""),
            "image_file": path if path and os.path.exists(path) else None,
            "buttons": buttons, "autodel": autodel,
        }

    async def save_settings(self, g, s):
        c = self.bot.cfg
        # channel + on/off first, they matter most for the join event
        if s["channel"]:
            await c.set(g.id, "wl_channel", s["channel"])
        await c.set(g.id, "wl_on", str(s["on"]))
        for key, val in (("wl_mode", s["mode"]), ("wl_text", s["text"]), ("wl_title", s["title"]),
                         ("wl_desc", s["desc"]), ("wl_footer", s["footer"]), ("wl_thumb", s["thumb"]),
                         ("wl_author", s["author"]), ("wl_buttons", json.dumps(s["buttons"])),
                         ("wl_autodel", str(s["autodel"]))):
            await c.set(g.id, key, val)
        for key, val in (("wl_color", s["color"]), ("wl_image_url", s["image_url"])):
            if val:
                await c.set(g.id, key, val)
            else:
                await c.delete(g.id, key)
        old = c.get(g.id, "wl_image_file")
        if s["image_file"]:
            await c.set(g.id, "wl_image_file", s["image_file"])
        else:
            if old and os.path.exists(old):
                os.remove(old)
            await c.delete(g.id, "wl_image_file")

    # ---------- building the message ----------
    def build_from(self, member, s):
        """Returns (content, embed or None, file or None)."""
        g = member.guild
        vals = dict(user=member.mention, name=member.display_name, username=member.name,
                    server=g.name, count=g.member_count, id=member.id)

        def f(t):
            return fill(t, **vals).replace("\\n", "\n")

        content = None if s["text"].lower() == "off" else f(s["text"])
        if s["mode"] == "text":
            return (content or f(DEFAULT_TEXT)), None, None

        color = (embeds.parse_color(s["color"]) if s["color"] else None) \
            or embeds.parse_color(self.bot.cfg.get(g.id, "embed_color", "")) or embeds.BRAND_COLOR
        e = discord.Embed(title=f(s["title"])[:256], description=f(s["desc"])[:4000], color=color)
        if s["author"] == "1":
            e.set_author(name=member.display_name[:256], icon_url=member.display_avatar.url)
        if s["thumb"] == "1":
            e.set_thumbnail(url=member.display_avatar.url)
        e.set_footer(text=f(s["footer"])[:2000], icon_url=g.icon.url if g.icon else None)
        file = None
        if s["image_file"] and os.path.exists(s["image_file"]):
            ext = os.path.splitext(s["image_file"])[1]
            file = discord.File(s["image_file"], filename=f"welcome{ext}")
            e.set_image(url=f"attachment://welcome{ext}")
        elif s["image_url"]:
            e.set_image(url=s["image_url"])
        return content, e, file

    def message_kwargs(self, member, s):
        content, e, file = self.build_from(member, s)
        kw = {"allowed_mentions": discord.AllowedMentions(users=True)}
        if content:
            kw["content"] = content
        if e:
            kw["embed"] = e
        if file:
            kw["file"] = file
        if s["buttons"]:
            view = discord.ui.View(timeout=None)
            for label, url in s["buttons"][:5]:
                view.add_item(discord.ui.Button(label=label, url=url))
            kw["view"] = view
        if s["autodel"]:
            kw["delete_after"] = s["autodel"]
        return kw

    # ---------- event ----------
    @commands.Cog.listener()
    async def on_member_join(self, member):
        g = member.guild
        s = self.load_settings(g)
        if member.bot or s["on"] != "1":
            return
        ch = g.get_channel(s["channel"]) if s["channel"] else None
        if not ch:
            log.warning("Welcome is ON in %s but the channel is not set or not found", g)
            return
        try:
            await ch.send(**self.message_kwargs(member, s))
        except discord.HTTPException:
            log.exception("Could not send welcome message in %s", g)

    # ---------- commands ----------
    @commands.hybrid_group(name="welcome", invoke_without_command=True, fallback="help")
    @commands.has_permissions(manage_guild=True)
    async def welcome(self, ctx):
        """Customize the welcome message for new members"""
        await group_help(ctx)

    @welcome.command(name="panel", aliases=["setup", "dashboard"])
    @commands.has_permissions(manage_guild=True)
    async def panel(self, ctx):
        """Open the interactive welcome panel (changes save automatically)"""
        view = WelcomePanel(self, ctx)
        content, embs, files = await view.render()
        kw = {"embeds": embs, "view": view, "allowed_mentions": discord.AllowedMentions.none()}
        if content:
            kw["content"] = content
        if files:
            kw["files"] = files
        view.message = await ctx.send(**kw)

    @welcome.command(name="image")
    @commands.has_permissions(manage_guild=True)
    async def image(self, ctx, url: Optional[str] = None, file: Optional[discord.Attachment] = None):
        """Set the big banner: image link, or upload a file ('remove' to delete)"""
        g = ctx.guild
        if file is None and ctx.interaction is None and ctx.message.attachments:
            file = ctx.message.attachments[0]

        if file is not None:
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in EXTS or not (file.content_type or "").startswith("image/"):
                return await embeds.fail(ctx, "Please upload a PNG, JPG, GIF or WEBP image.")
            if file.size > 8 * 1024 * 1024:
                return await embeds.fail(ctx, "Image is too big (max 8 MB).")
            os.makedirs(IMG_DIR, exist_ok=True)
            old = self.bot.cfg.get(g.id, "wl_image_file")
            path = os.path.join(IMG_DIR, f"{g.id}{ext}")
            await file.save(path)
            if old and old != path and os.path.exists(old):
                os.remove(old)
            await self.bot.cfg.set(g.id, "wl_image_file", path)
            await self.bot.cfg.delete(g.id, "wl_image_url")
            return await embeds.ok(ctx, "Banner saved (stored by the bot, it won't expire). Open `welcome panel` to see it.")

        if url and url.lower() == "remove":
            old = self.bot.cfg.get(g.id, "wl_image_file")
            if old and os.path.exists(old):
                os.remove(old)
            await self.bot.cfg.delete(g.id, "wl_image_file")
            await self.bot.cfg.delete(g.id, "wl_image_url")
            return await embeds.ok(ctx, "Banner removed.")

        if url and url.startswith("http"):
            await self.bot.cfg.set(g.id, "wl_image_url", url)
            await self.bot.cfg.delete(g.id, "wl_image_file")
            return await embeds.ok(ctx, "Banner link saved. Use `welcome test` to check it loads.")

        await embeds.fail(ctx, "Give an image link (https://...), upload an image file, or type `remove`.")

    @welcome.command(name="channel")
    @commands.has_permissions(manage_guild=True)
    async def channel(self, ctx, channel: discord.TextChannel):
        """Quickly set the welcome channel (also turns welcome ON)"""
        await self.bot.cfg.set(ctx.guild.id, "wl_channel", channel.id)
        await self.bot.cfg.set(ctx.guild.id, "wl_on", "1")
        await embeds.ok(ctx, f"New members will be welcomed in {channel.mention}. Welcome is **ON**.")

    @welcome.command(name="toggle")
    @commands.has_permissions(manage_guild=True)
    async def toggle(self, ctx):
        """Turn the welcome message on or off"""
        on = self.bot.cfg.get(ctx.guild.id, "wl_on") != "1"
        await self.bot.cfg.set(ctx.guild.id, "wl_on", "1" if on else "0")
        await embeds.ok(ctx, f"Welcome message is now **{'ON' if on else 'OFF'}**.")

    @welcome.command(name="test")
    @commands.has_permissions(manage_guild=True)
    async def test(self, ctx):
        """Preview the saved welcome message using yourself as the new member"""
        await ctx.send(**self.message_kwargs(ctx.author, self.load_settings(ctx.guild)))

    @welcome.command(name="show")
    @commands.has_permissions(manage_guild=True)
    async def show(self, ctx):
        """Show the saved welcome settings and placeholders"""
        g, s = ctx.guild, self.load_settings(ctx.guild)
        ch = g.get_channel(s["channel"]) if s["channel"] else None
        lines = [
            f"**Status:** {'ON' if s['on'] == '1' else 'OFF'} • **Channel:** {ch.mention if ch else 'not set'}",
            f"**Mode:** {s['mode']} • **Auto-delete:** {fmt_del(s['autodel'])} • **Buttons:** {len(s['buttons'])}",
            f"**Text:** {s['text']}", f"**Title:** {s['title']}", f"**Description:** {s['desc']}",
            f"**Footer:** {s['footer']}",
            f"**Banner:** {'uploaded file' if s['image_file'] else (s['image_url'] or 'none')}",
            "", f"**Placeholders:** {PLACEHOLDERS}",
        ]
        await embeds.info(ctx, "\n".join(lines)[:4000], "Welcome settings")

    @welcome.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    async def reset(self, ctx):
        """Reset the saved welcome design to default (channel + on/off stay)"""
        g = ctx.guild
        s = self.load_settings(g)
        await self.save_settings(g, self.defaults(channel=s["channel"], on=s["on"]))
        await embeds.ok(ctx, "Welcome design reset to default.")


async def setup(bot):
    await bot.add_cog(Welcome(bot))