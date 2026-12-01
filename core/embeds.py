import discord

# One colour for the side bar of EVERY embed in the bot (white).
# To use another colour, change this single line, e.g. 0x00FFAA
BRAND_COLOR = 0xFEFEFE

# WEST BOT — Neutral Theme
COLORS = {
    "success": BRAND_COLOR,
    "error": BRAND_COLOR,
    "warn": BRAND_COLOR,
    "main": BRAND_COLOR,
}

ICONS = {
    "success": "✓",
    "error": "✕",
    "warn": "⚠",
}


def parse_color(text: str):
    text = text.strip().lstrip("#")

    if len(text) != 6:
        return None

    try:
        return int(text, 16)
    except ValueError:
        return None


def make(
    bot,
    guild,
    description=None,
    title=None,
    kind="main",
    footer=True
) -> discord.Embed:

    # Every kind (success / error / warn / main / anything else) is white.
    embed = discord.Embed(
        title=title,
        description=description,
        color=BRAND_COLOR
    )

    if footer:
        gid = guild.id if guild else 0

        # Only show a footer if the server set one with embed_footer.
        # No bot-name fallback anymore (this was the "Eyrie" text).
        footer_text = bot.cfg.get(gid, "embed_footer")
        if footer_text:
            embed.set_footer(text=footer_text)

    return embed


async def respond(ctx, kind, text, title=None, **kw):

    if kind in ICONS:
        text = f"{ICONS[kind]} {text}"

    return await ctx.send(
        embed=make(
            ctx.bot,
            ctx.guild,
            text,
            title,
            kind
        ),
        **kw
    )


async def ok(ctx, text, **kw):
    return await respond(ctx, "success", text, **kw)


async def fail(ctx, text, **kw):
    kw.setdefault("ephemeral", True)
    return await respond(ctx, "error", text, **kw)


async def warn(ctx, text, **kw):
    return await respond(ctx, "warn", text, **kw)


async def info(ctx, text, title=None, **kw):
    return await respond(ctx, "main", text, title, **kw)


# =====================================================================
#  ONE COLOUR FOR EVERY EMBED, EVEN FROM OTHER COGS
#  Some cogs (giveaway, automod, logs...) create their own discord.Embed with
#  their own colours. This makes discord.Embed itself always use BRAND_COLOR,
#  so every side bar in the bot is the same colour, no matter which file
#  created the embed.
#  Set FORCE_ONE_COLOR = False to let each cog use its own colours again.
# =====================================================================
FORCE_ONE_COLOR = True

if FORCE_ONE_COLOR and not getattr(discord.Embed, "_one_color_patched", False):
    _orig_embed_init = discord.Embed.__init__
    _orig_colour_prop = discord.Embed.colour

    def _forced_init(self, *args, **kwargs):
        kwargs.pop("color", None)
        kwargs["colour"] = BRAND_COLOR
        _orig_embed_init(self, *args, **kwargs)

    def _forced_set(self, value):
        _orig_colour_prop.fset(self, BRAND_COLOR)

    discord.Embed.__init__ = _forced_init
    discord.Embed.colour = _orig_colour_prop.setter(_forced_set)
    discord.Embed.color = discord.Embed.colour
    discord.Embed._one_color_patched = True