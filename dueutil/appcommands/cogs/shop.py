from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.autocomplete import name_choices
from dueutil.appcommands.context import author_player, context, must_exist
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate
from dueutil.appcommands.items import (
    BACKGROUNDS,
    BANNERS,
    MORE_ON_THE_NEXT_PAGE,
    RESALE_PRICE_DIVISOR,
    SHOP_PRICE_DIVISOR,
    THEMES,
    CustomizationKind,
    customization_page,
    owned_ids,
    weapon_info_embed,
    weapon_page,
    weapons_owned_by,
)
from dueutil.game import awards, customizations, players, stats, weapons
from dueutil.game.helpers import misc
from dueutil.permissions import Permission

Category = Literal["weapons", "themes", "backgrounds", "banners"]

ITEM_NOT_FOUND = "Item not found!"
NO_WEAPON_NAME = "none"
SOLD_IN_SEVERAL_DEPARTMENTS = "An item with that name exists in multiple departments!"
OWNED_IN_SEVERAL_DEPARTMENTS = "You own multiple items with the same name!"


class AmbiguousItem(util.BattleBananaException):
    """An item name that fits several departments; the message lists the commands that name one."""

    def get_message(self) -> str:
        return self.message


@dataclass(frozen=True)
class Customer:
    """A player looking at the shop of a guild."""

    player: players.Player
    guild: discord.Guild


@dataclass(frozen=True)
class Shopper(Customer):
    """A customer running a shop command."""

    ctx: commands.Context


class Department(ABC):
    """A part of the shop that lists, describes, sells and buys back one kind of item."""

    name: Category

    @abstractmethod
    def stock(self, customer: Customer) -> list:
        """Lists the items on sale for the customer."""

    @abstractmethod
    def owned_names(self, customer: Customer) -> list[str]:
        """Names the items the customer can sell here."""

    def sold_names(self, customer: Customer) -> list[str]:
        return [item.name for item in self.stock(customer)]

    @abstractmethod
    def sells(self, shopper: Shopper, item_name: str) -> bool:
        """Tells whether the shopper can buy an item with that name here."""

    @abstractmethod
    def buys_back(self, shopper: Shopper, item_name: str) -> bool:
        """Tells whether the shopper owns an item with that name to sell here."""

    @abstractmethod
    def catalogue(self, shopper: Shopper) -> Pages:
        """Pages through the items on sale for the shopper."""

    @abstractmethod
    def info_embed(self, shopper: Shopper, item_name: str) -> discord.Embed:
        """Describes an item this department sells."""

    @abstractmethod
    async def buy(self, shopper: Shopper, item_name: str):
        """Sells the item to the shopper."""

    @abstractmethod
    async def sell(self, shopper: Shopper, item_name: str):
        """Buys the item back from the shopper."""


