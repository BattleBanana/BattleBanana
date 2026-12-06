import asyncio

import discoin
import discord
from discord import Embed, app_commands
from discord.ext import commands, tasks

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.autocomplete import MAX_CHOICES
from dueutil.appcommands.context import author_player, context
from dueutil.appcommands.transformers.amount import Count
from dueutil.discoin import (
    CURRENCY_CODE,
    DISCOIN_SITE,
    BattleBananaDiscoin,
    log_transaction,
    receipt_url,
)
from dueutil.game import awards, emojis, players
from dueutil.permissions import Permission

REFRESH_SECONDS = 150
CHOICE_NAME_LIMIT = 100


class Discoin(commands.Cog):
    """The slash commands that exchange BBT with other bots through Discoin, and the Discoin event feed."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.client = BattleBananaDiscoin()

    async def cog_load(self):
        self.refresh_discoin.start()

    async def cog_unload(self):
        self.refresh_discoin.cancel()
        await self.client.close()

    @tasks.loop(seconds=REFRESH_SECONDS)
    async def refresh_discoin(self):
        await self.client.update_currencies()
        if self.refresh_discoin.current_loop == 0:
            await self.client.process_pending_transactions()

        await self.client.start()
        await self.client.settle_undone_transactions()

    @refresh_discoin.before_loop
    async def wait_until_ready(self):
        await self.bot.wait_until_ready()

    @refresh_discoin.error
    async def restart_failed_refresh(self, error: BaseException):
        util.logger.error("Discoin refresh failed, restarting in %s seconds", REFRESH_SECONDS, exc_info=error)
        await asyncio.sleep(REFRESH_SECONDS)
        self.refresh_discoin.restart()

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "currencies"})
    @app_commands.guild_only()
    async def currencies(self, interaction: discord.Interaction):
        """
        Display every currencies currently available on Discoin

        /currencies
        """

        ctx = await context(interaction)
        await util.reply(ctx, embed=_currencies_embed(self.client.currencies))

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "exchange"})
    @app_commands.guild_only()
    @app_commands.describe(amount="How many BBT to exchange.", currency="The code of the currency you get.")
    async def exchange(self, interaction: discord.Interaction, amount: Count, currency: str):
        """
        Exchange your BBT (BattleBanana Tokens) for other bot currencies!

        /exchange (amount) (currency)

        For more information go to: https://discoin.dev

        Note: Exchanges can take a few minutes to process!
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        currency = currency.upper()

        if currency == CURRENCY_CODE:
            raise util.BattleBananaException(
                ctx.channel, f"There is no reason to exchange {CURRENCY_CODE} for {CURRENCY_CODE}!"
            )

        if not self.client.has_currency(currency):
            raise util.BattleBananaException(
                ctx.channel, "Not a valid currency! Use `/currencies` to know which currency is available."
            )

        if player.money - amount < 0:
            await ctx.send(_cannot_afford_exchange(player, amount), ephemeral=True)

            return

        await ctx.defer()
        transaction = await self.client.make_exchange(ctx.channel, player, amount, currency)

        await awards.give_award(ctx.channel, player, "Discoin")
        await util.reply(ctx, embed=_exchange_embed(transaction, amount))
        await log_transaction(
            transaction,
            "Exchange",
            f"{amount} {CURRENCY_CODE} => {transaction.payout:.2f} {transaction.currency_to.abbreviation}",
        )

    @exchange.autocomplete("currency")
    async def currency_choices(self, _: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        typed = current.upper()

        return [
            app_commands.Choice(
                name=f"{currency.abbreviation} ({currency.name})"[:CHOICE_NAME_LIMIT], value=currency.abbreviation
            )
            for currency in self.client.currencies
            if currency.abbreviation != CURRENCY_CODE and typed in currency.abbreviation
        ][:MAX_CHOICES]


def _cannot_afford_exchange(player: players.Player, amount: int) -> str:
    needed = util.format_number(amount, full_precision=True, money=True)
    maximum = util.format_number(player.money, full_precision=True, money=True)

    return f"You do not have **{needed}**!\n" + f"The maximum you can exchange is **{maximum}**"


def _currencies_embed(currencies: list[discoin.Currency]) -> Embed:
    embed = Embed(title=emojis.DISCOIN + " Current currencies!", type="rich", color=gconf.DUE_COLOUR)

    for currency in currencies:
        embed.add_field(name=currency.abbreviation, value=currency.name)

    if len(embed.fields) == 0:
        embed.add_field(name="An error occured!", value="There was an error retrieving Discoin's currencies.")

    embed.set_footer(text=f"Visit {DISCOIN_SITE} for exchange rate.")

    return embed


def _exchange_embed(transaction: discoin.Transaction, amount: int) -> Embed:
    embed = Embed(title=emojis.DISCOIN + " Exchange complete!", type="rich", color=gconf.DUE_COLOUR)
    embed.add_field(
        name=f"Exchange amount ({CURRENCY_CODE}):", value=util.format_number(amount, money=True, full_precision=True)
    )
    embed.add_field(
        name=f"Result amount ({transaction.currency_to.abbreviation}):",
        value="$" + util.format_number_precise(transaction.payout),
    )
    embed.add_field(name="Receipt:", value=receipt_url(transaction.id), inline=False)
    embed.set_footer(text="Keep the receipt for if something goes wrong!")

    return embed


async def setup(bot: commands.Bot):
    await bot.add_cog(Discoin(bot))
