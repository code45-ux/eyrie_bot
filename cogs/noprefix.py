import json
import os
import re
import time

import discord
from discord.ext import commands

DATA_FILE = "data/noprefix.json"
WHITE = discord.Color.from_rgb(255, 255, 255)

ID_RE = re.compile(r"<@!?(\d{15,20})>|(\d{15,20})")

# duration support: s, m, h, d, w  (e.g. 30m, 2h, 7d, 1d12h)
DURATION_FULL_RE = re.compile(r"(?:\d+[smhdw])+", re.I)
DURATION_PART_RE = re.compile(r"(\d+)([smhdw])", re.I)
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
UNIT_NAMES = [("w", "week"), ("d", "day"), ("h", "hour"), ("m", "minute"), ("s", "second")]
MAX_SECONDS = 10 * 365 * 86400  # 10 years


def parse_duration(text: str):
    """'1h30m' -> 5400. Returns None if the text is not a valid duration."""
    text = text.strip().lower()
    if not DURATION_FULL_RE.fullmatch(text):
        return None
    total = sum(int(n) * UNITS[u] for n, u in DURATION_PART_RE.findall(text))
    if total <= 0 or total > MAX_SECONDS:
        return None
    return total


def format_duration(seconds: int) -> str:
    parts = []
    for key, name in UNIT_NAMES:
        value, seconds = divmod(seconds, UNITS[key])
        if value:
            parts.append(f"{value} {name}{'s' if value != 1 else ''}")
    return " ".join(parts) or "0 seconds"


def _load() -> dict:
    """Returns {user_id: expiry_timestamp or None (unlimited)}.

    Old files (a plain list of IDs) are converted automatically to unlimited.
    """
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if isinstance(raw, list):
        return {int(uid): None for uid in raw}
    return {int(uid): exp for uid, exp in raw.items()}


def _save(users: dict) -> None:
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump({str(uid): exp for uid, exp in users.items()}, f)


class UserOrID(commands.Converter):
    """Accepts a mention, a raw user ID, or a username.

    If the user can't be fetched, a bare discord.Object with the ID is returned,
    so an ID can still be removed from the list even if the account is gone.
    """

    async def convert(self, ctx: commands.Context, argument: str):
        match = ID_RE.fullmatch(argument.strip())
        if match:
            user_id = int(match.group(1) or match.group(2))
            user = ctx.bot.get_user(user_id)
            if user is None:
                try:
                    user = await ctx.bot.fetch_user(user_id)
                except discord.HTTPException:
                    user = None
            return user or discord.Object(id=user_id)
        return await commands.UserConverter().convert(ctx, argument)


def _mention(user) -> str:
    return f"<@{user.id}>"


class GlobalNoPrefix(commands.Cog):
    """Trusted users can run commands without a prefix in every server."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.users: dict = _load()
        self._original_prefix = None

    # ------------------------------------------------------------ helpers
    def _purge_expired(self) -> None:
        now = time.time()
        expired = [uid for uid, exp in self.users.items()
                   if exp is not None and exp <= now]
        if expired:
            for uid in expired:
                del self.users[uid]
            _save(self.users)

    def _is_active(self, user_id: int) -> bool:
        if user_id not in self.users:
            return False
        exp = self.users[user_id]
        if exp is None or exp > time.time():
            return True
        # expired -> remove automatically
        del self.users[user_id]
        _save(self.users)
        return False

    # ------------------------------------------------------------ prefix
    async def cog_load(self):
        # Wrap the bot's existing prefix function so per-server prefixes
        # (and the premium no-prefix feature) keep working as before.
        self._original_prefix = self.bot.command_prefix
        original = self._original_prefix

        async def wrapped(bot, message: discord.Message):
            result = original
            if callable(original):
                result = await discord.utils.maybe_coroutine(original, bot, message)
            prefixes = [result] if isinstance(result, str) else list(result)

            if self._is_active(message.author.id) and message.content:
                first_word = message.content.split(maxsplit=1)[0]
                # only allow an empty prefix when the first word is a real command,
                # so normal chat never triggers "command not found"
                if bot.get_command(first_word) is not None and "" not in prefixes:
                    prefixes.append("")  # must stay last so real prefixes match first
            return prefixes

        self.bot.command_prefix = wrapped

    async def cog_unload(self):
        if self._original_prefix is not None:
            self.bot.command_prefix = self._original_prefix

    # ------------------------------------------------------------ commands
    @commands.group(name="noprefix", invoke_without_command=True)
    @commands.is_owner()
    async def noprefix(self, ctx: commands.Context):
        p = ctx.clean_prefix
        await ctx.send(
            f"Usage:\n"
            f"`{p}noprefix close @user` - give noprefix (unlimited)\n"
            f"`{p}noprefix close @user 7d` - give noprefix for a time (`30m`, `2h`, `7d`, `1d12h`)\n"
            f"`{p}noprefix close remove @user` - remove noprefix (mention or user ID)\n"
            f"`{p}noprefix list` - show all",
            delete_after=20,
        )

    # ?noprefix close @user [time]  (or a user ID) -> add
    @noprefix.group(name="close", invoke_without_command=True)
    @commands.is_owner()
    async def np_close(self, ctx: commands.Context, user: UserOrID, duration: str = None):
        if isinstance(user, discord.Object):
            return await ctx.send(
                "I couldn't find a user with that ID. Check the ID and try again.")

        expiry = None
        seconds = None
        if duration is not None:
            seconds = parse_duration(duration)
            if seconds is None:
                return await ctx.send(
                    "Invalid time. Use like `30m`, `2h`, `7d` or `1d12h` "
                    "(s = seconds, m = minutes, h = hours, d = days, w = weeks).")
            expiry = int(time.time()) + seconds

        self._purge_expired()
        already = user.id in self.users
        self.users[user.id] = expiry
        _save(self.users)

        if seconds is None:
            duration_text = "**permanently** (unlimited)"
        else:
            duration_text = f"for **{format_duration(seconds)}** (ends <t:{expiry}:R>)"

        verb = "Updated" if already else "Added"
        await ctx.send(embed=discord.Embed(
            description=f"{verb} {_mention(user)} in **noprefix** {duration_text}. "
                        f"They can use commands without a prefix in all servers.",
            color=WHITE))

    # ?noprefix close remove @user  (or a user ID) -> remove
    @np_close.command(name="remove")
    @commands.is_owner()
    async def np_close_remove(self, ctx: commands.Context, user: UserOrID):
        self._purge_expired()
        if user.id not in self.users:
            return await ctx.send(f"{_mention(user)} is not in noprefix.")
        del self.users[user.id]
        _save(self.users)
        await ctx.send(embed=discord.Embed(
            description=f"Removed {_mention(user)} from **noprefix**.", color=WHITE))

    @noprefix.command(name="list")
    @commands.is_owner()
    async def np_list(self, ctx: commands.Context):
        self._purge_expired()
        if not self.users:
            return await ctx.send("No one is in noprefix yet.")
        lines = []
        for uid in sorted(self.users):
            exp = self.users[uid]
            when = "Unlimited" if exp is None else f"Ends <t:{int(exp)}:R>"
            lines.append(f"<@{uid}> (`{uid}`) - {when}")
        await ctx.send(embed=discord.Embed(
            title="Noprefix Users", description="\n".join(lines), color=WHITE))


async def setup(bot: commands.Bot):
    await bot.add_cog(GlobalNoPrefix(bot))