class WeaponDepartment(Department):
    """The department for the weapons of a guild."""

    name = "weapons"

    def sells(self, shopper: Shopper, item_name: str) -> bool:
        return item_name.lower() != NO_WEAPON_NAME and weapons.does_weapon_exist(shopper.guild.id, item_name)

    def buys_back(self, shopper: Shopper, item_name: str) -> bool:
        player = shopper.player
        has_it_equipped = item_name != NO_WEAPON_NAME and player.weapon.name.lower() == item_name

        return has_it_equipped or player.owns_weapon(item_name)

    def stock(self, customer: Customer) -> list[weapons.Weapon]:
        stock = list(weapons.get_weapons_for_server(customer.guild).values())
        stock.remove(weapons.NO_WEAPON)
        stock.sort(key=lambda weapon: weapon.price)

        return stock

    def owned_names(self, customer: Customer) -> list[str]:
        return [weapon.name for weapon in weapons_owned_by(customer.player)]

    def catalogue(self, shopper: Shopper) -> Pages:
        stock = self.stock(shopper)

        return _catalogue(
            stock,
            partial(
                weapon_page,
                stock,
                title="BattleBanana's Weapon Shop!",
                footer_more=MORE_ON_THE_NEXT_PAGE,
                footer_end=f"Want more? Ask an admin on {shopper.guild.name} to add some!",
            ),
        )

    def info_embed(self, shopper: Shopper, item_name: str) -> discord.Embed:
        return weapon_info_embed(weapons.get_weapon_for_server(shopper.guild.id, item_name), SHOP_PRICE_DIVISOR)

    async def buy(self, shopper: Shopper, item_name: str):
        customer = shopper.player

        weapon = weapons.get_weapon_for_server(shopper.guild.id, item_name)
        if weapon is None or item_name == NO_WEAPON_NAME:
            raise util.BattleBananaException(shopper.ctx.channel, weapons.WEAPON_NOT_FOUND)

        if customer.money - weapon.price < 0:
            await shopper.ctx.send(":anger: You can't afford that weapon.", ephemeral=True)
        elif weapon.price > customer.item_value_limit:
            await shopper.ctx.send(
                ":baby: Awwww. I can't sell you that.\n"
                + f"You can use weapons with a value up to **{util.format_money(customer.item_value_limit)}**",
                ephemeral=True,
            )
        elif customer.equipped["weapon"] != weapons.NO_WEAPON_ID:
            await _buy_spare_weapon(shopper, weapon)
        else:
            await _buy_first_weapon(shopper, weapon)

        customer.save()

    async def sell(self, shopper: Shopper, item_name: str):
        player = shopper.player
        weapon = _take_weapon_to_sell(shopper, item_name)

        sell_price = weapon.price // RESALE_PRICE_DIVISOR
        player.money += sell_price
        stats.increment_stat(stats.Stat.MONEY_GENERATED, sell_price, source="shop")
        await util.reply(
            shopper.ctx,
            f"**{player.name_clean}** sold their trusty **{weapon.name_clean}** "
            + f"for ``{util.format_money(sell_price)}``",
        )
        player.save()


class CustomizationDepartment(Department):
    """A department for one kind of profile customization."""

    kind: CustomizationKind
    title: str
    footer_end: str

    def owned_names(self, customer: Customer) -> list[str]:
        return [
            customization.name
            for customization in self.kind.owned_by(customer.player)
            if customization.id != self.kind.default_item
        ]

    def buys_back(self, shopper: Shopper, item_name: str) -> bool:
        return item_name.lower() in owned_ids(shopper.player, self.kind.inventory_slot)

    def catalogue(self, shopper: Shopper) -> Pages:
        stock = self.stock(shopper)

        return _catalogue(
            stock,
            partial(
                customization_page,
                stock,
                title=self.title,
                footer_more=MORE_ON_THE_NEXT_PAGE,
                footer_end=self.footer_end,
            ),
        )

    def info_embed(self, shopper: Shopper, item_name: str) -> discord.Embed:
        return self.kind.info_embed(must_exist(self.kind.find(item_name), self.kind.item_type))

    async def buy(self, shopper: Shopper, item_name: str):
        customer = shopper.player
        item_type = self.kind.item_type

        owned = owned_ids(customer, self.kind.inventory_slot)
        if item_name in owned:
            raise util.BattleBananaException(shopper.ctx.channel, "You already own that " + item_type)

        item = self.kind.find(item_name)
        if item is None:
            raise util.BattleBananaException(shopper.ctx.channel, item_type.title() + " not found!")

        if customer.money - item.price < 0:
            await shopper.ctx.send(":anger: You can't afford that " + item_type + ".", ephemeral=True)

            return

        customer.money -= item.price
        stats.increment_stat(stats.Stat.MONEY_REMOVED, item.price, source="shop")
        owned.append(item_name)
        message = (
            f"**{customer.name_clean}** bought the {item_type} **{item.name_clean}** "
            + f"for {util.format_number(item.price, money=True)}"
        )

        if customer.equipped[item_type] == self.kind.default_item:
            self.kind.equip(customer, item_name)
        else:
            message += (
                f"\n:warning: You have not yet set this {item_type}! "
                + f"Do **/customize {item_type} set {item_name}** to use this {item_type}"
            )

        await util.reply(shopper.ctx, message)
        customer.save()

    async def sell(self, shopper: Shopper, item_name: str):
        player = shopper.player
        item_type = self.kind.item_type

        owned = owned_ids(player, self.kind.inventory_slot)
        if item_name not in owned:
            raise util.BattleBananaException(shopper.ctx.channel, item_type.title() + " not found!")

        if item_name == self.kind.default_item:
            raise util.BattleBananaException(shopper.ctx.channel, "You can't sell that " + item_type + "!")

        item = must_exist(self.kind.find(item_name), item_type)
        sell_price = item.price // RESALE_PRICE_DIVISOR
        self.kind.equip(player, self.kind.default_item)
        owned.remove(item_name)
        player.money += sell_price
        stats.increment_stat(stats.Stat.MONEY_GENERATED, sell_price, source="shop")
        await util.reply(
            shopper.ctx,
            f"**{player.name_clean}** sold the {item_type} **{item.name_clean}** "
            + f"for ``{util.format_money(sell_price)}``",
        )
        player.save()


