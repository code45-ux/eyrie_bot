"""
WESTMARCH GUARDIAN - Nickname Manager cog

SLASH COMMANDS
    /nick channel setup     Launch the nickname setup wizard   (Manage Server)
    /nick channel config    Opens the nickname configuration dashboard (Manage Server)
    /nick channel reset     Resets and disables the nickname request system (Manage Server)
    /nick set               Sets a user's nickname              (Manage Nicknames)
    /nick reset             Resets a user's nickname            (Manage Nicknames)
    /nick lock              Locks a user's nickname             (Manage Nicknames)
    /nick unlock            Unlocks a user's nickname           (Manage Nicknames)
    /nick view              Shows a user's nickname and lock status (Manage Nicknames)

PREFIX COMMANDS (same as before)
    nicksetup, nicksetchannel, nickpostrules, nickconfig, nicklogchannel,
    nickcooldown, nicklimit, nickrules, nickbadword, nickprefix, nickemoji,
    nickbypass, nickenable, nickdisable, nickreset, nickset, nickremoverules

The rules message is OPTIONAL. It is never posted automatically. Press
"Post Rules" in the setup panel (or use nickpostrules) to post it. Once posted
it stays at the bottom of the nickname channel (sticky). "Remove Rules"
(or nickremoverules) deletes it and stops the sticky behaviour.
"""

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("WESTGUARDIAN.NICKNAME")

# ---------------------------------------------------------
# !!! If your old file used a different path for the JSON file,
# !!! change this one line so your saved settings are kept.
# ---------------------------------------------------------
CONFIG_FILE = Path("data/nickname_manager.json")
CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)

SAVE_LOCK = asyncio.Lock()

BRAND_COLOR = discord.Color.blurple()
NOTICE_SECONDS = 8

# After someone writes in the nickname channel the bot waits this many seconds
# and then moves the rules message to the bottom again (sticky behaviour).
STICKY_DELAY = 2.0

# Typing one of these words in the nickname channel brings the old name back.
RESET_WORDS = {"reset"}

SUCCESS_REACTION = "✅"
FAIL_REACTION = "<:cross_emojiremovebgpreview:1569990520229331024>"
COOLDOWN_REACTION = "<:waiting_room:1568283961539432538>"

EMOJI_MODES = ("end", "none", "any")
EMOJI_LABELS = {
    "end": "End only",
    "none": "Not allowed",
    "any": "Anywhere",
}

EMOJI_RE = re.compile(
    r"<a?:\w+:\d+>"
    r"|[\U0001F000-\U0001FAFF"
    r"\u2600-\u27BF"
    r"\u2B00-\u2BFF"
    r"\u2300-\u23FF"
    r"\u2190-\u21FF"
    r"\u2934\u2935\u3030\u303D\u3297\u3299"
    r"\u200D\uFE0F]"
)

FANCY_RE = re.compile(
    r"[\U0001D400-\U0001D7FF"
    r"\U0001F100-\U0001F1FF"
    r"\uFF00-\uFFEF"
    r"\u2460-\u24FF"
    r"\u2100-\u214F"
    r"\u1D00-\u1DBF"
    r"\u02B0-\u02FF"
    r"\u0300-\u036F]"
)

LINK_RE = re.compile(
    r"(https?:|www\.|discord\.gg|discord\.com|\.(com|net|org|gg|xyz)\b)",
    re.I
)

DURATION_RE = re.compile(
    r"^\s*(\d+)\s*(s|m|h|d)?\s*$",
    re.I
)


DEFAULT_EMBED_TITLE = "Nickname Channel"

DEFAULT_EMBED_DESCRIPTION = (
    "Type the nickname you want in this channel and it "
    "will be applied automatically. Type **reset** to get your "
    "old name back.\n\n"
    "**Rules**\n{rules}"
)

DEFAULT_EMBED_FOOTER = (
    "Length {min}-{max}  \u2022  Cooldown {cooldown}  \u2022  Emoji: {emoji}"
)

HEX_RE = re.compile(r"#?([0-9a-fA-F]{6})")


# =========================================================
# CONFIG
# =========================================================

def default_config():
    return {
        "enabled": True,
        "panel_channel_id": None,
        "log_channel_id": None,
        "rules_channel_id": None,
        "rules_message_id": None,
        "cooldown": 1800,
        "min_length": 3,
        "max_length": 25,
        "max_repeat": 4,
        "emoji_mode": "end",
        "rules": [
            "Use a readable nickname.",
            "No abusive or inappropriate words.",
            "No prefixes, tags or symbols before your name.",
            "Do not use bold, fancy or decorative fonts.",
            "Emojis are allowed only at the end."
        ],
        "badwords": [],
        "blocked_prefixes": [],
        "bypass_roles": [],
        "last_changed": {},
        "locked": {},
        "originals": {},
        "embed_title": DEFAULT_EMBED_TITLE,
        "embed_description": DEFAULT_EMBED_DESCRIPTION,
        "embed_footer": DEFAULT_EMBED_FOOTER,
        "embed_color": None,
        "embed_image": None
    }


def load_configs():
    if not CONFIG_FILE.exists():
        return {}

    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as file:
            data = json.load(file)

        return data if isinstance(data, dict) else {}

    except (json.JSONDecodeError, OSError):
        log.exception("Could not read nickname configuration.")
        return {}


CONFIGS = load_configs()


async def save_configs():
    async with SAVE_LOCK:
        temp_file = CONFIG_FILE.with_suffix(".tmp")

        try:
            with temp_file.open("w", encoding="utf-8") as file:
                json.dump(
                    CONFIGS,
                    file,
                    indent=4,
                    ensure_ascii=False
                )

            temp_file.replace(CONFIG_FILE)

        except OSError:
            log.exception("Could not save nickname configuration.")
            raise


def get_config(guild_id: int):
    key = str(guild_id)

    if key not in CONFIGS:
        CONFIGS[key] = default_config()

    defaults = default_config()

    for name, value in defaults.items():
        CONFIGS[key].setdefault(name, value)

    return CONFIGS[key]


# =========================================================
# HELPERS
# =========================================================

def simple_embed(description, title=None):
    return discord.Embed(
        title=title,
        description=description,
        color=BRAND_COLOR
    )


async def say(ctx, text, title=None):
    return await ctx.reply(
        embed=simple_embed(text, title),
        mention_author=False
    )


async def react(message: discord.Message, emoji: str):
    try:
        await message.add_reaction(emoji)
    except discord.HTTPException:
        pass


async def notify(message: discord.Message, text: str):
    """Short reply that removes itself, so the channel stays clean."""
    try:
        await message.reply(
            embed=simple_embed(text),
            mention_author=False,
            delete_after=NOTICE_SECONDS,
            allowed_mentions=discord.AllowedMentions.none()
        )
    except discord.HTTPException:
        pass


def parse_duration(value: str) -> int:
    match = DURATION_RE.fullmatch(value)

    if not match:
        raise ValueError(
            "Duration format: `30s`, `10m`, `2h`, `1d` or `0`."
        )

    amount = int(match.group(1))
    unit = (match.group(2) or "s").lower()

    seconds = amount * {
        "s": 1,
        "m": 60,
        "h": 3600,
        "d": 86400
    }[unit]

    if seconds > 365 * 86400:
        raise ValueError("Cooldown cannot exceed 365 days.")

    return seconds


def to_short(seconds: int) -> str:
    """Seconds -> '30m', '2h', '1d' (what the cooldown field accepts)."""
    seconds = int(seconds)

    if seconds <= 0:
        return "0"

    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"

    return f"{seconds}s"


