# cogs/annoy.py
import discord
from discord.ext import commands


def make_embed(text: str) -> discord.Embed:
    return discord.Embed(description=text)


class Annoy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # guild_id -> set of user_ids
        self.annoyed: dict[int, set[int]] = {}

    # ---------- Toggle ----------
    @commands.hybrid_command(name="annoy", description="Toggle annoy mode on a member")
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def annoy(self, ctx: commands.Context, member: discord.Member):
        if member.bot:
            return await ctx.send(embed=make_embed("You can't annoy a bot."))
        if member.top_role >= ctx.guild.me.top_role:
            return await ctx.send(embed=make_embed("My role is not high enough for that member."))

        users = self.annoyed.setdefault(ctx.guild.id, set())

        if member.id in users:
            users.discard(member.id)
            await ctx.send(embed=make_embed(f"Annoy mode **OFF** for {member.mention}."))
        else:
            users.add(member.id)
            await ctx.send(embed=make_embed(f"Annoy mode **ON** for {member.mention}."))
            if member.voice and member.voice.channel:
                try:
                    await member.move_to(None, reason="Annoy mode")
                except discord.HTTPException:
                    pass

    # ---------- Force OFF ----------
    @commands.hybrid_command(name="unannoy", description="Turn off annoy mode for a member")
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def unannoy(self, ctx: commands.Context, member: discord.Member):
        users = self.annoyed.get(ctx.guild.id, set())
        if member.id not in users:
            return await ctx.send(embed=make_embed(f"{member.mention} is not in annoy mode."))
        users.discard(member.id)
        await ctx.send(embed=make_embed(f"Annoy mode **OFF** for {member.mention}."))

    # ---------- List ----------
    @commands.hybrid_command(name="annoylist", description="Show annoyed members")
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def annoylist(self, ctx: commands.Context):
        users = self.annoyed.get(ctx.guild.id, set())
        if not users:
            return await ctx.send(embed=make_embed("No one is in annoy mode."))
        await ctx.send(embed=make_embed("Annoyed: " + ", ".join(f"<@{u}>" for u in users)))

    # ---------- Voice: disconnect every time they join ----------
    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if after.channel is None:
            return
        if member.id in self.annoyed.get(member.guild.id, set()):
            try:
                await member.move_to(None, reason="Annoy mode")
            except discord.HTTPException:
                pass

    # ---------- Messages: auto delete ----------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot:
            return
        if message.author.id in self.annoyed.get(message.guild.id, set()):
            try:
                await message.delete()
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(Annoy(bot))