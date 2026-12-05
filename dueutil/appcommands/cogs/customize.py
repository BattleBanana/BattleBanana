from dataclasses import dataclass
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands

from dueutil import util
from dueutil.appcommands import checks, items
from dueutil.appcommands.context import author_player, context
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate
from dueutil.game import customizations
from dueutil.game.helpers import misc
from dueutil.permissions import Permission


@dataclass(frozen=True)
class Wardrobe:
    """What the /customize commands do with one kind of customization."""

    kind: items.CustomizationKind

    async def show(self, ctx: commands.Context, name: str | None, page: int):
        if name is None:
            await self._list_owned(ctx, page - 1)
        else:
            await self._preview(ctx, name)

    async def set_for_author(self, ctx: commands.Context, name: str):
        player = author_player(ctx)
        item_type = self.kind.item_type
        item_id = name.lower()
        if item_id not in items.owned_ids(player, self.kind.inventory_slot):
            raise util.BattleBananaException(ctx.channel, f"{item_type.title()} not found!")

        self.kind.equip(player, item_id)
        customization = self.kind.equipped_by(player)
        player.save()
        await util.reply(ctx, f":white_check_mark: {item_type.title()} set to **{customization.name_clean}**")

    async def _list_owned(self, ctx: commands.Context, first_page_index: int):
        player = author_player(ctx)
        owned = self.kind.owned_by(player)
        title = f"{player.get_name_possession_clean()} {self.kind.item_type.title()}s"
        owned_pages = Pages(partial(_owned_page, owned, title), page_count(len(owned), misc.PAGINATOR_PAGE_SIZE))

        await paginate(ctx, owned_pages, first_page_index)

    async def _preview(self, ctx: commands.Context, name: str):
        item_type = self.kind.item_type
        customization = self.kind.find(name)
        if customization is None:
            raise util.BattleBananaException(ctx.channel, f"{item_type.title()} not found!")

        preview = self.kind.info_embed(customization)
        preview.set_footer(text=f"Do /customize {item_type} set {customization.name} to use this {item_type}!")
        await util.reply(ctx, embed=preview)


THEME_WARDROBE = Wardrobe(items.THEMES)
BACKGROUND_WARDROBE = Wardrobe(items.BACKGROUNDS)
BANNER_WARDROBE = Wardrobe(items.BANNERS)


class Customize(commands.Cog):
    """The slash commands that change the look of your profile."""

    customize = app_commands.Group(name="customize", description="Change the look of your profile.", guild_only=True)
    theme = app_commands.Group(name="theme", description="The themes of your profile.", parent=customize)
    background = app_commands.Group(name="background", description="The backgrounds of your profile.", parent=customize)
    banner = app_commands.Group(name="banner", description="The banners of your profile.", parent=customize)

    @checks.requires(Permission.PLAYER)
    @theme.command(name="list", extras={checks.LEGACY_EXTRA: "mythemes"})
    @app_commands.describe(name="A theme to preview.", page="The page to start on.")
    async def list_themes(
        self, interaction: discord.Interaction, name: str | None = None, page: app_commands.Range[int, 1] = 1
    ):
        """
        Shows the amazing themes you can use on your profile.

        /customize theme list (theme name) (page)

        If you use this command with a theme name you can get a preview of the theme!
        """

        await THEME_WARDROBE.show(await context(interaction), name, page)

    @checks.requires(Permission.PLAYER)
    @theme.command(name="set", extras={checks.LEGACY_EXTRA: "settheme"})
    @app_commands.describe(name="The theme to use.")
    async def set_theme(self, interaction: discord.Interaction, name: str):
        """
        Sets your profile theme

        /customize theme set (theme name)
        """

        await THEME_WARDROBE.set_for_author(await context(interaction), name)

    @checks.requires(Permission.PLAYER)
    @background.command(name="list", extras={checks.LEGACY_EXTRA: "mybgs"})
    @app_commands.describe(name="A background to preview.", page="The page to start on.")
    async def list_backgrounds(
        self, interaction: discord.Interaction, name: str | None = None, page: app_commands.Range[int, 1] = 1
    ):
        """
        Shows the backgrounds you've bought!

        /customize background list (background name) (page)
        """

        await BACKGROUND_WARDROBE.show(await context(interaction), name, page)

    @checks.requires(Permission.PLAYER)
    @background.command(name="set", extras={checks.LEGACY_EXTRA: "setbg"})
    @app_commands.describe(name="The background to use.")
    async def set_background(self, interaction: discord.Interaction, name: str):
        """
        Sets your profile background

        /customize background set (background name)
        """

        await BACKGROUND_WARDROBE.set_for_author(await context(interaction), name)

    @checks.requires(Permission.PLAYER)
    @banner.command(name="list", extras={checks.LEGACY_EXTRA: "mybanners"})
    @app_commands.describe(name="A banner to preview.", page="The page to start on.")
    async def list_banners(
        self, interaction: discord.Interaction, name: str | None = None, page: app_commands.Range[int, 1] = 1
    ):
        """
        Shows the banners you've bought!

        /customize banner list (banner name) (page)
        """

        await BANNER_WARDROBE.show(await context(interaction), name, page)

    @checks.requires(Permission.PLAYER)
    @banner.command(name="set", extras={checks.LEGACY_EXTRA: "setbanner"})
    @app_commands.describe(name="The banner to use.")
    async def set_banner(self, interaction: discord.Interaction, name: str):
        """
        Sets your profile banner

        /customize banner set (banner name)
        """

        await BANNER_WARDROBE.set_for_author(await context(interaction), name)


def _owned_page(owned: list[customizations.Customization], title: str, page_index: int) -> Page:
    return Page(
        embed=items.customization_page(
            owned,
            page_index,
            title=title,
            price_divisor=items.RESALE_PRICE_DIVISOR,
            footer_more=items.MORE_ON_THE_NEXT_PAGE,
        )
    )


async def setup(bot: commands.Bot):
    await bot.add_cog(Customize())
