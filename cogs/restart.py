import json
import os
import subprocess
import sys
import time

import discord
from discord import app_commands
from discord.ext import commands

OFFICIAL_GUILD_ID = 1572261450137731082 # <- apnar official server er ID
STATE_FILE = os.path.join("data", "restart_state.json")

try:
    from core.embeds import BRAND_COLOR
except Exception:
    BRAND_COLOR = discord.Color.from_rgb(88, 101, 242)


def make_embed(title: str, description: str) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description,
        color=BRAND_COLOR,
    )
    return embed


class Restart(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._ready_done = False

    @commands.Cog.listener()
    async def on_ready(self):
        if self._ready_done:
            return
        self._ready_done = True

        # Slash command shudhu official server e register hobe
        try:
            await self.bot.tree.sync(guild=discord.Object(id=OFFICIAL_GUILD_ID))
        except Exception as e:
            print(f"Restart command sync failed: {e!r}")

        # Restart er por message edit kore "done" dekhano
        await self._finish_restart_message()

    async def _finish_restart_message(self):
        if not os.path.exists(STATE_FILE):
            return

        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
            os.remove(STATE_FILE)

            channel = self.bot.get_channel(state["channel_id"]) or await self.bot.fetch_channel(
                state["channel_id"]
            )
            message = await channel.fetch_message(state["message_id"])

            took = max(time.time() - state["started_at"], 0)

            embed = make_embed(
                "✅ Restart Complete",
                f"Bot is back online.\nTook **{took:.1f}s**",
            )
            await message.edit(embed=embed)

        except Exception as e:
            print(f"Could not update restart message: {e!r}")

    @commands.hybrid_command(name="restart", description="Restart the bot (owner only)")
    @app_commands.guilds(discord.Object(id=OFFICIAL_GUILD_ID))
    @app_commands.default_permissions(administrator=True)
    @commands.guild_only()
    async def restart(self, ctx: commands.Context):
        if not self.bot.is_owner_id(ctx.author.id):
            return await ctx.reply(
                embed=make_embed("❌ Access Denied", "Only the bot owner can use this."),
                ephemeral=True,
            )

        if ctx.guild.id != OFFICIAL_GUILD_ID:
            return await ctx.reply(
                embed=make_embed("❌ Not Available", "This command works only in the official server."),
                ephemeral=True,
            )

        message = await ctx.reply(
            embed=make_embed("🔄 Restarting", "Please wait a moment...")
        )

        # Restart er por message khuje pawar jonno save kore rakhi
        try:
            os.makedirs("data", exist_ok=True)
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "channel_id": ctx.channel.id,
                        "message_id": message.id,
                        "started_at": time.time(),
                    },
                    f,
                )
        except Exception as e:
            print(f"Could not save restart state: {e!r}")

        await self.bot.close()

        if os.name == "nt":
            subprocess.Popen([sys.executable] + sys.argv)
            os._exit(0)
        else:
            os.execv(sys.executable, [sys.executable] + sys.argv)


async def setup(bot):
    await bot.add_cog(Restart(bot))