def fmt_seconds(seconds: int) -> str:
    seconds = max(int(seconds), 0)
    parts = []

    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            value, seconds = divmod(seconds, size)
            parts.append(f"{value}{unit}")

    return " ".join(parts[:2]) or "0s"


def fmt_cooldown(seconds: int) -> str:
    return fmt_seconds(seconds) if int(seconds) > 0 else "Off"


def split_list(text: str, limit: int = 100, size: int = 40):
    items = []
    seen = set()

    for raw in re.split(r"[,\n]", text):
        item = raw.strip()[:size]

        if item and item.casefold() not in seen:
            seen.add(item.casefold())
            items.append(item)

    return items[:limit]


def now_ts() -> int:
    return int(discord.utils.utcnow().timestamp())


def cooldown_remaining(config: dict, user_id: int) -> int:
    last = int(config.get("last_changed", {}).get(str(user_id), 0))
    cooldown = int(config.get("cooldown", 1800))

    return cooldown - (now_ts() - last)


def channel_text(guild, channel_id) -> str:
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    return channel.mention if channel else "`Not set`"


def lock_info(config: dict, user_id: int):
    return config.get("locked", {}).get(str(user_id))


# =========================================================
# NICKNAME VALIDATION
# =========================================================

def validate_nickname(raw: str, config: dict) -> str:
    name = " ".join(raw.split())

    minimum = int(config.get("min_length", 3))
    maximum = int(config.get("max_length", 25))

    if not name:
        raise ValueError("Please enter a nickname.")

    if len(name) < minimum:
        raise ValueError(
            f"Nickname must be at least {minimum} characters."
        )

    if len(name) > maximum:
        raise ValueError(
            f"Nickname can be at most {maximum} characters."
        )

    mode = config.get("emoji_mode", "end")

    if mode not in EMOJI_MODES:
        mode = "end"

    first_emoji = EMOJI_RE.search(name)

    if first_emoji and mode == "none":
        raise ValueError("Emojis are not allowed in nicknames.")

    if first_emoji and mode == "end":
        core = name[:first_emoji.start()].rstrip()
        tail = name[first_emoji.start():]

        # Anything other than emojis after the first emoji is rejected.
        if EMOJI_RE.sub("", tail).strip():
            raise ValueError("Emojis are allowed only at the end.")

    elif first_emoji:
        core = " ".join(EMOJI_RE.sub(" ", name).split())

    else:
        core = name

    if not core:
        raise ValueError("A nickname cannot contain only emojis.")

    if LINK_RE.search(core):
        raise ValueError("Links are not allowed in nicknames.")

    if FANCY_RE.search(core):
        raise ValueError(
            "Fancy or styled fonts are not allowed. Use normal letters."
        )

    if not (core[0].isalnum() or "\u0980" <= core[0] <= "\u09ff"):
        raise ValueError(
            "A nickname cannot start with a symbol or prefix."
        )

    if not re.fullmatch(
        r"[A-Za-z0-9\u0980-\u09FF ._'-]+",
        core
    ):
        raise ValueError(
            "Use standard English/Bangla letters, numbers, "
            "spaces, dot, underscore, hyphen or apostrophe."
        )

    max_repeat = int(config.get("max_repeat", 4))

    if max_repeat >= 2 and re.search(
        r"(.)\1{%d,}" % max_repeat,
        core,
        re.I
    ):
        raise ValueError(
            f"Do not repeat the same character more than "
            f"{max_repeat} times in a row."
        )

    lowered_core = core.casefold()

    for prefix in config.get("blocked_prefixes", []):
        if lowered_core.startswith(prefix.casefold()):
            raise ValueError(
                f"Nicknames cannot start with `{prefix}`."
            )

    lowered = name.casefold()
    compact = re.sub(r"[\s._'\-]+", "", lowered)

    for word in config.get("badwords", []):
        folded = word.casefold()
        folded_compact = re.sub(r"[\s._'\-]+", "", folded)

        if folded in lowered or (
            folded_compact and folded_compact in compact
        ):
            raise ValueError("This nickname contains a blocked word.")

    return name


# =========================================================
# EMBEDS
# =========================================================

def fill_placeholders(text: str, config: dict) -> str:
    rules = [r for r in config.get("rules", []) if r.strip()]

    rule_lines = "\n".join(
        f"**{index}.** {rule}"
        for index, rule in enumerate(rules, 1)
    ) or "No rules have been set."

    mode = config.get("emoji_mode", "end")

    values = {
        "{rules}": rule_lines,
        "{min}": str(config.get("min_length", 3)),
        "{max}": str(config.get("max_length", 25)),
        "{cooldown}": fmt_cooldown(config.get("cooldown", 1800)),
        "{emoji}": EMOJI_LABELS.get(mode, "End only"),
    }

    for key, value in values.items():
        text = text.replace(key, value)

    return text


def rules_embed(config: dict):
    title = (config.get("embed_title") or DEFAULT_EMBED_TITLE)[:256]

    description = fill_placeholders(
        config.get("embed_description") or DEFAULT_EMBED_DESCRIPTION,
        config
    )[:4096]

    color_value = config.get("embed_color")

    embed = discord.Embed(
        title=title,
        description=description,
        color=(
            discord.Color(int(color_value))
            if color_value is not None else BRAND_COLOR
        )
    )

    footer = (config.get("embed_footer") or DEFAULT_EMBED_FOOTER).strip()

    if footer != "-":
        embed.set_footer(text=fill_placeholders(footer, config)[:2048])

    image = config.get("embed_image")

    if image:
        embed.set_image(url=image)

    return embed


def config_embed(guild, config: dict, title="Nickname Manager"):
    mode = config.get("emoji_mode", "end")
    repeat = int(config.get("max_repeat", 4))

    bypass = [
        f"<@&{role_id}>" for role_id in config.get("bypass_roles", [])
        if guild.get_role(int(role_id))
    ]

    bypass_text = " ".join(bypass[:5]) if bypass else "`None`"

    if len(bypass) > 5:
        bypass_text += f" +{len(bypass) - 5} more"

    description = (
        f"**Status:** `{'On' if config.get('enabled', True) else 'Off'}`"
        f" • **Emoji:** `{EMOJI_LABELS.get(mode, 'End only')}`\n"
        f"**Channel:** {channel_text(guild, config.get('panel_channel_id'))}"
        f" • **Logs:** {channel_text(guild, config.get('log_channel_id'))}\n"
        f"**Length:** `{config.get('min_length', 3)}-"
        f"{config.get('max_length', 25)}`"
        f" • **Cooldown:** `{fmt_cooldown(config.get('cooldown', 1800))}`"
        f" • **Max repeat:** `{repeat if repeat >= 2 else 'Off'}`\n"
        f"**Rules:** `{len(config.get('rules', []))}`"
        f" • **Blocked words:** `{len(config.get('badwords', []))}`"
        f" • **Blocked prefixes:** `{len(config.get('blocked_prefixes', []))}`\n"
        f"**Locked users:** `{len(config.get('locked', {}))}`\n"
        f"**Rules message:** "
        f"`{'Posted (sticky)' if config.get('rules_message_id') else 'Not posted'}`\n"
        f"**Bypass roles:** {bypass_text}"
    )

    return simple_embed(description, title)


# =========================================================
# SETUP PANEL
# =========================================================

