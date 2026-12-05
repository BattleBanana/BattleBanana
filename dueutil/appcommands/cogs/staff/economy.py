import math
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.cogs.staff import groups
from dueutil.appcommands.context import context
from dueutil.appcommands.interactions.pagination import Page, Pages, paginate
from dueutil.appcommands.transformers.amount import Amount, Count
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.game import awards, game, players
from dueutil.game.configs import codes
from dueutil.permissions import Permission

CODES_PER_PAGE = 30
MINIMUM_EXP = 0.1
STATS_PER_EXP = 300

CODES_FOOTER = "These codes can only be used once! Use /redeem (code) to redeem the prize!"
NO_CODES = "No code to display!"


class EconomyCommands(commands.Cog):
    """The /staff economy commands: cash, prestige, exp, awards, donors and codes."""

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "givecash"})
    @app_commands.describe(
        amount="How much to give, such as 1000 or 10k. A negative amount takes cash away.",
        player="A player who gets the cash.",
        player2="Another player.",
        player3="Another player.",
        player4="Another player.",
        player5="Another player.",
    )
    async def givecash(
        self,
        interaction: discord.Interaction,
        *,
        amount: Amount,
        player: PlayerArg,
        player2: PlayerArg | None = None,
        player3: PlayerArg | None = None,
        player4: PlayerArg | None = None,
        player5: PlayerArg | None = None,
    ):
        """
        Gives cash to up to five players, or takes it away.

        /staff economy givecash (amount) @player (@player2 … @player5)
        """

        ctx = await context(interaction)
        to_send = ""

        receivers = [receiver for receiver in (player, player2, player3, player4, player5) if receiver is not None]
        for receiver in receivers:
            receiver.money += amount
            to_send += _cash_change_line(receiver, amount)
            receiver.save()

        await util.reply(ctx, to_send)

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "setcash"})
    @app_commands.describe(player="The player whose balance is set.", amount="The new balance, such as 1000 or 10k.")
    async def setcash(self, interaction: discord.Interaction, player: PlayerArg, amount: Amount):
        """
        Sets the balance of a player.

        /staff economy setcash @player (amount)
        """

        ctx = await context(interaction)
        player.money = amount
        player.save()
        amount_str = util.format_number(amount, money=True, full_precision=True)
        await util.reply(ctx, f"Set **{player.get_name_possession_clean()}** balance to ``{amount_str}``")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "setprestige"})
    @app_commands.describe(player="The player whose prestige is set.", prestige="The new prestige level.")
    async def setprestige(self, interaction: discord.Interaction, player: PlayerArg, prestige: int):
        """
        Sets the prestige level of a player.

        /staff economy setprestige @player (prestige)
        """

        ctx = await context(interaction)
        player.prestige_level = prestige
        player.save()
        await util.reply(ctx, f"Set prestige to **{prestige}** for **{player.get_name_possession_clean()}**")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "giveexp"})
    @app_commands.describe(player="The player who gets the exp.", exp="How much exp to give, at least 0.1.")
    async def giveexp(self, interaction: discord.Interaction, player: PlayerArg, exp: float):
        """
        Gives exp to a player.

        /staff economy giveexp @player (exp)
        """

        ctx = await context(interaction)

        if exp < MINIMUM_EXP:
            raise util.BattleBananaException(ctx.channel, f"The minimum exp that can be given is {MINIMUM_EXP}!")

        increase_stat = exp / STATS_PER_EXP
        player.progress(increase_stat, increase_stat, increase_stat, max_exp=math.inf, max_attr=math.inf)
        await util.reply(
            ctx, f"**{player.name_clean}** has been given **{util.format_number(exp, full_precision=True)}** exp!"
        )
        await game.check_for_level_up(ctx, player)
        player.save()

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "giveaward"})
    @app_commands.describe(player="The player who gets the award.", award_id="The id of the award.")
    async def giveaward(self, interaction: discord.Interaction, player: PlayerArg, award_id: str):
        """
        Gives an award to a player.

        /staff economy giveaward @player (award id)
        """

        ctx = await context(interaction)

        award = awards.get_award(award_id)
        if award is None:
            raise util.BattleBananaException(ctx.channel, "Award not found!")

        if award_id in player.awards:
            await ctx.send(f"**{player.name_clean}** already has the award **{award.name}**.", ephemeral=True)

            return

        await util.reply(ctx, f":trophy: Gave the award **{award.name}** to **{player.name_clean}**!")
        await awards.give_award(ctx.channel, player, award_id)

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "toggledonor"})
    @app_commands.describe(player="The player who becomes a donor, or stops being one.")
    async def toggledonor(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Makes a player a donor, or takes the donor status away.

        /staff economy toggledonor @player
        """

        ctx = await context(interaction)

        player.donor = not player.donor
        if player.donor:
            await util.reply(ctx, f"**{player.name_clean}** is now a donor!")
        else:
            await util.reply(ctx, f"**{player.name_clean}** is no longer donor")

        player.save()

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "generatecode"})
    @app_commands.describe(
        value="The prize of each code, such as 1000 or 10k.",
        count="How many codes to generate.",
        show="Whether to show the new codes.",
    )
    async def generatecode(
        self, interaction: discord.Interaction, value: Count, count: app_commands.Range[int, 1] = 1, show: bool = True
    ):
        """
        Generates the number of codes (count) with the prize (value).

        /staff economy generatecode (value) (count) (show)
        """

        ctx = await context(interaction)
        new_codes = codes.generate(value, count)

        if not show:
            await ctx.send(f":white_check_mark: Generated **{len(new_codes)}** codes!", ephemeral=True)

            return

        await util.reply(ctx, embed=_codes_embed(new_codes))

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.economy.command(extras={checks.LEGACY_EXTRA: "showcodes"})
    @app_commands.describe(page="The page to start on.")
    async def showcodes(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        Shows remaining codes

        /staff economy showcodes (page)
        """

        ctx = await context(interaction)
        code_pages = Pages(partial(_codes_page, ctx), _code_page_count())
        await paginate(ctx, code_pages, page - 1)


def _cash_change_line(receiver: players.Player, amount: int) -> str:
    amount_str = util.format_number(abs(amount), money=True, full_precision=True)

    if amount >= 0:
        return f"Added ``{amount_str}`` to **{receiver.get_name_possession_clean()}** account!\n"

    return f"Subtracted ``{amount_str}`` to **{receiver.get_name_possession_clean()}** account!\n"


def _code_page_count() -> int:
    # codes.get_paged never serves the last page, so it is not counted.
    return max(1, (len(codes.codes) - 1) // CODES_PER_PAGE)


def _codes_page(ctx: commands.Context, page_index: int) -> Page:
    paged_codes = codes.get_paged(page_index + 1, CODES_PER_PAGE)
    if paged_codes is None:
        raise util.BattleBananaException(ctx.channel, "Page not found")

    return Page(embed=_codes_embed(paged_codes))


def _codes_embed(listed_codes: list[codes.PromoCode]) -> discord.Embed:
    code_embed = discord.Embed(title="New codes!", type="rich", colour=gconf.DUE_COLOUR)
    code_embed.add_field(name="Codes:", value="\n".join(code.code for code in listed_codes) or NO_CODES)
    code_embed.set_footer(text=CODES_FOOTER)

    return code_embed
