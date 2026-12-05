"""
The weapons and profile customizations players own, as the cogs that list and trade them see them.
"""

from abc import ABC, abstractmethod

import discord

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands.context import must_exist
from dueutil.game import customizations, players, weapons
from dueutil.game.helpers import misc

SHOP_PRICE_DIVISOR = 1
RESALE_PRICE_DIVISOR = 4 / 3
MORE_ON_THE_NEXT_PAGE = "But wait there's more on the next page!"
BACKGROUND_IMAGES_URL = "https://battlebanana.xyz/duefiles/backgrounds/"
BANNER_IMAGES_URL = "https://battlebanana.xyz/duefiles/banners/"


@misc.paginator
def customization_page(page_embed: discord.Embed, customization: customizations.Customization, **extras):
    price_divisor = extras.get("price_divisor", SHOP_PRICE_DIVISOR)
    page_embed.add_field(
        name=customization["icon"] + " | " + customization["name"],
        value=(
            customization["description"] + "\n ``" + util.format_money(customization["price"] // price_divisor) + "``"
        ),
    )


@misc.paginator
def weapon_page(weapons_embed: discord.Embed, weapon: weapons.Weapon, **extras):
    price_divisor = extras.get("price_divisor", SHOP_PRICE_DIVISOR)
    weapons_embed.add_field(name=str(weapon), value="``" + util.format_money(weapon.price // price_divisor) + "``")


def weapon_info_embed(weapon: weapons.Weapon, price_divisor: float) -> discord.Embed:
    embed = discord.Embed(type="rich", color=gconf.DUE_COLOUR)
    embed.title = weapon.icon + " | " + weapon.name_clean
    embed.set_thumbnail(url=weapon.image_url)
    embed.add_field(name="Damage", value=util.format_number(weapon.damage))
    embed.add_field(name="Accuracy", value=util.format_number(weapon.accy * 100) + "%")
    embed.add_field(name="Price", value=util.format_money(weapon.price // price_divisor))
    embed.add_field(name="Hit Message", value=weapon.hit_message)
    embed.set_footer(text="Image supplied by weapon creator.")

    return embed


def weapons_owned_by(player: players.Player) -> list[weapons.Weapon]:
    owned = player.get_owned_weapons()

    if player.equipped["weapon"] != weapons.NO_WEAPON_ID:
        owned.append(player.weapon)

    return owned


def owned_ids(player: players.Player, inventory_slot: str) -> list[str]:
    return must_exist(player.inventory[inventory_slot], f"{inventory_slot} inventory")


class CustomizationKind(ABC):
    """One kind of profile customization."""

    item_type: str
    inventory_slot: str
    default_item: str

    @abstractmethod
    def find(self, name: str) -> customizations.Customization | None:
        """Finds the customization of this kind with that name."""

    @abstractmethod
    def owned_by(self, player: players.Player) -> list[customizations.Customization]:
        """Lists the customizations of this kind in the player's inventory."""

    @abstractmethod
    def preview_url(self, customization: customizations.Customization) -> str:
        """Gives the address of the image that previews the customization."""

    @abstractmethod
    def equip(self, player: players.Player, item_id: str):
        """Puts the customization on the player's profile."""

    @abstractmethod
    def equipped_by(self, player: players.Player) -> customizations.Customization:
        """Gives the customization of this kind on the player's profile."""

    def info_embed(self, customization: customizations.Customization) -> discord.Embed:
        embed = discord.Embed(type="rich", color=gconf.DUE_COLOUR)
        embed.title = str(customization)
        embed.set_image(url=self.preview_url(customization))
        embed.set_footer(
            text=f"Buy this {self.item_type} for " + util.format_money(customization["price"] // SHOP_PRICE_DIVISOR)
        )

        return embed


class ThemeKind(CustomizationKind):
    """Profile themes."""

    item_type = "theme"
    inventory_slot = "themes"
    default_item = customizations.Theme.DEFAULT_THEME

    def find(self, name: str) -> customizations.Customization | None:
        return customizations.get_theme(name)

    def owned_by(self, player: players.Player) -> list[customizations.Customization]:
        return list(player.get_owned_themes().values())

    def preview_url(self, customization: customizations.Customization) -> str:
        return customization["preview"]

    def equip(self, player: players.Player, item_id: str):
        player.theme = item_id

    def equipped_by(self, player: players.Player) -> customizations.Customization:
        return player.theme


class BackgroundKind(CustomizationKind):
    """Profile backgrounds."""

    item_type = "background"
    inventory_slot = "backgrounds"
    default_item = customizations.Background.DEFAULT_BACKGROUND

    def find(self, name: str) -> customizations.Customization | None:
        return customizations.get_background(name)

    def owned_by(self, player: players.Player) -> list[customizations.Customization]:
        return list(player.get_owned_backgrounds().values())

    def preview_url(self, customization: customizations.Customization) -> str:
        return BACKGROUND_IMAGES_URL + customization["image"]

    def equip(self, player: players.Player, item_id: str):
        player.background = item_id

    def equipped_by(self, player: players.Player) -> customizations.Customization:
        return player.background


class BannerKind(CustomizationKind):
    """Profile banners."""

    item_type = "banner"
    inventory_slot = "banners"
    default_item = customizations.Banner.DEFAULT_BANNER

    def find(self, name: str) -> customizations.Customization | None:
        return customizations.get_banner(name)

    def owned_by(self, player: players.Player) -> list[customizations.Customization]:
        return list(player.get_owned_banners().values())

    def preview_url(self, customization: customizations.Customization) -> str:
        return BANNER_IMAGES_URL + customization["image"]

    def equip(self, player: players.Player, item_id: str):
        player.banner = item_id

    def equipped_by(self, player: players.Player) -> customizations.Customization:
        return player.banner

    def info_embed(self, customization: customizations.Customization) -> discord.Embed:
        embed = super().info_embed(customization)

        if customization.donor:
            embed.description = ":star2: This is a __donor__ banner!"

        return embed


THEMES = ThemeKind()
BACKGROUNDS = BackgroundKind()
BANNERS = BannerKind()