def ti(
    label,
    key,
    default="",
    paragraph=False,
    max_length=200,
    required=False,
    placeholder=None
):
    return discord.ui.TextInput(
        label=label[:45],
        custom_id=key,
        default=(default or "")[:max_length] or None,
        style=(
            discord.TextStyle.paragraph
            if paragraph else discord.TextStyle.short
        ),
        max_length=max_length,
        required=required,
        placeholder=placeholder
    )


class NickModal(discord.ui.Modal):

    def __init__(self, panel, title, inputs, apply, after=None):
        super().__init__(title=title[:45])
        self.panel = panel
        self.inputs = inputs
        self.apply = apply
        self.after = after

        for item in inputs:
            self.add_item(item)

    async def on_submit(self, interaction):
        values = {
            item.custom_id: (item.value or "").strip()
            for item in self.inputs
        }

        error = await self.apply(values)

        if error:
            return await interaction.response.send_message(
                embed=simple_embed(error),
                ephemeral=True
            )

        await self.panel.refresh(interaction)

        if self.after:
            await self.after()


class TestModal(discord.ui.Modal, title="Test a nickname"):

    nickname = discord.ui.TextInput(
        label="Nickname to test",
        max_length=100,
        required=True
    )

    def __init__(self, config):
        super().__init__()
        self.config = config

    async def on_submit(self, interaction):
        try:
            result = validate_nickname(str(self.nickname), self.config)
            text = (
                f"**{discord.utils.escape_markdown(result)}** "
                "passes every rule."
            )
        except ValueError as error:
            text = f"Rejected: {error}"

        await interaction.response.send_message(
            embed=simple_embed(text),
            ephemeral=True
        )


