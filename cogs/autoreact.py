import re
import discord
from discord.ext import commands

REACT_EMOJI = "❤️"

# welcome, wellcome, welcomeee, wlcm, bangla shobdo
WELCOME_REGEX = re.compile(r"\bwel+come+\b|\bwlcm\b|স্বাগতম|ওয়েলকাম", re.IGNORECASE)

class AutoReact(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        # kono real member mention kora ache (bot ba nijeke bad diye)
        targets = [m for m in message.mentions if not m.bot and m.id != message.author.id]
        if not targets:
            return

        # welcome likha ache kina
        if not WELCOME_REGEX.search(message.content):
            return

        if not message.channel.permissions_for(message.guild.me).add_reactions:
            return

        try:
            await message.add_reaction(REACT_EMOJI)
        except discord.HTTPException:
            pass

async def setup(bot):
    await bot.add_cog(AutoReact(bot))