"""cogs/steal.py - steal emojis / stickers / images into the current server.

Usage:
  ?steal :emoji:                 (custom emoji in the message)
  ?steal https://site/pic.png    (direct image link)
  ?steal  + attach an image
  reply to any message with ?steal (grabs its emojis, stickers, attachments)
"""
from __future__ import annotations

import asyncio
import io
import re
from dataclasses import dataclass

import aiohttp
import discord
from discord.ext import commands

try:
    from core import icons
except ImportError:  # icons module not installed yet -> buttons just show text
    icons = None

EMBED_COLOR = 0xFFFFFF  # white, matches the rest of the bot
EMOJI_RE = re.compile(r"<(a?):(\w{2,32}):(\d{15,25})>")
URL_RE = re.compile(r"https?://[^\s<>]+")
MAX_BYTES = 8 * 1024 * 1024
EMOJI_MAX_BYTES = 256 * 1024    # Discord emoji size limit
STICKER_MAX_BYTES = 512 * 1024  # Discord sticker size limit
EMOJI_SIZES = (128, 96, 64, 48)
STICKER_SIZES = (320, 256, 192, 128)

# White button icons (uploaded by `?setupicons`). Until then buttons just show plain text.
E = {
    k: (icons.get(f"st_{k}") if icons else None)
    for k in ("prev", "next", "emoji", "sticker", "all", "cancel")
}


@dataclass
class Item:
    name: str
    url: str
    kind: str          # "Custom Emoji" | "Sticker" | "Image"
    animated: bool = False
    lottie: bool = False

    @property
    def type_text(self) -> str:
        return f"{self.kind} · {'Animated' if self.animated else 'Static'}"


def clean_name(name: str, limit: int = 32) -> str:
    name = re.sub(r"\W+", "_", name).strip("_") or "stolen"
    if len(name) < 2:
        name += "_x"
    return name[:limit]


