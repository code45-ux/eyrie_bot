"""cogs/imagine.py - AI image generation for your bot.

Command:  <prefix>imagine <prompt>   (prefix only, aliases: img, generate)

.env settings (pick ONE provider):

  IMAGE_PROVIDER=pollinations        # or: openai
  POLLINATIONS_API_KEY=sk_...        # optional / may be required, see enter.pollinations.ai
  POLLINATIONS_MODEL=flux

  # --- or ---
  IMAGE_PROVIDER=openai
  OPENAI_API_KEY=sk-...
  OPENAI_IMAGE_MODEL=gpt-image-1     # check the model name in OpenAI's docs
"""
from __future__ import annotations

import base64
import io
import logging
import os
import random
from urllib.parse import quote

import aiohttp
import discord
from discord.ext import commands

log = logging.getLogger("imagine")

EMBED_COLOR = 0xFFFFFF
MAX_PROMPT = 500
COOLDOWN_SECONDS = 30

# very small starter blocklist - extend it yourself
BLOCKED_WORDS = {
    "nude", "naked", "nsfw", "porn", "sex", "gore", "rape", "loli", "hentai",
}


class ImageError(Exception):
    """Raised with a user-safe message."""


# ------------------------------------------------------------------ providers
async def gen_pollinations(session: aiohttp.ClientSession, prompt: str) -> bytes:
    model = os.getenv("POLLINATIONS_MODEL", "flux")
    key = os.getenv("POLLINATIONS_API_KEY")
    url = (
        f"https://gen.pollinations.ai/image/{quote(prompt)}"
        f"?width=1024&height=1024&model={model}&seed={random.randint(1, 10_000_000)}"
    )
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=120)) as r:
        if r.status in (401, 403):
            raise ImageError("The image service rejected the API key.")
        if r.status == 429:
            raise ImageError("The image service is busy right now. Try again soon.")
        if r.status != 200 or not r.content_type.startswith("image/"):
            raise ImageError(f"Image service error (HTTP {r.status}).")
        return await r.read()


async def gen_openai(session: aiohttp.ClientSession, prompt: str) -> bytes:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise ImageError("OPENAI_API_KEY is not set.")
    payload = {
        "model": os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
        "prompt": prompt,
        "size": "1024x1024",
        "n": 1,
    }
    headers = {"Authorization": f"Bearer {key}"}
    async with session.post(
        "https://api.openai.com/v1/images/generations",
        json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=180),
    ) as r:
        data = await r.json(content_type=None)
        if r.status != 200:
            msg = (data.get("error") or {}).get("message", "Unknown error")
            if "safety" in msg.lower() or "content_policy" in msg.lower():
                raise ImageError("That prompt was blocked by the safety filter.")
            raise ImageError(f"Image service error: {msg[:150]}")
    item = data["data"][0]
    if "b64_json" in item:
        return base64.b64decode(item["b64_json"])
    async with session.get(item["url"]) as img:
        return await img.read()


PROVIDERS = {"pollinations": gen_pollinations, "openai": gen_openai}


# ------------------------------------------------------------------ view
class ImagineView(discord.ui.View):
    def __init__(self, cog: "Imagine", author: discord.abc.User, prompt: str):
        super().__init__(timeout=600)
        self.cog, self.author, self.prompt = cog, author, prompt
        self.message: discord.Message | None = None

    @discord.ui.button(label="Regenerate", emoji="<:rename:1568283861635571712>", style=discord.ButtonStyle.secondary)
    async def regen(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author.id:
            return await interaction.response.send_message("Only the requester can regenerate.", ephemeral=True)
        await interaction.response.defer()
        button.disabled = True
        await interaction.edit_original_response(view=self)
        try:
            data = await self.cog.generate(self.prompt)
        except ImageError as e:
            button.disabled = False
            await interaction.edit_original_response(view=self)
            return await interaction.followup.send(str(e), ephemeral=True)
        button.disabled = False
        embed = self.cog.make_embed(self.prompt, self.author)
        await interaction.edit_original_response(
            embed=embed, attachments=[discord.File(io.BytesIO(data), "imagine.png")], view=self
        )

    @discord.ui.button(label="Delete", emoji="<:delete:1568284563787092100>", style=discord.ButtonStyle.danger)
    async def delete(self, interaction: discord.Interaction, _):
        perms = getattr(interaction.user, "guild_permissions", None)
        if interaction.user.id != self.author.id and not (perms and perms.manage_messages):
            return await interaction.response.send_message("You can't delete this.", ephemeral=True)
        await interaction.message.delete()
        self.stop()

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


# ------------------------------------------------------------------ cog
class Imagine(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.session: aiohttp.ClientSession | None = None

    async def cog_load(self):
        self.session = aiohttp.ClientSession()

    async def cog_unload(self):
        if self.session:
            await self.session.close()

    async def generate(self, prompt: str) -> bytes:
        name = os.getenv("IMAGE_PROVIDER", "pollinations").lower()
        func = PROVIDERS.get(name)
        if not func:
            raise ImageError("Image provider is not configured.")
        try:
            return await func(self.session, prompt)
        except ImageError:
            raise
        except (aiohttp.ClientError, TimeoutError):
            raise ImageError("Couldn't reach the image service. Try again later.")
        except Exception:
            log.exception("imagine failed")
            raise ImageError("Something went wrong while generating the image.")

    @staticmethod
    def make_embed(prompt: str, author: discord.abc.User) -> discord.Embed:
        e = discord.Embed(description=f"**Prompt:** {prompt[:300]}", color=EMBED_COLOR)
        e.set_image(url="attachment://imagine.png")
        e.set_footer(text=f"Requested by {author}", icon_url=author.display_avatar.url)
        return e

    # ---------------------------------------------------------- imagine
    @commands.command(name="imagine", aliases=["img", "generate"])
    @commands.cooldown(1, COOLDOWN_SECONDS, commands.BucketType.user)
    async def imagine(self, ctx: commands.Context, *, prompt: str):
        """Generate an image from a text prompt."""
        prompt = prompt.strip()
        if len(prompt) > MAX_PROMPT:
            return await ctx.reply(f"Prompt is too long (max {MAX_PROMPT} characters).", mention_author=False)

        words = {w.strip(".,!?").lower() for w in prompt.split()}
        if words & BLOCKED_WORDS:
            return await ctx.reply("That prompt isn't allowed.", mention_author=False)

        async with ctx.typing():
            try:
                data = await self.generate(prompt)
            except ImageError as e:
                ctx.command.reset_cooldown(ctx)  # don't punish the user for provider errors
                return await ctx.reply(str(e), mention_author=False)

        view = ImagineView(self, ctx.author, prompt)
        try:
            view.message = await ctx.reply(
                embed=self.make_embed(prompt, ctx.author),
                file=discord.File(io.BytesIO(data), "imagine.png"),
                view=view,
                mention_author=False,
            )
        except discord.HTTPException as e:
            # most likely a custom button emoji the bot can't use -> send without buttons
            log.warning("sending with buttons failed (%s); retrying without view", e)
            await ctx.reply(
                embed=self.make_embed(prompt, ctx.author),
                file=discord.File(io.BytesIO(data), "imagine.png"),
                mention_author=False,
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(Imagine(bot))