class NickPanel(discord.ui.View):
    """Setup dashboard. Works for prefix commands and slash commands."""

    def __init__(self, cog, guild, author, interaction=None):
        super().__init__(timeout=600)
        self.cog = cog
        self.guild = guild
        self.author = author
        self.interaction = interaction   # slash command that opened it
        self.message = None              # prefix command message
        self.sync()

    @property
    def config(self):
        return get_config(self.guild.id)

    # ----- plumbing -----

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author.id:
            await interaction.response.send_message(
                embed=simple_embed(
                    "This panel belongs to someone else. "
                    "Run the setup command yourself."
                ),
                ephemeral=True
            )
            return False

        return True

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True

        try:
            if self.interaction is not None:
                await self.interaction.edit_original_response(view=self)
            elif self.message is not None:
                await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    def sync(self):
        config = self.config
        guild = self.guild

        channel = (
            guild.get_channel(int(config["panel_channel_id"]))
            if config.get("panel_channel_id") else None
        )

        log_channel = (
            guild.get_channel(int(config["log_channel_id"]))
            if config.get("log_channel_id") else None
        )

        self.channel_select.placeholder = (
            f"Nickname channel: #{channel.name}"
            if channel else "Select the nickname channel…"
        )

        self.log_select.placeholder = (
            f"Log channel: #{log_channel.name}"
            if log_channel else "Select the log channel…"
        )

        enabled = config.get("enabled", True)

        self.b_status.label = "System: On" if enabled else "System: Off"
        self.b_status.style = (
            discord.ButtonStyle.success
            if enabled else discord.ButtonStyle.secondary
        )

        mode = config.get("emoji_mode", "end")
        self.b_emoji.label = f"Emoji: {EMOJI_LABELS.get(mode, 'End only')}"

    def panel_embed(self):
        embed = config_embed(self.guild, self.config)
        embed.set_footer(text="Changes are saved automatically.")
        return embed

    async def refresh(self, interaction):
        self.sync()

        await interaction.response.edit_message(
            embed=self.panel_embed(),
            view=self
        )

    # ----- row 0 / 1 / 2: selects -----

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Select the nickname channel…",
        row=0
    )
    async def channel_select(self, interaction, select):
        channel = interaction.guild.get_channel(select.values[0].id)

        if channel is None:
            return await interaction.response.send_message(
                embed=simple_embed("I can't see that channel."),
                ephemeral=True
            )

        # The rules are NOT posted automatically. If they were already
        # posted, they move to the new channel.
        had_rules = bool(self.config.get("rules_message_id"))

        self.config["panel_channel_id"] = channel.id
        await save_configs()

        await self.refresh(interaction)

        if had_rules:
            posted = await self.cog.update_rules_message(
                interaction.guild,
                repost=True
            )

            if not posted:
                await interaction.followup.send(
                    embed=simple_embed(
                        f"I couldn't move the rules to {channel.mention}. "
                        "Check my Send Messages and Embed Links permissions."
                    ),
                    ephemeral=True
                )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Select the log channel…",
        row=1
    )
    async def log_select(self, interaction, select):
        self.config["log_channel_id"] = select.values[0].id
        await save_configs()
        await self.refresh(interaction)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Bypass roles (skip the cooldown)…",
        min_values=0,
        max_values=25,
        row=2
    )
    async def role_select(self, interaction, select):
        self.config["bypass_roles"] = [role.id for role in select.values]
        await save_configs()
        await self.refresh(interaction)

    # ----- row 3 -----

    @discord.ui.button(
        label="System: On",
        style=discord.ButtonStyle.success,
        row=3
    )
    async def b_status(self, interaction, button):
        config = self.config
        config["enabled"] = not config.get("enabled", True)
        await save_configs()
        await self.refresh(interaction)

    @discord.ui.button(
        label="Edit Rules",
        style=discord.ButtonStyle.secondary,
        row=3
    )
    async def b_rules(self, interaction, button):

        async def apply(values):
            rules = [
                line.strip()[:200]
                for line in values["rules"].splitlines()
                if line.strip()
            ]

            if not rules:
                return "Please enter at least one rule."

            if len(rules) > 15:
                return "Maximum 15 rules."

            self.config["rules"] = rules
            await save_configs()

        current = "\n".join(self.config.get("rules", []))

        await interaction.response.send_modal(NickModal(
            self,
            "Nickname rules",
            [ti(
                "One rule per line",
                "rules",
                current,
                paragraph=True,
                max_length=1800,
                required=True,
                placeholder="No prefixes or tags before your name"
            )],
            apply,
            after=lambda: self.cog.update_rules_message(self.guild)
        ))

    @discord.ui.button(
        label="Limits",
        style=discord.ButtonStyle.secondary,
        row=3
    )
    async def b_limits(self, interaction, button):

        async def apply(values):
            try:
                minimum = int(values["min"])
                maximum = int(values["max"])
                repeat = int(values["repeat"] or 0)
            except ValueError:
                return "Length and repeat limit must be whole numbers."

            if minimum < 1 or maximum > 32 or minimum > maximum:
                return (
                    "Minimum must be at least 1 and the maximum "
                    "cannot exceed 32."
                )

            if repeat != 0 and not 2 <= repeat <= 20:
                return "Max repeats must be 0 (off) or between 2 and 20."

            try:
                cooldown = parse_duration(values["cooldown"] or "0")
            except ValueError as error:
                return str(error)

            config = self.config
            config["min_length"] = minimum
            config["max_length"] = maximum
            config["max_repeat"] = repeat
            config["cooldown"] = cooldown
            await save_configs()

        config = self.config

        await interaction.response.send_modal(NickModal(
            self,
            "Nickname limits",
            [
                ti("Minimum length", "min",
                   str(config["min_length"]), max_length=2, required=True),
                ti("Maximum length (up to 32)", "max",
                   str(config["max_length"]), max_length=2, required=True),
                ti("Cooldown (30s, 10m, 2h, 1d, 0 = off)", "cooldown",
                   to_short(config["cooldown"]), max_length=10,
                   required=True),
                ti("Max repeated letters (0 = off)", "repeat",
                   str(config["max_repeat"]), max_length=2),
            ],
            apply,
            after=lambda: self.cog.update_rules_message(self.guild)
        ))

    @discord.ui.button(
        label="Blocked",
        style=discord.ButtonStyle.secondary,
        row=3
    )
    async def b_blocked(self, interaction, button):

        async def apply(values):
            self.config["badwords"] = split_list(values["words"])
            self.config["blocked_prefixes"] = split_list(values["prefixes"])
            await save_configs()

        config = self.config

        await interaction.response.send_modal(NickModal(
            self,
            "Blocked words and prefixes",
            [
                ti("Blocked words (comma or new line)", "words",
                   ", ".join(config["badwords"]), paragraph=True,
                   max_length=4000),
                ti("Blocked prefixes (comma or new line)", "prefixes",
                   ", ".join(config["blocked_prefixes"]), paragraph=True,
                   max_length=1000, placeholder="Admin, Mod, Staff"),
            ],
            apply
        ))

    @discord.ui.button(
        label="Remove Rules",
        style=discord.ButtonStyle.danger,
        row=3
    )
    async def b_remove_rules(self, interaction, button):
        if not self.config.get("rules_message_id"):
            return await interaction.response.send_message(
                embed=simple_embed("The rules message is not posted."),
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        await self.cog.remove_rules_message(interaction.guild)

        self.sync()

        try:
            await interaction.edit_original_response(
                embed=self.panel_embed(),
                view=self
            )
        except discord.HTTPException:
            pass

        await interaction.followup.send(
            embed=simple_embed(
                "The rules message was removed. Press **Post Rules** "
                "if you want it again."
            ),
            ephemeral=True
        )

    # ----- row 4 -----

    @discord.ui.button(
        label="Emoji: End only",
        style=discord.ButtonStyle.secondary,
        row=4
    )
    async def b_emoji(self, interaction, button):
        config = self.config
        mode = config.get("emoji_mode", "end")
        index = EMOJI_MODES.index(mode) if mode in EMOJI_MODES else 0

        config["emoji_mode"] = EMOJI_MODES[(index + 1) % len(EMOJI_MODES)]
        await save_configs()

        await self.refresh(interaction)
        await self.cog.update_rules_message(interaction.guild)

    @discord.ui.button(
        label="Post Rules",
        style=discord.ButtonStyle.primary,
        row=4
    )
    async def b_post(self, interaction, button):
        channel = self.cog.panel_channel(interaction.guild)

        if channel is None:
            return await interaction.response.send_message(
                embed=simple_embed("Select a nickname channel first."),
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        posted = await self.cog.update_rules_message(
            interaction.guild,
            repost=True
        )

        self.sync()

        try:
            await interaction.edit_original_response(
                embed=self.panel_embed(),
                view=self
            )
        except discord.HTTPException:
            pass

        await interaction.followup.send(
            embed=simple_embed(
                f"Rules posted in {channel.mention}. They will always "
                "stay at the bottom of the channel."
                if posted else
                f"I couldn't post in {channel.mention}. Check my "
                "Send Messages and Embed Links permissions."
            ),
            ephemeral=True
        )

    @discord.ui.button(
        label="Test Name",
        style=discord.ButtonStyle.secondary,
        row=4
    )
    async def b_test(self, interaction, button):
        await interaction.response.send_modal(TestModal(self.config))

    @discord.ui.button(
        label="Embed",
        style=discord.ButtonStyle.secondary,
        row=4
    )
    async def b_embed(self, interaction, button):

        async def apply(values):
            color = None

            if values["color"]:
                match = HEX_RE.fullmatch(values["color"].strip())

                if not match:
                    return "Color must be a hex code like `#5865F2`."

                color = int(match.group(1), 16)

            image = values["image"]

            if image and not image.lower().startswith(
                ("http://", "https://")
            ):
                return "The image must be a link starting with http:// or https://."

            config = self.config
            config["embed_title"] = values["title"] or DEFAULT_EMBED_TITLE
            config["embed_description"] = (
                values["description"] or DEFAULT_EMBED_DESCRIPTION
            )
            config["embed_footer"] = values["footer"] or DEFAULT_EMBED_FOOTER
            config["embed_color"] = color
            config["embed_image"] = image or None
            await save_configs()

        config = self.config
        color_value = config.get("embed_color")

        await interaction.response.send_modal(NickModal(
            self,
            "Customize rules embed",
            [
                ti("Title", "title",
                   config.get("embed_title", DEFAULT_EMBED_TITLE),
                   max_length=100),
                ti("Text ({rules} {min} {max} {cooldown} {emoji})", "description",
                   config.get("embed_description", DEFAULT_EMBED_DESCRIPTION),
                   paragraph=True, max_length=2000),
                ti("Footer (- = no footer)", "footer",
                   config.get("embed_footer", DEFAULT_EMBED_FOOTER),
                   max_length=200),
                ti("Color (hex, e.g. #5865F2)", "color",
                   f"#{int(color_value):06X}" if color_value is not None else "",
                   max_length=7),
                ti("Image link (optional)", "image",
                   config.get("embed_image") or "", max_length=300),
            ],
            apply,
            after=lambda: self.cog.update_rules_message(self.guild)
        ))

    @discord.ui.button(
        label="Cooldown",
        style=discord.ButtonStyle.secondary,
        row=4
    )
    async def b_cooldown(self, interaction, button):

        async def apply(values):
            try:
                seconds = parse_duration(values["cooldown"] or "0")
            except ValueError as error:
                return str(error)

            self.config["cooldown"] = seconds
            await save_configs()

        await interaction.response.send_modal(NickModal(
            self,
            "Nickname change cooldown",
            [
                ti("Cooldown (30s, 10m, 2h, 1d, 0 = off)", "cooldown",
                   to_short(self.config["cooldown"]), max_length=10,
                   required=True),
            ],
            apply,
            after=lambda: self.cog.update_rules_message(self.guild)
        ))


# =========================================================
# COG
# =========================================================

class NicknameManager(commands.Cog):

    desc = "Nickname channel with rules, cooldown and filters"

    nick_group = app_commands.Group(
        name="nick",
        description="Nickname management",
        guild_only=True
    )

    channel_group = app_commands.Group(
        name="channel",
        description="Nickname request channel settings",
        parent=nick_group
    )

    def __init__(self, bot):
        self.bot = bot
        self.locks = {}      # guild_id -> asyncio.Lock
        self.waiting = set() # guild ids that already have a re-post scheduled
        self.tasks = set()   # running re-post tasks

    async def cog_load(self):
        # Ensure existing guild configurations have all default fields.
        for guild_id in list(CONFIGS):
            get_config(int(guild_id))

        await save_configs()

    async def cog_unload(self):
        for task in list(self.tasks):
            task.cancel()

        self.tasks.clear()
        self.waiting.clear()

    # ---------- helpers ----------

    def _lock(self, guild_id):
        lock = self.locks.get(guild_id)

        if lock is None:
            lock = self.locks[guild_id] = asyncio.Lock()

        return lock

    def schedule_rules_repost(self, guild):
        """Moves the rules message to the bottom again (sticky), if posted."""
        config = get_config(guild.id)

        if not config.get("rules_message_id"):
            return

        if guild.id in self.waiting:
            return

        self.waiting.add(guild.id)

        task = asyncio.create_task(self._rules_repost(guild.id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _rules_repost(self, guild_id):
        try:
            await asyncio.sleep(STICKY_DELAY)

            # From here on, new messages may schedule another re-post.
            self.waiting.discard(guild_id)

            guild = self.bot.get_guild(guild_id)

            if guild is None:
                return

            if not get_config(guild_id).get("rules_message_id"):
                return

            await self.update_rules_message(guild, repost=True)

        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Rules re-post failed in guild %s", guild_id)
        finally:
            self.waiting.discard(guild_id)

    async def forget_original(self, guild_id, user_id):
        """Staff changed the nickname, so the saved old name is outdated."""
        config = get_config(guild_id)

        if config.get("originals", {}).pop(str(user_id), None) is not None:
            await save_configs()

    async def remove_rules_message(self, guild):
        async with self._lock(guild.id):
            await self.delete_rules_message(guild)
            await save_configs()

    def panel_channel(self, guild):
        channel_id = get_config(guild.id).get("panel_channel_id")
        channel = guild.get_channel(int(channel_id)) if channel_id else None

        return channel if isinstance(channel, discord.TextChannel) else None

    async def delete_rules_message(self, guild):
        config = get_config(guild.id)

        old_channel = int(config.get("rules_channel_id") or 0)
        old_message = int(config.get("rules_message_id") or 0)

        if old_channel and old_message:
            channel = guild.get_channel(old_channel)

            if channel is not None:
                try:
                    await channel.get_partial_message(old_message).delete()
                except discord.HTTPException:
                    pass

        config["rules_channel_id"] = None
        config["rules_message_id"] = None

    async def update_rules_message(
        self,
        guild,
        create: bool = False,
        repost: bool = False
    ) -> bool:
        """Keeps the rules embed in the nickname channel up to date.

        Nothing is posted unless create or repost is set, so the rules stay
        optional. Normal calls only edit an already posted rules message.

        create: post one if there is none yet
        repost: post a fresh one at the bottom and delete the old one
        """
        async with self._lock(guild.id):
            config = get_config(guild.id)
            channel = self.panel_channel(guild)

            if channel is None:
                return False

            embed = rules_embed(config)

            old_channel = int(config.get("rules_channel_id") or 0)
            old_message = int(config.get("rules_message_id") or 0)
            same_channel = bool(old_message) and old_channel == channel.id

            if same_channel and not repost:
                try:
                    await channel.get_partial_message(old_message).edit(
                        embed=embed
                    )
                    return True
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    log.exception("Could not edit the nickname rules message.")
                    return False

            if not (create or repost):
                return True

            try:
                message = await channel.send(embed=embed)
            except discord.HTTPException:
                log.exception("Could not post the nickname rules message.")
                return False

            config["rules_channel_id"] = channel.id
            config["rules_message_id"] = message.id

            # Remove the old rules message after the new one is posted.
            if old_message and old_channel:
                stale_channel = guild.get_channel(old_channel)

                if stale_channel is not None:
                    try:
                        await stale_channel.get_partial_message(
                            old_message
                        ).delete()
                    except discord.HTTPException:
                        pass

            await save_configs()

            return True

    async def send_log(self, guild, title, description, member=None):
        config = get_config(guild.id)
        channel_id = config.get("log_channel_id")

        if not channel_id:
            return

        channel = guild.get_channel(int(channel_id))

        if channel is None:
            return

        embed = discord.Embed(
            title=title,
            description=description,
            color=BRAND_COLOR,
            timestamp=discord.utils.utcnow()
        )

        if member is not None:
            embed.set_footer(text=f"User ID: {member.id}")

        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            log.exception("Could not send nickname log.")

    async def set_member_nickname(
        self,
        member: discord.Member,
        nickname
    ):
        if not member.guild.me.guild_permissions.manage_nicknames:
            raise RuntimeError(
                "Bot needs the Manage Nicknames permission."
            )

        if member.id == member.guild.owner_id:
            raise RuntimeError(
                "I can't change the server owner's nickname."
            )

        if member.top_role >= member.guild.me.top_role:
            raise RuntimeError(
                "Bot's highest role must be above the member's role."
            )

        await member.edit(
            nick=nickname,
            reason="Nickname Manager"
        )

    async def reject(self, message, text, reaction=FAIL_REACTION):
        await react(message, reaction)
        await notify(message, text)

    # ---------- nickname channel ----------

    async def process_nickname(
        self,
        message: discord.Message,
        raw: str
    ):
        guild = message.guild
        member = message.author
        config = get_config(guild.id)

        if not config.get("enabled", True):
            return await self.reject(
                message,
                "The nickname system is currently disabled."
            )

        if lock_info(config, member.id) is not None:
            return await self.reject(
                message,
                "Your nickname is locked by staff. "
                "You can't change it right now."
            )

        bypass_roles = set(config.get("bypass_roles", []))

        # Only the roles chosen as "bypass roles" skip the cooldown.
        # (Administrators do NOT skip it automatically.)
        bypass = any(role.id in bypass_roles for role in member.roles)

        key = str(member.id)
        originals = config.setdefault("originals", {})
        is_reset = raw.strip().casefold() in RESET_WORDS

        if is_reset:
            saved = originals.get(key)

            if saved is None:
                return await self.reject(
                    message,
                    "There is no old name to bring back. You haven't "
                    "changed your nickname here yet."
                )

            nickname = saved.get("nick")

        else:
            try:
                nickname = validate_nickname(raw, config)
            except ValueError as error:
                return await self.reject(message, str(error))

        if not bypass:
            remaining = cooldown_remaining(config, member.id)

            if remaining > 0:
                return await self.reject(
                    message,
                    f"You can change your nickname again in "
                    f"**{fmt_seconds(remaining)}**.",
                    COOLDOWN_REACTION
                )

        old_name = member.display_name
        previous_nick = member.nick
        changed = previous_nick != nickname

        try:
            if changed:
                await self.set_member_nickname(member, nickname)

        except RuntimeError as error:
            return await self.reject(message, str(error))

        except discord.Forbidden:
            return await self.reject(
                message,
                "I can't change your nickname. Please check my "
                "Manage Nicknames permission and role position."
            )

        except discord.HTTPException:
            log.exception("Nickname update failed.")

            return await self.reject(
                message,
                "Discord could not update your nickname. "
                "Try again later."
            )

        dirty = False

        if changed and not bypass:
            history = config.setdefault("last_changed", {})
            history[key] = now_ts()

            cutoff = now_ts() - int(config.get("cooldown", 1800))

            for old_key in [k for k, v in history.items() if int(v) < cutoff]:
                del history[old_key]

            dirty = True

        if is_reset:
            originals.pop(key, None)
            dirty = True

        elif changed and key not in originals:
            # Remember the name the member had before using this channel.
            originals[key] = {"nick": previous_nick}
            dirty = True

        if dirty:
            await save_configs()

        await react(message, SUCCESS_REACTION)

        if changed:
            new_text = (
                discord.utils.escape_markdown(nickname)
                if nickname else "*Original name restored*"
            )

            await self.send_log(
                guild,
                "Nickname Restored" if is_reset else "Nickname Updated",
                f"**Member:** {member.mention}\n"
                f"**Old:** {discord.utils.escape_markdown(old_name)}\n"
                f"**New:** {new_text}",
                member
            )

    # ---------- listeners ----------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild:
            return

        config = get_config(message.guild.id)

        channel_id = config.get("panel_channel_id")

        if not channel_id:
            return

        if message.channel.id != int(channel_id):
            return

        # Ignore this bot's own messages (rules message, notices).
        if self.bot.user and message.author.id == self.bot.user.id:
            return

        # Keep the rules message (if posted) at the bottom of the channel.
        self.schedule_rules_repost(message.guild)

        if message.author.bot:
            return

        # Do not process bot commands as nickname submissions.
        ctx = await self.bot.get_context(message)

        if ctx.valid:
            return

        await self.process_nickname(message, message.content)

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        """Puts the nickname back if someone changes a locked nickname."""
        if before.nick == after.nick:
            return

        config = CONFIGS.get(str(after.guild.id))

        if not config:
            return

        data = config.get("locked", {}).get(str(after.id))

        if data is None:
            return

        wanted = data.get("nickname")

        if after.nick == wanted:
            return

        try:
            await after.edit(nick=wanted, reason="Nickname is locked")
        except discord.HTTPException:
            log.warning(
                "Could not restore locked nickname for %s in %s.",
                after.id,
                after.guild.id
            )

    @commands.Cog.listener()
    async def on_member_join(self, member):
        """Re-applies a locked nickname when the member comes back."""
        config = CONFIGS.get(str(member.guild.id))

        if not config:
            return

        data = config.get("locked", {}).get(str(member.id))

        if data is None or not data.get("nickname"):
            return

        try:
            await member.edit(
                nick=data["nickname"],
                reason="Nickname is locked"
            )
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        """If the rules message is deleted by hand, stop the sticky."""
        if payload.guild_id is None:
            return

        config = CONFIGS.get(str(payload.guild_id))

        if not config:
            return

        if config.get("rules_message_id") != payload.message_id:
            return

        config["rules_channel_id"] = None
        config["rules_message_id"] = None
        await save_configs()

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        key = str(channel.guild.id)

        if key not in CONFIGS:
            return

        config = CONFIGS[key]
        changed = False

        if config.get("panel_channel_id") == channel.id:
            config["panel_channel_id"] = None
            config["rules_channel_id"] = None
            config["rules_message_id"] = None
            changed = True

        if config.get("log_channel_id") == channel.id:
            config["log_channel_id"] = None
            changed = True

        if changed:
            await save_configs()

    # =====================================================
    # SLASH: /nick
    # =====================================================

    async def cog_app_command_error(self, interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            embed = simple_embed(
                "You don't have permission to use this command."
            )
        else:
            original = getattr(error, "original", error)

            log.error(
                "Nickname slash command error (/%s): %r",
                getattr(interaction.command, "qualified_name", "?"),
                original,
                exc_info=original
            )

            embed = simple_embed("The command failed. Please try again.")

        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(
                    embed=embed,
                    ephemeral=True
                )
        except discord.HTTPException:
            pass

    @staticmethod
    async def slash_say(interaction, text, title=None):
        """Ephemeral answer for a command that already deferred."""
        await interaction.followup.send(
            embed=simple_embed(text, title),
            ephemeral=True
        )

    # ----- /nick channel ... -----

    @channel_group.command(
        name="setup",
        description="Launch the nickname setup wizard."
    )
    @app_commands.describe(
        channel="Channel where members type their nickname",
        log_channel="Channel where nickname changes are logged"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def slash_channel_setup(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None,
        log_channel: Optional[discord.TextChannel] = None
    ):
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        config = get_config(guild.id)
        note = None
        had_rules = bool(config.get("rules_message_id"))

        if channel is not None:
            config["panel_channel_id"] = channel.id
            config["enabled"] = True

        if log_channel is not None:
            config["log_channel_id"] = log_channel.id

        await save_configs()

        if channel is not None and had_rules:
            posted = await self.update_rules_message(guild, repost=True)

            if not posted:
                note = (
                    f"I couldn't move the rules to {channel.mention}. "
                    "Check my Send Messages and Embed Links permissions."
                )

        elif channel is not None:
            note = (
                "The rules message is optional and was not posted. "
                "Press **Post Rules** below if you want it."
            )

        view = NickPanel(self, guild, interaction.user, interaction)

        await interaction.followup.send(
            content=note,
            embed=view.panel_embed(),
            view=view,
            ephemeral=True
        )

    @channel_group.command(
        name="config",
        description="Opens the nickname configuration dashboard."
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def slash_channel_config(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        view = NickPanel(
            self,
            interaction.guild,
            interaction.user,
            interaction
        )

        await interaction.followup.send(
            embed=view.panel_embed(),
            view=view,
            ephemeral=True
        )

    @channel_group.command(
        name="reset",
        description="Resets and disables the nickname request system."
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def slash_channel_reset(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        config = get_config(guild.id)

        await self.delete_rules_message(guild)

        config["panel_channel_id"] = None
        config["enabled"] = False

        await save_configs()

        await self.slash_say(
            interaction,
            "The nickname channel has been reset and the system is now "
            "**disabled**. Use `/nick channel setup` to start again.",
            "Nickname System Reset"
        )

    # ----- /nick user commands -----

    @nick_group.command(
        name="set",
        description="Sets a user's nickname."
    )
    @app_commands.describe(
        user="The member to change",
        nickname="The new nickname"
    )
    @app_commands.checks.has_permissions(manage_nicknames=True)
    async def slash_nick_set(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        nickname: str
    ):
        await interaction.response.defer(ephemeral=True)

        config = get_config(interaction.guild_id)

        if lock_info(config, user.id) is not None:
            return await self.slash_say(
                interaction,
                f"{user.mention}'s nickname is locked. "
                "Use `/nick unlock` first."
            )

        try:
            nickname = validate_nickname(nickname, config)
            await self.set_member_nickname(user, nickname)

        except ValueError as error:
            return await self.slash_say(interaction, str(error))

        except (discord.HTTPException, RuntimeError) as error:
            return await self.slash_say(interaction, str(error))

        await self.forget_original(interaction.guild_id, user.id)

        await self.slash_say(
            interaction,
            f"Updated {user.mention}'s nickname to "
            f"**{discord.utils.escape_markdown(nickname)}**."
        )

        await self.send_log(
            interaction.guild,
            "Nickname Changed by Staff",
            f"**Member:** {user.mention}\n"
            f"**Moderator:** {interaction.user.mention}\n"
            f"**New:** {discord.utils.escape_markdown(nickname)}",
            user
        )

    @nick_group.command(
        name="reset",
        description="Resets a user's nickname."
    )
    @app_commands.describe(user="The member whose nickname should be removed")
    @app_commands.checks.has_permissions(manage_nicknames=True)
    async def slash_nick_reset(
        self,
        interaction: discord.Interaction,
        user: discord.Member
    ):
        await interaction.response.defer(ephemeral=True)

        config = get_config(interaction.guild_id)

        if lock_info(config, user.id) is not None:
            return await self.slash_say(
                interaction,
                f"{user.mention}'s nickname is locked. "
                "Use `/nick unlock` first."
            )

        try:
            await self.set_member_nickname(user, None)

        except (discord.HTTPException, RuntimeError) as error:
            return await self.slash_say(interaction, str(error))

        await self.forget_original(interaction.guild_id, user.id)

        await self.slash_say(
            interaction,
            f"Reset nickname for {user.mention}."
        )

        await self.send_log(
            interaction.guild,
            "Nickname Reset",
            f"**Member:** {user.mention}\n"
            f"**Moderator:** {interaction.user.mention}",
            user
        )

    @nick_group.command(
        name="lock",
        description="Locks a user's nickname."
    )
    @app_commands.describe(
        user="The member whose nickname should be locked",
        nickname="Optional: set this nickname and lock it "
                 "(default: lock the current nickname)"
    )
    @app_commands.checks.has_permissions(manage_nicknames=True)
    async def slash_nick_lock(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        nickname: Optional[str] = None
    ):
        await interaction.response.defer(ephemeral=True)

        config = get_config(interaction.guild_id)

        if nickname is not None:
            try:
                nickname = validate_nickname(nickname, config)
            except ValueError as error:
                return await self.slash_say(interaction, str(error))

        target = nickname if nickname is not None else user.nick

        config["locked"][str(user.id)] = {
            "nickname": target,
            "moderator": interaction.user.id
        }
        await save_configs()

        if nickname is not None and user.nick != nickname:
            try:
                await self.set_member_nickname(user, nickname)

            except (discord.HTTPException, RuntimeError) as error:
                config["locked"].pop(str(user.id), None)
                await save_configs()

                return await self.slash_say(interaction, str(error))

        if nickname is not None:
            await self.forget_original(interaction.guild_id, user.id)

        shown = (
            f"**{discord.utils.escape_markdown(target)}**"
            if target else "**no nickname**"
        )

        await self.slash_say(
            interaction,
            f"<:privacy:1568284026274582660> {user.mention}'s nickname is now locked to {shown}."
        )

        await self.send_log(
            interaction.guild,
            "Nickname Locked",
            f"**Member:** {user.mention}\n"
            f"**Moderator:** {interaction.user.mention}\n"
            f"**Locked to:** {shown}",
            user
        )

    @nick_group.command(
        name="unlock",
        description="Unlocks a user's nickname."
    )
    @app_commands.describe(user="The member whose nickname should be unlocked")
    @app_commands.checks.has_permissions(manage_nicknames=True)
    async def slash_nick_unlock(
        self,
        interaction: discord.Interaction,
        user: discord.Member
    ):
        await interaction.response.defer(ephemeral=True)

        config = get_config(interaction.guild_id)

        if config["locked"].pop(str(user.id), None) is None:
            return await self.slash_say(
                interaction,
                f"{user.mention}'s nickname is not locked."
            )

        await save_configs()

        await self.slash_say(
            interaction,
            f"<:privacy:1568284026274582660> {user.mention}'s nickname has been unlocked."
        )

        await self.send_log(
            interaction.guild,
            "Nickname Unlocked",
            f"**Member:** {user.mention}\n"
            f"**Moderator:** {interaction.user.mention}",
            user
        )

    @nick_group.command(
        name="view",
        description="Shows a user's current nickname and lock status."
    )
    @app_commands.describe(user="The member to look at")
    @app_commands.checks.has_permissions(manage_nicknames=True)
    async def slash_nick_view(
        self,
        interaction: discord.Interaction,
        user: discord.Member
    ):
        await interaction.response.defer(ephemeral=True)

        config = get_config(interaction.guild_id)
        data = lock_info(config, user.id)

        current = (
            f"`{discord.utils.escape_markdown(user.nick)}`"
            if user.nick else "`None`"
        )

        if data is None:
            status = "🔓 Not locked"
        else:
            locked_to = data.get("nickname")
            status = (
                f"🔒 Locked to `{discord.utils.escape_markdown(locked_to)}`"
                if locked_to else "🔒 Locked (no nickname)"
            )

        remaining = cooldown_remaining(config, user.id)

        cooldown = (
            f"`{fmt_seconds(remaining)}` left"
            if remaining > 0 else "`None`"
        )

        await self.slash_say(
            interaction,
            f"**Member:** {user.mention}\n"
            f"**Display name:** `{discord.utils.escape_markdown(user.display_name)}`\n"
            f"**Server nickname:** {current}\n"
            f"**Lock status:** {status}\n"
            f"**Change cooldown:** {cooldown}",
            "Nickname Info"
        )

    # =====================================================
    # PREFIX COMMANDS
    # =====================================================

    @commands.command(name="nicksetup", aliases=["setnick", "nickpanel"])
    @commands.has_guild_permissions(manage_guild=True)
    async def nicksetup(self, ctx):
        """Open the nickname setup panel (channel, rules, limits)"""
        view = NickPanel(self, ctx.guild, ctx.author)

        view.message = await ctx.send(
            embed=view.panel_embed(),
            view=view
        )

    @commands.command(name="nicksetchannel")
    @commands.has_guild_permissions(manage_guild=True)
    async def nicksetchannel(
        self,
        ctx,
        channel: discord.TextChannel = None
    ):
        """Set the nickname channel and post the rules embed there"""
        channel = channel or ctx.channel

        config = get_config(ctx.guild.id)
        had_rules = bool(config.get("rules_message_id"))
        config["panel_channel_id"] = channel.id

        await save_configs()

        if not had_rules:
            return await say(
                ctx,
                f"Nickname channel set to {channel.mention}. "
                f"Use `{ctx.clean_prefix}nickpostrules` if you also "
                "want the rules posted there (optional)."
            )

        posted = await self.update_rules_message(ctx.guild, repost=True)

        if posted:
            await say(
                ctx,
                f"Nickname channel set to {channel.mention} and the "
                "rules were moved there."
            )
        else:
            await say(
                ctx,
                f"Nickname channel set to {channel.mention}, but I "
                "couldn't move the rules there. Check my Send Messages "
                "and Embed Links permissions."
            )

    @commands.command(name="nickpostrules")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickpostrules(self, ctx):
        """Post the rules embed again in the nickname channel"""
        channel = self.panel_channel(ctx.guild)

        if channel is None:
            return await say(
                ctx,
                f"Set a nickname channel first with "
                f"`{ctx.clean_prefix}nicksetup`."
            )

        posted = await self.update_rules_message(ctx.guild, repost=True)

        await say(
            ctx,
            f"Rules posted in {channel.mention}. They will always stay "
            "at the bottom of the channel."
            if posted else
            "I couldn't post the rules. Check my permissions."
        )

    @commands.command(name="nickremoverules")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickremoverules(self, ctx):
        """Delete the rules message from the nickname channel"""
        config = get_config(ctx.guild.id)

        if not config.get("rules_message_id"):
            return await say(ctx, "The rules message is not posted.")

        await self.remove_rules_message(ctx.guild)

        await say(
            ctx,
            "The rules message was removed. Use "
            f"`{ctx.clean_prefix}nickpostrules` to post it again."
        )

    @commands.command(name="nickconfig")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickconfig(self, ctx):
        """Show the nickname settings"""
        config = get_config(ctx.guild.id)

        await ctx.reply(
            embed=config_embed(
                ctx.guild,
                config,
                "Nickname Configuration"
            ),
            mention_author=False
        )

    @commands.command(name="nicklogchannel")
    @commands.has_guild_permissions(manage_guild=True)
    async def nicklogchannel(
        self,
        ctx,
        channel: discord.TextChannel
    ):
        """Set the nickname log channel"""
        config = get_config(ctx.guild.id)
        config["log_channel_id"] = channel.id

        await save_configs()

        await say(ctx, f"Nickname log channel set to {channel.mention}.")

    @commands.command(name="nickcooldown")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickcooldown(self, ctx, duration: str):
        """Set the cooldown between nickname changes (e.g. 30m, 0 = off)"""
        try:
            seconds = parse_duration(duration)
        except ValueError as error:
            return await say(ctx, str(error))

        config = get_config(ctx.guild.id)
        config["cooldown"] = seconds

        await save_configs()
        await self.update_rules_message(ctx.guild)

        await say(
            ctx,
            f"Nickname cooldown set to `{fmt_cooldown(seconds)}`."
        )

    @commands.command(name="nicklimit")
    @commands.has_guild_permissions(manage_guild=True)
    async def nicklimit(self, ctx, minimum: int, maximum: int):
        """Set the minimum and maximum nickname length"""
        if minimum < 1 or maximum > 32 or minimum > maximum:
            return await say(
                ctx,
                "Use valid limits. Minimum must be at least 1, "
                "maximum cannot exceed 32."
            )

        config = get_config(ctx.guild.id)
        config["min_length"] = minimum
        config["max_length"] = maximum

        await save_configs()
        await self.update_rules_message(ctx.guild)

        await say(ctx, f"Nickname length set to `{minimum}-{maximum}`.")

    @commands.command(name="nickrules")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickrules(self, ctx, *, rules: str):
        """Set the rules shown in the nickname channel (separate with |)"""
        new_rules = [
            rule.strip()[:200]
            for rule in rules.split("|")
            if rule.strip()
        ][:15]

        if not new_rules:
            return await say(ctx, "Please provide at least one rule.")

        config = get_config(ctx.guild.id)
        config["rules"] = new_rules

        await save_configs()
        await self.update_rules_message(ctx.guild)

        await say(
            ctx,
            "\n".join(
                f"**{i}.** {rule}"
                for i, rule in enumerate(new_rules, 1)
            ),
            "Nickname rules updated"
        )

    async def edit_list(self, ctx, key, label, action, value, command):
        config = get_config(ctx.guild.id)
        items = config[key]

        if action == "list":
            text = (
                ", ".join(f"`{item}`" for item in items)
                or f"No blocked {label}."
            )

            return await say(ctx, text[:4000], f"Blocked {label}")

        if not value or not value.strip():
            return await say(
                ctx,
                f"Usage: `{ctx.clean_prefix}{command} add/remove <value>`"
            )

        value = value.strip()[:40]

        if action == "add":
            if value.casefold() in (item.casefold() for item in items):
                return await say(ctx, f"`{value}` is already blocked.")

            items.append(value)
            message = f"Added `{value}` to the blocked {label}."

        else:
            remaining = [
                item for item in items
                if item.casefold() != value.casefold()
            ]

            if len(remaining) == len(items):
                return await say(
                    ctx,
                    f"`{value}` is not in the blocked {label}."
                )

            config[key] = remaining
            message = f"Removed `{value}` from the blocked {label}."

        await save_configs()
        await say(ctx, message)

    @commands.command(name="nickbadword")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickbadword(
        self,
        ctx,
        action: Literal["add", "remove", "list"],
        *,
        word: Optional[str] = None
    ):
        """Add, remove or list blocked words"""
        await self.edit_list(
            ctx, "badwords", "words", action, word, "nickbadword"
        )

    @commands.command(name="nickprefix")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickprefix(
        self,
        ctx,
        action: Literal["add", "remove", "list"],
        *,
        prefix: Optional[str] = None
    ):
        """Add, remove or list blocked name prefixes (e.g. Admin, Mod)"""
        await self.edit_list(
            ctx, "blocked_prefixes", "prefixes", action, prefix, "nickprefix"
        )

    @commands.command(name="nickemoji")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickemoji(
        self,
        ctx,
        mode: Literal["end", "none", "any"]
    ):
        """Choose where emojis are allowed: end, none or any"""
        config = get_config(ctx.guild.id)
        config["emoji_mode"] = mode

        await save_configs()
        await self.update_rules_message(ctx.guild)

        await say(ctx, f"Emoji mode set to `{EMOJI_LABELS[mode]}`.")

    @commands.command(name="nickbypass")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickbypass(
        self,
        ctx,
        action: Literal["add", "remove", "list"],
        role: Optional[discord.Role] = None
    ):
        """Add, remove or list roles that skip the nickname cooldown"""
        config = get_config(ctx.guild.id)
        roles = config.setdefault("bypass_roles", [])

        if action == "list":
            text = (
                " ".join(f"<@&{role_id}>" for role_id in roles)
                or "No bypass roles."
            )

            return await say(ctx, text, "Bypass roles")

        if role is None:
            return await say(
                ctx,
                f"Usage: `{ctx.clean_prefix}nickbypass add/remove @Role`"
            )

        if action == "add":
            if role.id not in roles:
                roles.append(role.id)

            await say(ctx, f"{role.mention} can now skip the cooldown.")

        else:
            if role.id in roles:
                roles.remove(role.id)

            await say(ctx, f"Removed {role.mention} from the bypass list.")

        await save_configs()

    @commands.command(name="nickenable")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickenable(self, ctx):
        """Turn the nickname system on"""
        config = get_config(ctx.guild.id)
        config["enabled"] = True

        await save_configs()

        await say(ctx, "Nickname system enabled.")

    @commands.command(name="nickdisable")
    @commands.has_guild_permissions(manage_guild=True)
    async def nickdisable(self, ctx):
        """Turn the nickname system off"""
        config = get_config(ctx.guild.id)
        config["enabled"] = False

        await save_configs()

        await say(ctx, "Nickname system disabled.")

    @commands.command(name="nickreset")
    @commands.has_guild_permissions(manage_nicknames=True)
    async def nickreset(
        self,
        ctx,
        member: discord.Member
    ):
        """Remove a member's nickname"""
        config = get_config(ctx.guild.id)

        if lock_info(config, member.id) is not None:
            return await say(
                ctx,
                f"{member.mention}'s nickname is locked. "
                "Use `/nick unlock` first."
            )

        try:
            await self.set_member_nickname(member, None)

        except (discord.HTTPException, RuntimeError) as error:
            return await say(ctx, str(error))

        await self.forget_original(ctx.guild.id, member.id)

        await say(ctx, f"Reset nickname for {member.mention}.")

        await self.send_log(
            ctx.guild,
            "Nickname Reset",
            f"**Member:** {member.mention}\n"
            f"**Moderator:** {ctx.author.mention}",
            member
        )

    @commands.command(name="nickset")
    @commands.has_guild_permissions(manage_nicknames=True)
    async def nickset(
        self,
        ctx,
        member: discord.Member,
        *,
        nickname: str
    ):
        """Set a member's nickname (follows the nickname rules)"""
        config = get_config(ctx.guild.id)

        if lock_info(config, member.id) is not None:
            return await say(
                ctx,
                f"{member.mention}'s nickname is locked. "
                "Use `/nick unlock` first."
            )

        try:
            nickname = validate_nickname(nickname, config)
            await self.set_member_nickname(member, nickname)

        except ValueError as error:
            return await say(ctx, str(error))

        except (discord.HTTPException, RuntimeError) as error:
            return await say(ctx, str(error))

        await self.forget_original(ctx.guild.id, member.id)

        await say(ctx, f"Updated {member.mention}'s nickname.")

        await self.send_log(
            ctx.guild,
            "Nickname Changed by Staff",
            f"**Member:** {member.mention}\n"
            f"**Moderator:** {ctx.author.mention}\n"
            f"**New:** {discord.utils.escape_markdown(nickname)}",
            member
        )



async def setup(bot):
    await bot.add_cog(NicknameManager(bot))