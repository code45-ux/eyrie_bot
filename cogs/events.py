
import logging
import traceback
import uuid

import discord
from discord.ext import commands

from core import embeds
from core.utils import fill

log = logging.getLogger("amythical")

DEFAULT_MENTION = (
    "Hey {mention}! My prefix here is `{prefix}` — "
    "use `{prefix}help` or `/help` to see everything I can do."
)


class Events(commands.Cog):
    hidden = True

    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or message.guild is None or self.bot.user is None:
            return

        if message.content.strip() in (
            f"<@{self.bot.user.id}>",
            f"<@!{self.bot.user.id}>",
        ):
            guild = message.guild

            text = (
                self.bot.cfg.get(guild.id, "mention_msg")
                or DEFAULT_MENTION
            )

            text = fill(
                text,
                mention=message.author.mention,
                user=message.author.display_name,
                prefix=self.bot.prefix_for(guild),
                server=guild.name,
            )

            await message.reply(
                embed=embeds.make(self.bot, guild, text),
                mention_author=False,
            )

    @commands.command(name="clearguildcmds", hidden=True)
    @commands.is_owner()
    async def clear_guild_commands(self, ctx):
        """Remove old server-specific slash commands."""
        await ctx.send(
            "Cleaning old server-specific slash commands..."
        )

        total = 0
        failed = 0

        for guild in self.bot.guilds:
            try:
                guild_ref = discord.Object(id=guild.id)

                self.bot.tree.clear_commands(guild=guild_ref)
                synced = await self.bot.tree.sync(guild=guild_ref)

                total += len(synced)

                log.info(
                    "Cleared guild-specific commands for %s (%s)",
                    guild.name,
                    guild.id,
                )

            except discord.HTTPException:
                failed += 1
                log.exception(
                    "Could not clear guild commands for %s (%s)",
                    guild.name,
                    guild.id,
                )

        await ctx.send(
            f"Guild command cleanup finished.\n"
            f"Remaining guild commands: **{total}**\n"
            f"Failed servers: **{failed}**\n"
            f"Global slash commands were not intentionally deleted."
        )

    @commands.Cog.listener()
    async def on_command_error(self, ctx, error):
        while getattr(error, "original", None) is not None:
            error = error.original

        if isinstance(error, commands.CommandNotFound):
            return

        prefix = self.bot.prefix_for(ctx.guild)

        if isinstance(error, commands.MissingPermissions):
            permissions = ", ".join(
                permission.replace("_", " ").title()
                for permission in error.missing_permissions
            )
            return await embeds.fail(
                ctx,
                f"You need **{permissions}** permission to use this.",
            )

        if isinstance(error, commands.BotMissingPermissions):
            permissions = ", ".join(
                permission.replace("_", " ").title()
                for permission in error.missing_permissions
            )
            return await embeds.fail(
                ctx,
                f"I need **{permissions}** permission to do that.",
            )

        if isinstance(error, commands.NoPrivateMessage):
            return await embeds.fail(
                ctx,
                "This command only works inside a server.",
            )

        if isinstance(error, commands.CommandOnCooldown):
            return await embeds.fail(
                ctx,
                f"Slow down! Try again in **{error.retry_after:.1f}s**.",
            )

        if isinstance(error, commands.CheckFailure):
            message = str(error)

            if not message or "check functions" in message:
                message = "You can't use this command here."

            return await embeds.fail(ctx, message)

        if isinstance(error, commands.UserInputError):
            command = ctx.command

            usage = (
                f"{prefix}{command.qualified_name} {command.signature}".strip()
                if command
                else ""
            )

            return await embeds.fail(
                ctx,
                f"{error}\n\n**Usage:** `{usage}`",
            )

        if isinstance(error, discord.Forbidden):
            log.warning(
                "Forbidden in '%s' (guild %s, channel %s): code=%s text=%s",
                ctx.command,
                ctx.guild,
                ctx.channel,
                error.code,
                error.text,
            )

            return await embeds.fail(
                ctx,
                "Discord refused this action.\n"
                f"**Reason from Discord:** {error.text or 'unknown'} "
                f"(code `{error.code}`)\n"
                "Check my role position and channel permissions.",
            )

        error_id = uuid.uuid4().hex[:8].upper()

        log.error(
            "[%s] command '%s' failed in guild %s",
            error_id,
            ctx.command,
            ctx.guild,
            exc_info=(type(error), error, error.__traceback__),
        )

        try:
            await embeds.fail(
                ctx,
                "Something went wrong.\n"
                f"Error ID: `{error_id}` — send this to the bot owner.",
            )
        except discord.HTTPException:
            pass

        if ctx.guild is None:
            return

        channel_id = self.bot.cfg.get_int(ctx.guild.id, "error_log")
        channel = ctx.guild.get_channel(channel_id) if channel_id else None

        if channel is not None:
            traceback_text = "".join(
                traceback.format_exception(
                    type(error),
                    error,
                    error.__traceback__,
                )
            )[-1700:]

            try:
                await channel.send(
                    f"**Error `{error_id}`** in `{ctx.command}` "
                    f"by {ctx.author}\n"
                    f"```py\n{traceback_text}\n```"
                )
            except discord.HTTPException:
                log.exception(
                    "Could not send error log to channel %s",
                    channel.id,
                )


async def setup(bot):
    await bot.add_cog(Events(bot))
