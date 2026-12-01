import difflib
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from core import embeds


PAGE_CHARS = 3500     # max characters of command text on one page
SELECT_SIZE = 25      # Discord limit: 25 options per dropdown
MAX_SELECTS = 3       # dropdowns shown (the first one also holds "Home")
NO_DESC = "No description available."


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def desc_for(cog) -> str:
    return (getattr(cog, "desc", None) or "View category commands")[:100]


def walk(cmds):
    """Get all visible prefix/hybrid commands recursively."""
    for cmd in sorted(cmds, key=lambda c: c.name.lower()):
        if cmd.hidden or not getattr(cmd, "enabled", True):
            continue

        if isinstance(cmd, commands.Group):
            yield from walk(cmd.commands)
        else:
            yield cmd


def walk_slash(cmds):
    """Get all slash commands (incl. slash groups) recursively."""
    for cmd in sorted(cmds, key=lambda c: c.name.lower()):
        if isinstance(cmd, app_commands.Group):
            yield from walk_slash(cmd.commands)
        else:
            yield cmd


def slash_usage(cmd) -> str:
    params = " ".join(
        f"<{p.name}>" if p.required else f"[{p.name}]"
        for p in cmd.parameters
    )
    return f"/{cmd.qualified_name}" + (f" {params}" if params else "")


def slash_desc(cmd) -> str:
    text = (cmd.description or "").strip()
    return NO_DESC if not text or text == "\u2026" else text


# ----------------------------------------------------------------------
# View (dropdowns + buttons)
# ----------------------------------------------------------------------

class HelpView(discord.ui.View):

    def __init__(self, cog, ctx, category=None):
        super().__init__(timeout=180)

        self.cog = cog
        self.ctx = ctx
        self.message = None

        self.category = category
        self.page = 0
        self.pages = 1

        if category:
            self.pages = len(cog.pages_for(ctx, category)[0])

        categories = cog.categories()

        # First dropdown = Home + 24 categories, the rest = 25 each
        first = [
            discord.SelectOption(
                label="Home",
                value="__home",
                description="Return to the main menu"
            )
        ]

        chunks = []
        first_cats = categories[:SELECT_SIZE - 1]
        rest = categories[SELECT_SIZE - 1:]

        chunks.append(first + [self._option(c) for c in first_cats])

        for i in range(0, len(rest), SELECT_SIZE):
            chunks.append([self._option(c) for c in rest[i:i + SELECT_SIZE]])

        for index, options in enumerate(chunks[:MAX_SELECTS]):

            select = discord.ui.Select(
                placeholder=(
                    "Select a module to see"
                    if index == 0
                    else f"More modules ({index + 1})"
                ),
                options=options,
                custom_id=f"eyrie_help_menu_{index}",
                row=index
            )

            select.callback = self.on_select
            self.add_item(select)

        self.sync()

    @staticmethod
    def _option(category):
        return discord.SelectOption(
            label=category.qualified_name[:100],
            value=category.qualified_name,
            description=desc_for(category)
        )

    def sync(self):
        """Enable/disable buttons depending on the current page."""
        in_category = self.category is not None

        self.prev_btn.disabled = not in_category or self.page <= 0
        self.next_btn.disabled = not in_category or self.page >= self.pages - 1
        self.home_btn.disabled = not in_category

    async def refresh(self, interaction):

        if self.category is None:
            self.pages = 1
            self.page = 0
            embed = self.cog.home_embed(self.ctx)
        else:
            self.pages = len(
                self.cog.pages_for(self.ctx, self.category)[0]
            )
            self.page = max(0, min(self.page, self.pages - 1))
            embed = self.cog.category_embed(
                self.ctx,
                self.category,
                self.page
            )

        self.sync()

        await interaction.response.edit_message(
            embed=embed,
            view=self
        )

    async def interaction_check(self, interaction):

        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message(
                "This help menu isn't yours!",
                ephemeral=True
            )
            return False

        return True

    async def on_select(self, interaction):

        value = interaction.data["values"][0]

        self.category = None if value == "__home" else value
        self.page = 0

        await self.refresh(interaction)

    @discord.ui.button(
        label="Prev",
        emoji="\u25c0\ufe0f",
        style=discord.ButtonStyle.secondary,
        row=3
    )
    async def prev_btn(self, interaction, button):
        self.page -= 1
        await self.refresh(interaction)

    @discord.ui.button(
        label="Home",
        emoji="\U0001f3e0",
        style=discord.ButtonStyle.secondary,
        row=3
    )
    async def home_btn(self, interaction, button):
        self.category = None
        self.page = 0
        await self.refresh(interaction)

    @discord.ui.button(
        label="Next",
        emoji="\u25b6\ufe0f",
        style=discord.ButtonStyle.secondary,
        row=3
    )
    async def next_btn(self, interaction, button):
        self.page += 1
        await self.refresh(interaction)

    @discord.ui.button(
        label="Close",
        emoji="\U0001f5d1\ufe0f",
        style=discord.ButtonStyle.danger,
        row=3
    )
    async def close_btn(self, interaction, button):
        self.stop()
        await interaction.response.defer()

        # Works for both ephemeral and normal messages
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            try:
                await interaction.message.delete()
            except discord.HTTPException:
                pass

    async def on_timeout(self):

        for item in self.children:
            item.disabled = True

        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