def sniff_ext(data: bytes):
    """Real file type from the first bytes: 'png', 'gif' or None (webp / jpeg / unknown)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


def convert_image(data: bytes, sizes: tuple, max_bytes: int, animated_as_gif: bool) -> tuple[bytes, str]:
    """Re-encode any image (PNG / APNG / GIF / WebP / JPEG) into a clean full square file.

    Returns (bytes, extension). Tries the sizes in order until the file fits max_bytes.
    animated_as_gif=True  -> animated images always become GIF (needed for animated emojis)
    animated_as_gif=False -> GIF stays GIF, other animated images become APNG (stickers)
    """
    try:
        from PIL import Image, ImageSequence, ImageOps
    except ImportError:
        print("[Steal] Pillow is not installed - run: pip install pillow")
        ext = sniff_ext(data)
        if ext and len(data) <= max_bytes:
            return data, ext  # already a valid PNG/GIF, upload as-is
        raise ValueError("Pillow is needed to convert this image (pip install pillow)")

    im = Image.open(io.BytesIO(data))
    src_format = im.format
    animated = bool(getattr(im, "is_animated", False)) and getattr(im, "n_frames", 1) > 1
    print(f"[Steal] converting {src_format} {im.size} animated={animated}")

    def fit(frame, size):
        # center-crop to a full square, no empty space around the image
        return ImageOps.fit(frame.convert("RGBA"), (size, size), Image.LANCZOS, centering=(0.5, 0.5))

    result = (data, sniff_ext(data) or "png")

    if not animated:
        for size in sizes:
            out = io.BytesIO()
            fit(im, size).save(out, format="PNG", optimize=True)
            result = (out.getvalue(), "png")
            if len(result[0]) <= max_bytes:
                break
        return result

    raw_frames, durations = [], []
    for f in ImageSequence.Iterator(im):
        durations.append(f.info.get("duration", 50) or 50)
        raw_frames.append(f.copy())

    use_gif = animated_as_gif or src_format == "GIF"
    for size in sizes:
        frames = [fit(f, size) for f in raw_frames]
        out = io.BytesIO()
        if use_gif:
            frames[0].save(out, format="GIF", save_all=True, append_images=frames[1:],
                           duration=durations, loop=0, disposal=2)
            result = (out.getvalue(), "gif")
        else:
            frames[0].save(out, format="PNG", save_all=True, append_images=frames[1:],
                           duration=durations, loop=0)
            result = (out.getvalue(), "png")
        if len(result[0]) <= max_bytes:
            break
    return result


class StealView(discord.ui.View):
    def __init__(self, cog: "Steal", ctx: commands.Context, items: list[Item]):
        super().__init__(timeout=120)
        self.cog, self.ctx, self.items = cog, ctx, items
        self.index = 0
        self.results: list[str] = []
        self.message: discord.Message | None = None
        self._sync_buttons()

    # ---------- embed ----------
    def build_embed(self, footer: str | None = None, show_emoji: bool = True) -> discord.Embed:
        item = self.items[self.index]
        e = discord.Embed(title="Steal", color=EMBED_COLOR)
        e.description = (
            f"**Item {self.index + 1}** of {len(self.items)}\n"
            f"**Name:** `{item.name}`\n"
            f"**Type:** {item.type_text}"
        )
        e.set_thumbnail(url=item.url)
        if self.results:
            lines = self.results[-8:]
            if not show_emoji:
                # hide the emoji for now so the client doesn't cache a broken image
                lines = [EMOJI_RE.sub("", r).strip() for r in lines]
            e.add_field(name="Results", value="\n".join(lines)[:1024], inline=False)
        e.set_footer(text=footer or "Session expires in 2 minutes.")
        return e

    def _sync_buttons(self):
        multi = len(self.items) > 1
        self.prev_btn.disabled = not multi
        self.next_btn.disabled = not multi

    # ---------- checks ----------
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("This menu isn't yours.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(embed=self.build_embed("Session expired."), view=self)
            except discord.HTTPException:
                pass

    # ---------- buttons ----------
    @discord.ui.button(emoji=E["prev"], label=None if E["prev"] else "Prev", style=discord.ButtonStyle.secondary, row=0)
    async def prev_btn(self, interaction: discord.Interaction, _):
        self.index = (self.index - 1) % len(self.items)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(emoji=E["emoji"], label="Steal as Emoji", style=discord.ButtonStyle.primary, row=0)
    async def emoji_btn(self, interaction: discord.Interaction, _):
        await interaction.response.defer()
        self.results.append(await self.cog.add_emoji(self.ctx.guild, self.items[self.index], self.ctx.author))
        await self._show(interaction)

    @discord.ui.button(emoji=E["sticker"], label="Steal as Sticker", style=discord.ButtonStyle.success, row=0)
    async def sticker_btn(self, interaction: discord.Interaction, _):
        await interaction.response.defer()
        self.results.append(await self.cog.add_sticker(self.ctx.guild, self.items[self.index], self.ctx.author))
        await self._show(interaction)

    @discord.ui.button(emoji=E["next"], label=None if E["next"] else "Next", style=discord.ButtonStyle.secondary, row=0)
    async def next_btn(self, interaction: discord.Interaction, _):
        self.index = (self.index + 1) % len(self.items)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(emoji=E["all"], label="All as Emoji", style=discord.ButtonStyle.primary, row=1)
    async def all_emoji_btn(self, interaction: discord.Interaction, _):
        await interaction.response.defer()
        for item in self.items:
            self.results.append(await self.cog.add_emoji(self.ctx.guild, item, self.ctx.author))
        await self._finish(interaction)

    @discord.ui.button(emoji=E["all"], label="All as Sticker", style=discord.ButtonStyle.success, row=1)
    async def all_sticker_btn(self, interaction: discord.Interaction, _):
        await interaction.response.defer()
        for item in self.items:
            self.results.append(await self.cog.add_sticker(self.ctx.guild, item, self.ctx.author))
        await self._finish(interaction)

    @discord.ui.button(emoji=E["cancel"], label="Cancel", style=discord.ButtonStyle.danger, row=1)
    async def cancel_btn(self, interaction: discord.Interaction, _):
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(embed=self.build_embed("Cancelled."), view=self)

    async def _show(self, interaction: discord.Interaction, footer: str | None = None):
        # 1st edit: without emoji, 2nd edit (2s later): with emoji
        await interaction.edit_original_response(embed=self.build_embed(footer, show_emoji=False), view=self)
        await asyncio.sleep(2)
        try:
            await interaction.edit_original_response(embed=self.build_embed(footer), view=self)
        except discord.HTTPException:
            pass

    async def _finish(self, interaction: discord.Interaction):
        for child in self.children:
            child.disabled = True
        self.stop()
        await self._show(interaction, "Session expired.")


class Steal(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---------- helpers ----------
    async def fetch(self, url: str) -> bytes:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status != 200:
                    raise ValueError(f"download failed (HTTP {r.status})")
                if not r.content_type.startswith("image/"):
                    raise ValueError("link is not an image")
                # NOTE: r.content.read(n) can return only part of the file (whatever is
                # buffered), which gave half-broken images. Read ALL chunks instead.
                buf = bytearray()
                async for chunk in r.content.iter_chunked(64 * 1024):
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        raise ValueError("file too large")
                data = bytes(buf)
                if not data:
                    raise ValueError("downloaded file is empty")
                print(f"[Steal] downloaded {len(data)} bytes ({r.content_type}) from {url}")
                return data

    async def convert(self, data: bytes, sizes: tuple, max_bytes: int, animated_as_gif: bool):
        """Run the image conversion in a thread so the bot doesn't freeze."""
        return await asyncio.get_running_loop().run_in_executor(
            None, convert_image, data, sizes, max_bytes, animated_as_gif)

    async def wait_cdn(self, url: str, tries: int = 16) -> bool:
        """Wait + warm up every URL variant the Discord client actually requests.

        If the message is shown too early, the Discord client gets a 404, caches it,
        and keeps showing a broken image even after the file is ready.
        """
        base = url.split("?")[0].rsplit(".", 1)[0]
        variants = [
            url,
            f"{base}.webp?size=44&quality=lossless",
            f"{base}.webp?size=48&quality=lossless",
            f"{base}.webp?size=96&quality=lossless",
            f"{base}.png?size=44",
        ]
        async with aiohttp.ClientSession() as s:
            for _ in range(tries):
                ok = True
                for v in variants:
                    try:
                        async with s.get(v, timeout=aiohttp.ClientTimeout(total=5)) as r:
                            if r.status != 200:
                                ok = False
                    except (aiohttp.ClientError, asyncio.TimeoutError):
                        ok = False
                if ok:
                    await asyncio.sleep(1)  # extra time for the CDN edges to propagate
                    return True
                await asyncio.sleep(0.5)
        print(f"[Steal] CDN did not serve {url} in time")
        return False

    async def add_emoji(self, guild: discord.Guild, item: Item, user) -> str:
        try:
            data = await self.fetch(item.url)
            ext = sniff_ext(data)
            # Discord's own emoji are already valid PNG/GIF files: upload them untouched (like any normal steal bot)
            if item.kind == "Custom Emoji" and ext and len(data) <= EMOJI_MAX_BYTES:
                print(f"[Steal] emoji '{item.name}': uploading original {ext}")
            else:
                data, _ = await self.convert(data, EMOJI_SIZES, EMOJI_MAX_BYTES, True)
            if len(data) > EMOJI_MAX_BYTES:
                return f"× `{item.name}` — file is bigger than 256 KB"
            emoji = await guild.create_custom_emoji(
                name=clean_name(item.name), image=data, reason=f"Stolen by {user}"
            )
            if not await self.wait_cdn(str(emoji.url)):
                return f"`{emoji.name}` — added as emoji (image still loading, check Server Settings)"
            return f"{emoji} `{emoji.name}` — added as emoji"
        except (discord.HTTPException, ValueError, OSError) as e:
            return f"× `{item.name}` — {getattr(e, 'text', None) or e}"

    async def add_sticker(self, guild: discord.Guild, item: Item, user) -> str:
        if item.lottie:
            return f"× `{item.name}` — Lottie stickers can't be copied"
        try:
            data = await self.fetch(item.url)
            ext = sniff_ext(data)
            # Discord's own stickers are already valid: upload them untouched
            if item.kind == "Sticker" and ext and len(data) <= STICKER_MAX_BYTES:
                print(f"[Steal] sticker '{item.name}': uploading original {ext}")
            else:
                data, ext = await self.convert(data, STICKER_SIZES, STICKER_MAX_BYTES, False)
            if len(data) > STICKER_MAX_BYTES:
                return f"× `{item.name}` — file is bigger than 512 KB"
            sticker = await guild.create_sticker(
                name=clean_name(item.name, 30),
                description=f"Stolen by {user}"[:100],
                emoji="🙂",
                file=discord.File(io.BytesIO(data), filename=f"sticker.{ext}"),
                reason=f"Stolen by {user}",
            )
            await self.wait_cdn(str(sticker.url))
            return f"`{sticker.name}` — added as sticker"
        except (discord.HTTPException, ValueError, OSError) as e:
            return f"× `{item.name}` — {getattr(e, 'text', None) or e}"

    def collect(self, message: discord.Message, text: str, seen: set[str]) -> list[Item]:
        items: list[Item] = []

        def push(it: Item):
            if it.url not in seen:
                seen.add(it.url)
                items.append(it)

        for animated, name, eid in EMOJI_RE.findall(text):
            ext = "gif" if animated else "png"
            # plain URL (no size/quality options) so Discord returns the original file
            push(Item(name, f"https://cdn.discordapp.com/emojis/{eid}.{ext}",
                      "Custom Emoji", bool(animated)))

        for st in message.stickers:
            push(Item(st.name, st.url, "Sticker",
                      st.format in (discord.StickerFormatType.apng, discord.StickerFormatType.gif),
                      st.format == discord.StickerFormatType.lottie))

        for att in message.attachments:
            if att.content_type and att.content_type.startswith("image/"):
                push(Item(att.filename.rsplit(".", 1)[0], att.url, "Image",
                          att.content_type == "image/gif"))

        for url in URL_RE.findall(text):
            if "/emojis/" in url:
                continue
            stem = url.split("?")[0].rsplit("/", 1)[-1].rsplit(".", 1)[0]
            push(Item(stem or "image", url, "Image", url.split("?")[0].lower().endswith(".gif")))
        return items

    # ---------- command ----------
    @commands.command(name="steal", aliases=["addemoji", "stealemoji"])
    @commands.guild_only()
    @commands.has_guild_permissions(manage_expressions=True)
    @commands.bot_has_guild_permissions(manage_expressions=True)
    async def steal(self, ctx: commands.Context, *, text: str = ""):
        """Steal emojis, stickers or images into this server."""
        seen: set[str] = set()
        items = self.collect(ctx.message, text, seen)

        ref = ctx.message.reference
        if ref and ref.message_id:
            try:
                replied = ref.resolved if isinstance(ref.resolved, discord.Message) \
                    else await ctx.channel.fetch_message(ref.message_id)
                items += self.collect(replied, replied.content, seen)
            except discord.HTTPException:
                pass

        if not items:
            e = discord.Embed(
                title="No Items Found",
                description="Reply to a message with emojis, stickers, or images; attach media to your "
                            "command; or pass direct links/emojis.",
                color=EMBED_COLOR,
            )
            e.set_footer(text=f"Example: {ctx.clean_prefix}steal :wave: or {ctx.clean_prefix}steal https://example.com/pic.png")
            return await ctx.reply(embed=e, mention_author=False)

        view = StealView(self, ctx, items[:25])
        view.message = await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(Steal(bot))