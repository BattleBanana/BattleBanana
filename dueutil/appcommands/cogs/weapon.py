from collections.abc import Callable
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.autocomplete import name_choices
from dueutil.appcommands.context import author_player, context, must_exist, slash_command
from dueutil.appcommands.images import give_checked_image
from dueutil.appcommands.interactions.confirm import confirm
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate
from dueutil.appcommands.items import (
    RESALE_PRICE_DIVISOR,
    owned_ids,
    weapon_info_embed,
    weapon_page,
    weapons_owned_by,
)
from dueutil.appcommands.modals.edit import IMAGE_PROPERTY, Edit, finish_edit
from dueutil.appcommands.modals.weapon import ICON_PROPERTY, MESSAGE_PROPERTY, RANGED_PROPERTY, WeaponEditModal
from dueutil.appcommands.transformers.amount import Count
from dueutil.game import players, weapons
from dueutil.game.helpers import misc
from dueutil.permissions import Permission

DEFAULT_ICON = "🔫"
MAX_HIT_MESSAGE_LENGTH = 32

RESET_WARNING = "This will **__permanently__** delete all weapons from your shop!"
NO_WEAPON_CHANGES = "You need to provide a list of valid changes for the weapon!"


async def _stored_weapons(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _weapon_choices(interaction, current, players.Player.get_owned_weapons)


async def _owned_weapons(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _weapon_choices(interaction, current, weapons_owned_by)


def _weapon_choices(
    interaction: discord.Interaction, current: str, weapons_of: Callable[[players.Player], list[weapons.Weapon]]
) -> list[app_commands.Choice[str]]:
    player = players.find_player(interaction.user.id)
    if player is None:
        return []

    return name_choices((weapon.name for weapon in weapons_of(player)), current)


async def _custom_weapons(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    server_weapons = weapons.get_weapons_for_server(must_exist(interaction.guild, "guild")).values()

    return name_choices((weapon.name for weapon in server_weapons if not weapon.is_stock()), current)


class Weapon(commands.Cog):
    """The slash commands about weapons: your own, and the ones a server sells."""

    weapon = app_commands.Group(name="weapon", description="Your weapons and the server's.", guild_only=True)

    @checks.requires(Permission.PLAYER)
    @weapon.command(name="list", extras={checks.LEGACY_EXTRA: "myweapons"})
    @app_commands.describe(name="One of your weapons to see the details of.", page="The page to start on.")
    @app_commands.autocomplete(name=_owned_weapons)
    async def list_weapons(
        self, interaction: discord.Interaction, name: str | None = None, page: app_commands.Range[int, 1] = 1
    ):
        """
        Shows the contents of your weapon inventory.

        /weapon list (weapon name) (page)
        """

        ctx = await context(interaction)
        player = author_player(ctx)

        if name is None:
            await paginate(ctx, _stored_weapon_pages(player), page - 1)
        else:
            await util.reply(ctx, embed=weapon_info_embed(_owned_weapon(ctx, player, name), RESALE_PRICE_DIVISOR))

    @checks.requires(Permission.PLAYER)
    @weapon.command(extras={checks.LEGACY_EXTRA: "equip"})
    @app_commands.describe(name="The stored weapon to equip.")
    @app_commands.autocomplete(name=_stored_weapons)
    async def equip(self, interaction: discord.Interaction, name: str):
        """
        Equips a weapon from your weapon inventory.

        /weapon equip (weapon name)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        current_weapon = player.weapon
        weapon_name = name.lower()

        weapon = player.get_weapon(weapon_name)
        if weapon is None:
            if weapon_name != current_weapon.name.lower():
                raise util.BattleBananaException(ctx.channel, "You do not have that weapon stored!")

            await ctx.send("You already have that weapon equipped!", ephemeral=True)

            return

        player.discard_stored_weapon(weapon)

        if player.owns_weapon(current_weapon.name):
            player.store_weapon(weapon)
            raise util.BattleBananaException(
                ctx.channel,
                "Can't put your current weapon into storage!\nThere is already a weapon with the same name stored!",
            )

        if current_weapon.w_id != weapons.NO_WEAPON_ID:
            player.store_weapon(current_weapon)

        player.weapon = weapon
        player.save()

        await util.reply(ctx, ":white_check_mark: **" + weapon.name_clean + "** equipped!")

    @checks.requires(Permission.PLAYER)
    @weapon.command(extras={checks.LEGACY_EXTRA: "unequip"})
    async def unequip(self, interaction: discord.Interaction):
        """
        Unequips your current weapon

        /weapon unequip
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        weapon = player.weapon
        if weapon.w_id == weapons.NO_WEAPON_ID:
            raise util.BattleBananaException(ctx.channel, "You don't have anything equipped anyway!")

        if len(owned_ids(player, "weapons")) >= weapons.MAX_STORED_WEAPONS:
            raise util.BattleBananaException(ctx.channel, "No room in your weapon storage!")

        if player.owns_weapon(weapon.name):
            raise util.BattleBananaException(ctx.channel, "You already have a weapon with that name stored!")

        player.store_weapon(weapon)
        player.weapon = weapons.NO_WEAPON_ID
        player.save()
        await util.reply(ctx, ":white_check_mark: **" + weapon.name_clean + "** unequipped!")

    @checks.requires(Permission.SERVER_ADMIN)
    @weapon.command(extras={checks.LEGACY_EXTRA: "createweapon"})
    @app_commands.describe(
        name="The name of the weapon.",
        hit_message='What the weapon does to its target, such as "FIRES THEIR LAZOR AT".',
        damage="The damage of the weapon, such as 100 or 10k.",
        accuracy="How often the weapon hits, in percent.",
        ranged="Whether the weapon fires projectiles.",
        icon="The emoji shown in the shop.",
        image_url="The address of an image of the weapon.",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        *,
        name: str,
        hit_message: str,
        damage: Count,
        accuracy: float,
        ranged: bool = False,
        icon: str = DEFAULT_ICON,
        image_url: str | None = None,
    ):
        """
        Creates a weapon for the guild shop!

        /weapon create (name) (hit message) (damage) (accuracy)

        For extra customization you add the following:

        (ranged) (icon) (image url)

        __Example__:
        Basic Weapon:
            ``/weapon create name:Laser hit_message:FIRES THEIR LAZOR AT damage:100 accuracy:50``
            This creates a weapon named "Laser" with the hit message
            "FIRES THEIR LAZOR AT", 100 damage and 50% accy
        Advanced Weapon:
            Add ``ranged:True icon::banana: image_url:https://battlebanana.xyz/img/banana_gun.png``
            This weapon also has ranged set to ``true`` as it fires projectiles,
            a icon (for the shop) ':banana:' and image of the weapon from the url.
        """

        ctx = await context(interaction)
        guild = must_exist(ctx.guild, "guild")
        if len(weapons.get_weapons_for_server(guild)) >= gconf.THING_AMOUNT_CAP:
            raise util.BattleBananaException(
                ctx.channel, f"Sorry you've used all {gconf.THING_AMOUNT_CAP} slots in your shop!"
            )

        weapon = weapons.Weapon(name, hit_message, damage, accuracy, melee=not ranged, icon=icon, ctx=ctx)
        await util.reply(
            ctx,
            f"{weapon.icon} **{weapon.name_clean}** is available in the shop "
            + f"for {util.format_number(weapon.price, money=True)}!",
        )
        await give_checked_image(ctx, weapon, image_url)

    @checks.requires(Permission.SERVER_ADMIN)
    @weapon.command(extras={checks.LEGACY_EXTRA: "editweapon"})
    @app_commands.describe(name="The weapon to edit.")
    @app_commands.autocomplete(name=_custom_weapons)
    async def edit(self, interaction: discord.Interaction, name: str):
        """
        Opens a form to edit a weapon of the guild shop.

        /weapon edit (weapon name)

        The form shows the hit message, ranged, icon and image of the weapon.
        Only the values you change in it are updated.
        """

        weapon = _editable_weapon(interaction, name)
        form = WeaponEditModal(slash_command(interaction), weapon, partial(_apply_weapon_edits, weapon.name))

        await interaction.response.send_modal(form)

    @checks.requires(Permission.SERVER_ADMIN)
    @weapon.command(extras={checks.LEGACY_EXTRA: "removeweapon"})
    @app_commands.describe(name="The weapon to remove from the shop.")
    @app_commands.autocomplete(name=_custom_weapons)
    async def remove(self, interaction: discord.Interaction, name: str):
        """
        Screw all the people that bought it :D

        /weapon remove (weapon name)
        """

        ctx = await context(interaction)
        guild = must_exist(ctx.guild, "guild")
        weapon_name = name.lower()
        weapon = weapons.get_weapon_for_server(guild.id, weapon_name)
        if weapon is None or weapon.id == weapons.NO_WEAPON_ID:
            raise util.BattleBananaException(ctx.channel, weapons.WEAPON_NOT_FOUND)

        if weapons.stock_weapon(weapon_name) != weapons.NO_WEAPON_ID:
            raise util.BattleBananaException(ctx.channel, "You can't remove stock weapons!")

        weapons.remove_weapon_from_shop(guild, weapon_name)
        await util.reply(ctx, f"**{weapon.name_clean}** has been removed from the shop!")

    @checks.requires(Permission.REAL_SERVER_ADMIN)
    @weapon.command(extras={checks.LEGACY_EXTRA: "resetweapons"})
    async def reset(self, interaction: discord.Interaction):
        """
        Screw over everyone on your guild!

        /weapon reset

        This command **deletes all weapons** on your guild.
        """

        ctx = await context(interaction)
        if not await confirm(ctx, RESET_WARNING):
            return

        weapons_deleted = weapons.remove_all_weapons(must_exist(ctx.guild, "guild"))
        if weapons_deleted == 0:
            await util.reply(ctx, "There's no weapons to delete!")

            return

        await util.reply(
            ctx,
            ":wastebasket: Your weapon shop has been reset — "
            + f"**{weapons_deleted} {util.s_suffix("weapon", weapons_deleted)}** deleted.",
        )


def _owned_weapon(ctx: commands.Context, player: players.Player, name: str) -> weapons.Weapon:
    weapon_name = name.lower()
    owned_weapon = next((weapon for weapon in weapons_owned_by(player) if weapon.name.lower() == weapon_name), None)
    if owned_weapon is None:
        raise util.BattleBananaException(ctx.channel, "You don't have a weapon with that name!")

    return owned_weapon


def _stored_weapon_pages(player: players.Player) -> Pages:
    stored_count = len(player.get_owned_weapons())

    return Pages(partial(_stored_weapons_page, player), page_count(stored_count, misc.PAGINATOR_PAGE_SIZE))


def _stored_weapons_page(player: players.Player, page_index: int) -> Page:
    stored = player.get_owned_weapons()
    weapon_store = weapon_page(
        stored,
        page_index,
        title=player.get_name_possession_clean() + " Weapons",
        price_divisor=RESALE_PRICE_DIVISOR,
        empty_list="",
    )

    if len(stored) == 0:
        weapon_store.add_field(
            name="No weapons stored!", value="You can buy up to 6 more weapons from the shop and store them here!"
        )

    weapon_store.description = "Currently equipped: " + str(player.weapon)
    weapon_store.set_footer(text="Do /weapon equip (weapon name) to equip a weapon.")

    return Page(embed=weapon_store)


def _editable_weapon(interaction: discord.Interaction, name: str) -> weapons.Weapon:
    weapon = weapons.get_weapon_for_server(must_exist(interaction.guild, "guild").id, name)
    if weapon is None:
        raise util.BattleBananaException(interaction.channel, "Weapon not found!")

    if weapon.is_stock():
        raise util.BattleBananaException(interaction.channel, "You cannot edit stock weapons!")

    return weapon


async def _apply_weapon_edits(weapon_name: str, submission: discord.Interaction, changes: dict[str, str]):
    weapon = _editable_weapon(submission, weapon_name)

    if len(changes) == 0:
        await submission.response.send_message(NO_WEAPON_CHANGES, ephemeral=True)

        return

    guild = must_exist(submission.guild, "guild")
    results: dict[str, object] = {
        changed_property: WEAPON_EDITS[changed_property](weapon, guild, value)
        for changed_property, value in changes.items()
    }
    heading = f"{weapon.icon} **{weapon.name_clean}** updates!\n"

    await finish_edit(submission, Edit(weapon, heading, results, changes.get(IMAGE_PROPERTY)))


def _set_hit_message(weapon: weapons.Weapon, _: discord.Guild, hit_message: str) -> str:
    if not weapon.acceptable_string(hit_message, MAX_HIT_MESSAGE_LENGTH):
        return f"Cannot be over {MAX_HIT_MESSAGE_LENGTH} characters!"

    weapon.hit_message = hit_message

    return f'"{util.ultra_escape_string(hit_message)}"'


def _set_ranged(weapon: weapons.Weapon, _: discord.Guild, answer: str) -> str:
    is_ranged = answer.lower() in misc.POSITIVE_BOOLS
    weapon.melee = not is_ranged

    return str(is_ranged).lower()


def _set_icon(weapon: weapons.Weapon, guild: discord.Guild, icon: str) -> str:
    if not util.is_discord_emoji(guild, icon):
        return "Must be an emoji! (custom emojis must be on this guild)"

    weapon.icon = icon

    return icon


def _set_image(weapon: weapons.Weapon, _: discord.Guild, image_url: str) -> str:
    weapon.image_url = image_url

    return f"<{image_url}>"


WEAPON_EDITS: dict[str, Callable[[weapons.Weapon, discord.Guild, str], str]] = {
    MESSAGE_PROPERTY: _set_hit_message,
    RANGED_PROPERTY: _set_ranged,
    ICON_PROPERTY: _set_icon,
    IMAGE_PROPERTY: _set_image,
}


async def setup(bot: commands.Bot):
    await bot.add_cog(Weapon())