class ThemeDepartment(CustomizationDepartment):
    """The department for profile themes."""

    name = "themes"
    kind = THEMES
    title = "BattleBanana's Theme Shop!"
    footer_end = "More themes coming soon!"

    def sells(self, shopper: Shopper, item_name: str) -> bool:
        is_default = item_name.lower() == THEMES.default_item

        return not is_default and _is_shown_in_shop(customizations.get_theme(item_name))

    def stock(self, customer: Customer) -> list[customizations.Customization]:
        return _shown_in_shop(customizations.get_themes().values())


class BackgroundDepartment(CustomizationDepartment):
    """The department for profile backgrounds."""

    name = "backgrounds"
    kind = BACKGROUNDS
    title = "BattleBanana's Background Shop!"
    footer_end = "More backgrounds coming soon!"

    def sells(self, shopper: Shopper, item_name: str) -> bool:
        background_id = item_name.lower()

        return background_id != BACKGROUNDS.default_item and background_id in customizations.backgrounds

    def stock(self, customer: Customer) -> list[customizations.Customization]:
        return _shown_in_shop(customizations.backgrounds.values())


class BannerDepartment(CustomizationDepartment):
    """The department for profile banners."""

    name = "banners"
    kind = BANNERS
    title = "BattleBanana's Banner Shop!"
    footer_end = "More banners coming soon!"

    def sells(self, shopper: Shopper, item_name: str) -> bool:
        banner_id = item_name.lower()
        if banner_id == BANNERS.default_item or banner_id not in customizations.banners:
            return False

        return customizations.get_banner(item_name).can_use_banner(shopper.player)

    def stock(self, customer: Customer) -> list[customizations.Customization]:
        banners = [
            banner
            for banner in customizations.banners.values()
            if banner.can_use_banner(customer.player) and banner.id != BANNERS.default_item
        ]
        banners.sort(key=_shop_order)

        return banners


DEPARTMENTS: dict[Category, Department] = {
    department.name: department
    for department in (WeaponDepartment(), ThemeDepartment(), BackgroundDepartment(), BannerDepartment())
}


@dataclass(frozen=True)
class ItemSearch:
    """Finds the department of an item when a command names no category."""

    command_format: str
    ambiguity: str
    has_item: Callable[[Department, Shopper, str], bool]

    def department(self, shopper: Shopper, item_name: str) -> Department:
        candidates = [
            department for department in DEPARTMENTS.values() if self.has_item(department, shopper, item_name)
        ]
        if len(candidates) > 1:
            raise AmbiguousItem(shopper.ctx.channel, self._specific_commands(candidates, item_name))

        if len(candidates) == 0:
            raise util.BattleBananaException(shopper.ctx.channel, ITEM_NOT_FOUND)

        return candidates[0]

    def _specific_commands(self, candidates: list[Department], item_name: str) -> str:
        specific_commands = [
            "``" + self.command_format.format(category=department.name, item=item_name) + "``"
            for department in candidates
        ]

        return ":confounded: " + self.ambiguity + "\nPlease be more specific!\n" + "\n".join(specific_commands)


