from dataclasses import dataclass
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.context import author_player, context, must_exist
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate
from dueutil.appcommands.items import MORE_ON_THE_NEXT_PAGE, RESALE_PRICE_DIVISOR
from dueutil.appcommands.transformers.amount import Count
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.game import awards, battles, players, stats, weapons
from dueutil.game.helpers import imagehelper, misc
from dueutil.permissions import Permission

WAGERS_WON_FOR_AWARD = 2500

REQUEST_NOT_FOUND = "Request not found!"
WAGER_DRAW = "Against all the odds the wager ended in a draw!"
WAGER_ACTIONS = "Do ``/wager accept (number)`` to accept a wager \nor ``/wager decline (number)`` to decline"


@dataclass(frozen=True)
class AcceptedWager:
    """A wager the player accepted from its sender."""

    player: players.Player
    sender: players.Player
    amount: int


@dataclass(frozen=True)
class Settlement:
    """How an accepted wager ended: what its players are told, and the money that changed hands."""

    summary: str
    transferred: float


class Battle(commands.Cog):
    """The slash commands to battle other players, for fun or for a wager."""

    wager = app_commands.Group(name="wager", description="Bet money on a battle with a player.", guild_only=True)

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @app_commands.command(extras={checks.LEGACY_EXTRA: "battle"})
    @app_commands.guild_only()
    @app_commands.describe(
        player1="The player to battle.",
        player2="The player who battles player1. Leave it empty to battle them yourself.",
    )
    async def battle(self, interaction: discord.Interaction, player1: PlayerArg, player2: PlayerArg | None = None):
        """
        Battle someone!

        /battle Player1 (Player2)

        If the "Player2" argument is given, Player1 battles Player2.

        Note! You don't gain any exp or reward from these battles!
        Please do not spam anyone with unwanted battles.
        """

        ctx = await context(interaction)
        author = author_player(ctx)
        if player1 == player2 or (player2 is None and player1 == author):
            raise util.BattleBananaException(ctx.channel, "Don't beat yourself up!")

        player_one, player_two = (author, player1) if player2 is None else (player1, player2)
        checks.persist_cooldown(interaction)
        await ctx.defer()

        battle_log = battles.get_battle_log(player_one=player_one, player_two=player_two)
        await imagehelper.battle_screen(ctx, player_one, player_two)
        await util.reply(ctx, embed=battle_log.embed)

        if battle_log.winner is None:
            await awards.give_award(ctx.channel, player_one, "InconceivableBattle")
            await awards.give_award(ctx.channel, player_two, "InconceivableBattle")

        await battles.give_awards_for_battle(ctx.channel, battle_log)

    @checks.requires(Permission.PLAYER)
    @wager.command(extras={checks.LEGACY_EXTRA: "wagerbattle"})
    @app_commands.describe(receiver="The player to wager against.", amount="How much to wager, such as 1000 or 10k.")
    async def create(self, interaction: discord.Interaction, receiver: PlayerArg, amount: Count):
        """
        Wagers a player that you will win a battle against them.

        /wager create @player amount

        Money will not be taken from your account after you use this command.
        If you cannot afford to pay when the wager is accepted you will be forced
        to sell your weapons.
        """

        ctx = await context(interaction)
        sender = author_player(ctx)

        if sender.id == receiver.id:
            raise util.BattleBananaException(ctx.channel, "You can't wager against yourself!")

        if sender.money - amount < 0:
            raise util.BattleBananaException(ctx.channel, "You can't afford this wager!")

        if len(receiver.received_wagers) >= gconf.THING_AMOUNT_CAP:
            raise util.BattleBananaException(
                ctx.channel, f"**{receiver.get_name_possession_clean()}** wager inbox is full!"
            )

        battles.BattleRequest(sender, receiver, amount)

        await util.reply(
            ctx,
            f"**{sender.name_clean}** wagers **{receiver.name_clean}** `{util.format_money(amount)}` "
            + "that they will win in a battle!",
        )

    @checks.requires(Permission.PLAYER)
    @wager.command(name="list", extras={checks.LEGACY_EXTRA: "mywagers"})
    @app_commands.describe(page="The page to start on.")
    async def list_wagers(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        Lists your received wagers.

        /wager list (page)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        wager_pages = Pages(
            partial(_wagers_page, player), page_count(len(player.received_wagers), misc.PAGINATOR_PAGE_SIZE)
        )

        await paginate(ctx, wager_pages, page - 1)

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @wager.command(extras={checks.LEGACY_EXTRA: "acceptwager"})
    @app_commands.describe(number="The number of the wager in your wager list.")
    async def accept(self, interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        """
        Accepts a wager!

        /wager accept (wager number)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        wager = _take_affordable_wager(ctx, player, number - 1)
        sender = players.find_player(wager.sender_id)
        if sender is None:
            raise util.BattleBananaException(ctx.channel, "Play no longer exists!")

        await ctx.defer()

        accepted = AcceptedWager(player, sender, wager.wager_amount)
        battle_log = battles.get_battle_log(player_one=player, player_two=sender)
        settlement = _settle(accepted, battle_log.winner)
        stats.increment_stat(stats.Stat.MONEY_TRANSFERRED, settlement.transferred)
        battle_log.embed.add_field(name="Wager results", value=settlement.summary, inline=False)

        await imagehelper.battle_screen(ctx, player, sender)
        await util.reply(ctx, embed=battle_log.embed)
        await _give_wager_awards(ctx, accepted, battle_log)
        await battles.give_awards_for_battle(ctx.channel, battle_log)
        sender.save()
        player.save()

    @checks.requires(Permission.PLAYER)
    @wager.command(extras={checks.LEGACY_EXTRA: "declinewager"})
    @app_commands.describe(number="The number of the wager in your wager list.")
    async def decline(self, interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        """
        Declines a wager.

        /wager decline (wager number)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        wager_index = number - 1
        if wager_index >= len(player.received_wagers):
            raise util.BattleBananaException(ctx.channel, REQUEST_NOT_FOUND)

        wager = player.received_wagers.pop(wager_index)
        player.save()
        sender = must_exist(players.find_player(wager.sender_id), "wager sender")

        await util.reply(ctx, f"**{player.name_clean}** declined a wager from **{sender.name_clean}**")


@misc.paginator
def _wager_fields(wagers_embed: discord.Embed, wager: battles.BattleRequest, **extras):
    sender = players.find_player(wager.sender_id)
    if sender is None:
        return

    wagers_embed.add_field(
        name=f"{extras["index"] + 1}. Request from {sender.name_clean}",
        value=f"<@{sender.id}> ``{util.format_money(wager.wager_amount)}``",
    )


def _wagers_page(player: players.Player, page_index: int) -> Page:
    wagers = player.received_wagers
    wager_list_embed = _wager_fields(
        wagers,
        page_index,
        title=player.get_name_possession_clean() + " Received Wagers",
        footer_more=MORE_ON_THE_NEXT_PAGE,
        empty_list="",
    )

    if len(wagers) == 0:
        wager_list_embed.add_field(
            name="No wagers received!", value="Wager requests you get from other players will appear here."
        )
    else:
        wager_list_embed.add_field(name="Actions", value=WAGER_ACTIONS, inline=False)

    return Page(embed=wager_list_embed)


def _take_affordable_wager(ctx: commands.Context, player: players.Player, wager_index: int) -> battles.BattleRequest:
    if wager_index >= len(player.received_wagers):
        raise util.BattleBananaException(ctx.channel, REQUEST_NOT_FOUND)

    if player.money - player.received_wagers[wager_index].wager_amount < 0:
        raise util.BattleBananaException(ctx.channel, "You can't afford the risk!")

    return player.received_wagers.pop(wager_index)


def _settle(accepted: AcceptedWager, winner: players.Player | None) -> Settlement:
    if winner == accepted.sender:
        return _pay_sender(accepted)

    if winner == accepted.player:
        return _collect_from_sender(accepted)

    return Settlement(WAGER_DRAW, accepted.amount)


def _pay_sender(accepted: AcceptedWager) -> Settlement:
    player, sender = accepted.player, accepted.sender
    player.money -= accepted.amount
    sender.money += accepted.amount
    sender.wagers_won += 1

    return Settlement(
        f":skull: **{player.name_clean}** lost to **{sender.name_clean}** "
        + f"and paid ``{util.format_money(accepted.amount)}``",
        accepted.amount,
    )


def _collect_from_sender(accepted: AcceptedWager) -> Settlement:
    player, sender = accepted.player, accepted.sender
    player.wagers_won += 1

    if sender.money - accepted.amount < 0:
        return _collect_what_sender_can_raise(accepted)

    player.money += accepted.amount
    sender.money -= accepted.amount

    return Settlement(
        _victory_line(accepted)
        + f"**{sender.name_clean}** paid **{player.name_clean}** ``{util.format_money(accepted.amount)}``",
        accepted.amount,
    )


def _collect_what_sender_can_raise(accepted: AcceptedWager) -> Settlement:
    player, sender = accepted.player, accepted.sender
    weapons_sold = _sell_equipped_weapon(sender) + _sell_stored_weapons_to_afford(sender, accepted.amount)
    amount_not_paid = max(0, accepted.amount - sender.money)
    amount_paid = accepted.amount - amount_not_paid
    sender.money -= amount_paid
    player.money += amount_paid

    return Settlement(_victory_line(accepted) + _forced_payback(accepted, weapons_sold, amount_paid), amount_paid)


def _sell_equipped_weapon(sender: players.Player) -> int:
    if sender.equipped["weapon"] == weapons.NO_WEAPON_ID:
        return 0

    sender.money += sender.weapon.get_summary().price // RESALE_PRICE_DIVISOR
    sender.weapon = weapons.NO_WEAPON_ID

    return 1


def _sell_stored_weapons_to_afford(sender: players.Player, amount: int) -> int:
    weapons_sold = 0

    for weapon in sender.get_owned_weapons():
        if sender.money - amount >= 0:
            break

        sender.discard_stored_weapon(weapon)
        sender.money += weapon.get_summary().price // RESALE_PRICE_DIVISOR
        weapons_sold += 1

    return weapons_sold


def _victory_line(accepted: AcceptedWager) -> str:
    return f":sparkles: **{accepted.player.name_clean}** won against **{accepted.sender.name_clean}**!\n"


def _forced_payback(accepted: AcceptedWager, weapons_sold: int, amount_paid: float) -> str:
    sender_name = accepted.sender.name_clean
    amount_paid_text = util.format_money(amount_paid)

    if weapons_sold == 0:
        return (
            f"**{sender_name}** could not afford to pay and had no weapons to sell! \n"
            + f"``{amount_paid_text}`` is all they could pay."
        )

    weapons_sale = (
        f"**{sender_name}** could not afford to pay and had to sell "
        + f"{weapons_sold} {util.s_suffix("weapon", weapons_sold)} \n"
    )

    if amount_paid != accepted.amount:
        return weapons_sale + f"They were still only able to pay ``{amount_paid_text}``. \nPathetic."

    return weapons_sale + f"They were able to muster up the full ``{amount_paid_text}``"


async def _give_wager_awards(ctx: commands.Context, accepted: AcceptedWager, battle_log):
    winner = battle_log.winner
    if winner is None:
        await awards.give_award(ctx.channel, accepted.player, "InconceivableWager")
        await awards.give_award(ctx.channel, accepted.sender, "InconceivableWager")

        return

    await awards.give_award(ctx.channel, winner, "YouWin", "Win a wager")
    await awards.give_award(ctx.channel, battle_log.loser, "YouLose", "Lose a wager!")

    if winner.wagers_won == WAGERS_WON_FOR_AWARD:
        await awards.give_award(ctx.channel, winner, "2500Wagers")


async def setup(bot: commands.Bot):
    await bot.add_cog(Battle())