# ----------------------------------------------------------------------
# Cog
# ----------------------------------------------------------------------

class Help(commands.Cog):

    desc = "Browse every command"

    def __init__(self, bot):
        self.bot = bot

    # ---------------- data ----------------

    def categories(self):

        # Every loaded cog that has visible commands (prefix, hybrid or
        # slash-only) is listed automatically.
        cogs = []

        for cog in self.bot.cogs.values():

            if getattr(cog, "hidden", False):
                continue

            has_prefix = any(True for _ in walk(cog.get_commands()))
            has_slash = any(True for _ in walk_slash(cog.get_app_commands()))

            if has_prefix or has_slash:
                cogs.append(cog)

        return sorted(
            cogs,
            key=lambda c: c.qualified_name.lower()
        )

    def find_category(self, name):
        name = name.lower().strip()
        for cog in self.categories():
            if cog.qualified_name.lower() == name:
                return cog
        return None

    def entries(self, cog, prefix):
        """Every command of a cog as (usage, description)."""

        out = []
        seen = set()

        for cmd in walk(cog.get_commands()):

            seen.add(cmd.qualified_name)

            signature = (
                f" {cmd.signature}"
                if cmd.signature else ""
            )

            out.append((
                f"{prefix}{cmd.qualified_name}{signature}",
                cmd.short_doc or NO_DESC
            ))

        # Slash-only commands (hybrid commands are already listed above)
        for cmd in walk_slash(cog.get_app_commands()):

            if cmd.qualified_name in seen:
                continue

            out.append((slash_usage(cmd), slash_desc(cmd)))

        return out

    def find_slash(self, name):
        name = name.lower().strip().lstrip("/")

        for cog in self.bot.cogs.values():
            for cmd in walk_slash(cog.get_app_commands()):
                if cmd.qualified_name.lower() == name:
                    return cmd, cog

        return None, None

    def all_names(self):
        names = set()

        for cmd in self.bot.walk_commands():
            if not cmd.hidden:
                names.add(cmd.qualified_name)

        for cog in self.categories():
            names.add(cog.qualified_name.lower())
            for cmd in walk_slash(cog.get_app_commands()):
                names.add(cmd.qualified_name)

        return sorted(names)

    def suggest(self, query):
        query = query.lower()
        names = self.all_names()

        out = [n for n in names if query in n.lower()][:5]

        for name in difflib.get_close_matches(
            query, names, n=5, cutoff=0.5
        ):
            if name not in out:
                out.append(name)

        return out[:6]

    # ---------------- embeds ----------------

    def home_embed(self, ctx):

        prefix = self.bot.prefix_for(ctx.guild)
        categories = self.categories()

        total = sum(
            len(self.entries(cog, prefix))
            for cog in categories
        )

        # Compact one-block category list
        names = "  ".join(
            f"`{category.qualified_name}`"
            for category in categories
        )

        description = (
            f"**{self.bot.user.name}**\n"
            f"Prefix: `{prefix}`  \u2022  Slash: `/`  \u2022  "
            f"Commands: `{total}`\n"
            f"Use `{prefix}help <command or category>` for details.\n\n"
            f"**Categories ({len(categories)})**\n"
            f"{names}"
        )

        capacity = (SELECT_SIZE - 1) + SELECT_SIZE * (MAX_SELECTS - 1)

        if len(categories) > capacity:
            description += (
                f"\n*Use `{prefix}help <category>` "
                f"to open the rest.*"
            )

        embed = embeds.make(
            self.bot,
            ctx.guild,
            description[:4000],
            "Help",
            footer=False
        )

        embed.set_footer(
            text="Select a module below to view its commands."
        )

        return embed

    def pages_for(self, ctx, name):
        """Split a category into pages. Returns (pages, command_count)."""

        cog = self.bot.get_cog(name)

        if cog is None:
            return [], 0

        prefix = self.bot.prefix_for(ctx.guild)
        items = self.entries(cog, prefix)

        pages = []
        current = ""

        for usage, desc in items:

            block = f"`{usage}`\n{desc}"[:1000]
            addition = block if not current else "\n\n" + block

            if current and len(current) + len(addition) > PAGE_CHARS:
                pages.append(current)
                current = block
            else:
                current += addition

        if current:
            pages.append(current)

        return (
            pages or ["No commands available in this category."],
            len(items)
        )

    def category_embed(self, ctx, name, page=0):

        cog = self.bot.get_cog(name)

        if cog is None:
            return embeds.make(
                self.bot,
                ctx.guild,
                "This category is unavailable.",
                "Category Not Found"
            )

        pages, count = self.pages_for(ctx, name)
        page = max(0, min(page, len(pages) - 1))

        embed = embeds.make(
            self.bot,
            ctx.guild,
            pages[page],
            cog.qualified_name,
            footer=False
        )

        embed.set_footer(
            text=f"Page {page + 1}/{len(pages)}  \u2022  {count} commands"
        )

        return embed

    # ---------------- builder ----------------

    def build_help(self, ctx, command):
        """Build what /help should show. Returns (embed, view or None).

        ctx only needs `.guild` and `.author`, so it can also be the
        lightweight object created by the launcher button.
        """

        prefix = self.bot.prefix_for(ctx.guild)

        # Main dashboard
        if not command:
            return self.home_embed(ctx), HelpView(self, ctx)

        command = command.strip()

        if command.startswith(prefix):
            command = command[len(prefix):]

        command = command.lstrip("/").strip()

        cmd = self.bot.get_command(command.lower())

        if not cmd or cmd.hidden:

            # Not a prefix command -> maybe a category (?help giveaway)
            category = self.find_category(command)

            if category:
                view = HelpView(
                    self,
                    ctx,
                    category=category.qualified_name
                )
                embed = self.category_embed(
                    ctx,
                    category.qualified_name
                )
                return embed, view

            # Maybe a slash-only command
            slash, slash_cog = self.find_slash(command)

            if slash:
                lines = [
                    f"**Usage:** `{slash_usage(slash)}`",
                    f"**About:** {slash_desc(slash)}",
                    f"**Category:** {slash_cog.qualified_name}"
                ]

                params = [
                    f"`{p.name}` \u2014 {p.description}"
                    for p in slash.parameters
                    if p.description and p.description != "\u2026"
                ]

                if params:
                    lines.append(
                        "\n**Options:**\n" + "\n".join(params)
                    )

                embed = embeds.make(
                    self.bot,
                    ctx.guild,
                    "\n".join(lines)[:4000],
                    f"Help \u2022 /{slash.qualified_name}"
                )

                return embed, None

            suggestions = self.suggest(command)
            text = f"No command named `{command}`."

            if suggestions:
                joined = ", ".join(f"`{s}`" for s in suggestions)
                text += f"\nDid you mean: {joined}"

            embed = embeds.make(
                self.bot,
                ctx.guild,
                text,
                "Command Not Found"
            )

            return embed, None

        signature = (
            f" {cmd.signature}"
            if cmd.signature else ""
        )

        lines = [
            f"**Usage:** `{prefix}{cmd.qualified_name}{signature}`",
            f"**About:** {cmd.short_doc or 'No description'}"
        ]

        if cmd.cog_name:
            lines.append(f"**Category:** {cmd.cog_name}")

        if cmd.aliases:
            lines.append(
                "**Aliases:** "
                + ", ".join(f"`{a}`" for a in cmd.aliases)
            )

        if isinstance(cmd, commands.HybridCommand):
            lines.append(
                f"**Slash:** `/{cmd.qualified_name}`"
            )

        if isinstance(cmd, commands.Group):

            subs = []

            for sub in sorted(
                cmd.commands,
                key=lambda c: c.name
            ):

                if sub.hidden:
                    continue

                subs.append(
                    f"`{prefix}{sub.qualified_name} "
                    f"{sub.signature}` \u2014 "
                    f"{sub.short_doc or 'No description'}"
                )

            if subs:
                lines.append(
                    "\n**Sub-commands:**\n"
                    + "\n".join(subs)
                )

        embed = embeds.make(
            self.bot,
            ctx.guild,
            "\n".join(lines)[:4000],
            f"Help \u2022 {cmd.qualified_name}"
        )

        return embed, None

    # ---------------- command ----------------

    @commands.hybrid_command(name="help")
    async def help_cmd(
        self,
        ctx,
        *,
        command: Optional[str] = None
    ):
        """Show every command and how to use it."""

        # Slash usage (/help): reply directly as an ephemeral message
        if ctx.interaction is not None:

            embed, view = self.build_help(ctx, command)

            kwargs = {"embed": embed, "ephemeral": True}

            if view is not None:
                kwargs["view"] = view

            sent = await ctx.send(**kwargs)

            if view is not None:
                view.message = sent

            return

        # Text usage (?help / help): menu is shown in the channel
        # (Discord can't hide normal messages). Only the author can use
        # the dropdowns/buttons.
        embed, view = self.build_help(ctx, command)

        kwargs = {"embed": embed}

        if view is not None:
            kwargs["view"] = view

        sent = await ctx.send(**kwargs)

        if view is not None:
            view.message = sent

    @help_cmd.autocomplete("command")
    async def help_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str
    ):
        current = current.lower().strip()

        matches = [
            name
            for name in self.all_names()
            if current in name.lower()
        ][:25]

        return [
            app_commands.Choice(name=name[:100], value=name[:100])
            for name in matches
        ]


async def setup(bot):
    await bot.add_cog(Help(bot))