def _sells(department: Department, shopper: Shopper, item_name: str) -> bool:
    return department.sells(shopper, item_name)


def _buys_back(department: Department, shopper: Shopper, item_name: str) -> bool:
    return department.buys_back(shopper, item_name)


BROWSING = ItemSearch("/shop category:{category} item:{item}", SOLD_IN_SEVERAL_DEPARTMENTS, _sells)
BUYING = ItemSearch("/buy item:{item} category:{category}", SOLD_IN_SEVERAL_DEPARTMENTS, _sells)
SELLING = ItemSearch("/sell item:{item} category:{category}", OWNED_IN_SEVERAL_DEPARTMENTS, _buys_back)

GREETING = (
    ":wave: **Welcome to the BattleBanana general store!**\n"
    + "Please have a look in some of our splendiferous departments!\n"
    + "".join(f"``/shop category:{department_name}``\n" for department_name in DEPARTMENTS)
    + "For more info on the new shop do ``/help shop``"
)


async def _items_on_sale(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _item_choices(interaction, current, lambda department, customer: department.sold_names(customer))


async def _items_to_sell(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _item_choices(interaction, current, lambda department, customer: department.owned_names(customer))


def _item_choices(
    interaction: discord.Interaction, current: str, names_in: Callable[[Department, Customer], list[str]]
) -> list[app_commands.Choice[str]]:
    player = players.find_player(interaction.user.id)
    if player is None:
        return []

    customer = Customer(player, must_exist(interaction.guild, "guild"))
    names = (name for department in _departments_to_search(interaction) for name in names_in(department, customer))

    return name_choices(names, current)


def _departments_to_search(interaction: discord.Interaction) -> list[Department]:
    category = interaction.namespace.category
    if category is None:
        return list(DEPARTMENTS.values())

    return [DEPARTMENTS[category]]


class Shop(commands.Cog):
    """The slash commands of the general store."""

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "shop"})
    @app_commands.guild_only()
    @app_commands.describe(
        category="The department to look in.",
        item="An item to see the details of. The page is ignored when you name an item.",
        page="The page of the department to start on.",
    )
    @app_commands.autocomplete(item=_items_on_sale)
    async def shop(
        self,
        interaction: discord.Interaction,
        category: Category | None = None,
        item: str | None = None,
        page: app_commands.Range[int, 1] = 1,
    ):
        """
        A place to see all the backgrounds, banners, themes and weapons on sale.

        /shop (category) (item) (page)

        e.g. /shop category:weapons
        will show all weapons currenly in store.
        /shop item:name
        will show extra details about that item.
        If you want anything from the shop use the
        /buy command!
        """

        ctx = await context(interaction)
        shopper = _shopper(ctx)

        if item is not None:
            await util.reply(ctx, embed=_item_info(shopper, category, item.lower()))
        elif category is not None:
            await paginate(ctx, DEPARTMENTS[category].catalogue(shopper), page - 1)
        else:
            await util.reply(ctx, GREETING)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "buy"})
    @app_commands.guild_only()
    @app_commands.describe(item="The name of the item to buy.", category="The department that sells the item.")
    @app_commands.autocomplete(item=_items_on_sale)
    async def buy(self, interaction: discord.Interaction, item: str, category: Category | None = None):
        """
        Buys an item from the shop.

        /buy (item name) (category)
        """

        shopper = _shopper(await context(interaction))
        item_name = item.lower()
        department = BUYING.department(shopper, item_name) if category is None else DEPARTMENTS[category]

        await department.buy(shopper, item_name)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "sell"})
    @app_commands.guild_only()
    @app_commands.describe(item="The name of the item to sell.", category="The department that buys the item back.")
    @app_commands.autocomplete(item=_items_to_sell)
    async def sell(self, interaction: discord.Interaction, item: str, category: Category | None = None):
        """
        Sells one of your items back to the shop.

        /sell (item name) (category)
        """

        shopper = _shopper(await context(interaction))
        item_name = item.lower()
        department = SELLING.department(shopper, item_name) if category is None else DEPARTMENTS[category]

        await department.sell(shopper, item_name)


