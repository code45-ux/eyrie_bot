import aiohttp
import discord
from discord.ext import commands

# key: (verb in the message, emoji, button text)
ACTIONS = {
    "kiss": ("kisses", "💋", "Kiss Back"),
    "hug": ("hugs", "🤗", "Hug Back"),
    "pat": ("pats", "✨", "Pat Back"),
    "cuddle": ("cuddles", "💞", "Cuddle Back"),
    "slap": ("slaps", "👋", "Slap Back"),
}

# Free anime GIF API, no key needed.
API_URL = "https://nekos.best/api/v2/{}"


async def fetch_gif(key):
    """Returns a random anime GIF url for the action, or None if it failed."""
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(API_URL.format(key)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                return data["results"][0]["url"]
    except (aiohttp.ClientError, KeyError, IndexError, TimeoutError):
        return None


def build_embed(author, target, key, url):
    verb, emoji, _ = ACTIONS[key]
    embed = discord.Embed(
        description=f"**{author.display_name}** {verb} "
                    f"**{target.display_name}** {emoji}"
    )
    embed.set_image(url=url)
    return embed


class BackView(discord.ui.View):
    """The red 'Kiss Back' button. Only the person who got kissed can press it."""

    def __init__(self, key, author, target):
        super().__init__(timeout=120)
        self.key = key
        self.author = author
        self.target = target
        self.message = None
        self.back.label = ACTIONS[key][2]

    async def interaction_check(self, interaction):
        if interaction.user.id != self.target.id:
            await interaction.response.send_message(
                f"This button is only for {self.target.display_name}.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self):
        if self.message:
            self.back.disabled = True
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Back", style=discord.ButtonStyle.danger)
    async def back(self, interaction, button):
        await interaction.response.defer()

        url = await fetch_gif(self.key)

        if not url:
            return await interaction.followup.send(
                "Could not get a GIF right now, try again.",
                ephemeral=True,
            )

        # One use only
        button.disabled = True
        await interaction.message.edit(view=self)

        await interaction.followup.send(
            embed=build_embed(self.target, self.author, self.key, url)
        )
        self.stop()


class Roleplay(commands.Cog):
    emoji = "💞"
    desc = "Kiss, hug, pat, cuddle, slap with anime GIFs"

    def __init__(self, bot):
        self.bot = bot

    async def run_action(self, ctx, key, member):
        if member.id == ctx.author.id:
            return await ctx.send(
                f"You can't {key} yourself.",
                ephemeral=True,
            )

        url = await fetch_gif(key)

        if not url:
            return await ctx.send(
                "Could not get a GIF right now, try again.",
                ephemeral=True,
            )

        embed = build_embed(ctx.author, member, key, url)

        # No 'Back' button when the target is a bot (bots cannot press it)
        if member.bot:
            return await ctx.send(embed=embed)

        view = BackView(key, ctx.author, member)
        view.message = await ctx.send(embed=embed, view=view)

    @commands.hybrid_command(name="kiss")
    @commands.guild_only()
    async def kiss(self, ctx, member: discord.Member):
        """Kiss someone"""
        await self.run_action(ctx, "kiss", member)

    @commands.hybrid_command(name="hug")
    @commands.guild_only()
    async def hug(self, ctx, member: discord.Member):
        """Hug someone"""
        await self.run_action(ctx, "hug", member)

    @commands.hybrid_command(name="pat")
    @commands.guild_only()
    async def pat(self, ctx, member: discord.Member):
        """Pat someone"""
        await self.run_action(ctx, "pat", member)

    @commands.hybrid_command(name="cuddle")
    @commands.guild_only()
    async def cuddle(self, ctx, member: discord.Member):
        """Cuddle someone"""
        await self.run_action(ctx, "cuddle", member)

    @commands.hybrid_command(name="slap")
    @commands.guild_only()
    async def slap(self, ctx, member: discord.Member):
        """Slap someone"""
        await self.run_action(ctx, "slap", member)


async def setup(bot):
    await bot.add_cog(Roleplay(bot))