def _shopper(ctx: commands.Context) -> Shopper:
    return Shopper(player=author_player(ctx), guild=must_exist(ctx.guild, "guild"), ctx=ctx)


def _item_info(shopper: Shopper, category: Category | None, item_name: str) -> discord.Embed:
    if category is None:
        return BROWSING.department(shopper, item_name).info_embed(shopper, item_name)

    department = DEPARTMENTS[category]
    if not department.sells(shopper, item_name):
        raise util.BattleBananaException(shopper.ctx.channel, ITEM_NOT_FOUND)

    return department.info_embed(shopper, item_name)


def _catalogue(stock: list, stock_page: Callable[[int], discord.Embed]) -> Pages:
    return Pages(
        lambda page_index: Page(embed=stock_page(page_index)), page_count(len(stock), misc.PAGINATOR_PAGE_SIZE)
    )


async def _buy_spare_weapon(shopper: Shopper, weapon: weapons.Weapon):
    customer = shopper.player
    stored_weapons = owned_ids(customer, "weapons")
    if len(stored_weapons) >= weapons.MAX_STORED_WEAPONS:
        raise util.BattleBananaException(shopper.ctx.channel, "No free weapon slots!")

    if weapon.w_id in stored_weapons or weapon.w_id == customer.equipped["weapon"]:
        raise util.BattleBananaException(
            shopper.ctx.channel, "Cannot store new weapon! You already have a weapon with the same name!"
        )

    customer.store_weapon(weapon)
    customer.money -= weapon.price
    stats.increment_stat(stats.Stat.MONEY_REMOVED, weapon.price, source="shop")
    await util.reply(
        shopper.ctx,
        f"**{customer.name_clean}** bought a **{weapon.name_clean}** for {util.format_money(weapon.price)}\n"
        + ":warning: You have not equipped this weapon! "
        + f"Do **/weapon equip {weapon.name_clean.lower()}** to equip this weapon.",
    )


async def _buy_first_weapon(shopper: Shopper, weapon: weapons.Weapon):
    customer = shopper.player
    customer.weapon = weapon
    customer.money -= weapon.price
    stats.increment_stat(stats.Stat.MONEY_REMOVED, weapon.price, source="shop")
    await util.reply(
        shopper.ctx,
        f"**{customer.name_clean}** bought a **{weapon.name_clean}** for {util.format_money(weapon.price)}",
    )
    await awards.give_award(shopper.ctx.channel, customer, "Spender", "Licence to kill!")


def _take_weapon_to_sell(shopper: Shopper, weapon_name: str) -> weapons.Weapon:
    player = shopper.player
    equipped_weapon = player.weapon
    if equipped_weapon != weapons.NO_WEAPON and equipped_weapon.name.lower() == weapon_name:
        player.weapon = weapons.NO_WEAPON_ID

        return equipped_weapon

    stored_weapon = next((weapon for weapon in player.get_owned_weapons() if weapon.name.lower() == weapon_name), None)
    if stored_weapon is None:
        raise util.BattleBananaException(shopper.ctx.channel, "Weapon not found!")

    player.discard_stored_weapon(stored_weapon)

    return stored_weapon


def _is_shown_in_shop(customization: customizations.Customization | None) -> bool:
    return customization is not None and not (customization.id == "default" or customization.is_hidden())


def _shown_in_shop(all_customizations: Iterable[customizations.Customization]) -> list[customizations.Customization]:
    shown = [customization for customization in all_customizations if _is_shown_in_shop(customization)]
    shown.sort(key=_shop_order)

    return shown


def _shop_order(customization: customizations.Customization) -> tuple:
    return customization["price"], customization["name"]


async def setup(bot: commands.Bot):
    await bot.add_cog(Shop())
