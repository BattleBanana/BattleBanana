"""
BattleBanana's Discoin client: the currency list, exchanges and the handlers of the Discoin event feed.
"""

import aiohttp
import discoin
import discoin.errors as discoin_errors
import discord
from discord import Embed

import generalconfig as gconf
from dueutil import dbconn, util
from dueutil.game import players, stats
from dueutil.game.stats import Stat

DISCOIN_SITE = "https://discoin.dev"
CURRENCY_CODE = "BBT"
MINIMUM_PAYOUT = 1
TRANSACTION_TITLE = "Discion Transaction"
REFUSED_EXCHANGE = "To exchange to BattleBanana you must be a player and the amount has to be worth at least 1 BBT."

type AnyTransaction = discoin.Transaction | discoin.FeedTransaction


class BattleBananaDiscoin(discoin.Client):
    """The Discoin client of BattleBanana: the currency list and the handlers of its event feed."""

    def __init__(self):
        super().__init__(gconf.other_configs["discoinKey"], CURRENCY_CODE)
        self.currencies: list[discoin.Currency] = []
        self.codes_by_id: dict[str, str] = {}

    async def update_currencies(self):
        currencies = await self.fetch_currencies()
        self.currencies = sorted(currencies, key=lambda currency: currency.abbreviation)
        self.codes_by_id = {currency.id: currency.abbreviation for currency in self.currencies}

    def has_currency(self, code: str) -> bool:
        return code in self.codes_by_id.values()

    async def on_transaction_created(self, event: discoin.TransactionEvent) -> discoin.EventStatus:
        if event.test:
            return discoin.EventStatus.HANDLED

        return await self._receive(event.transaction)

    async def process_pending_transactions(self):
        """Receives the exchanges into BBT left pending, such as those sent while the bot was offline."""
        for transaction in await self.fetch_pending_transactions():
            if await self._receive(transaction) is discoin.EventStatus.REFUNDED:
                await self.mark_refunded(transaction.id)

    async def _receive(self, transaction: AnyTransaction) -> discoin.EventStatus:
        source_code = self.codes_by_id[transaction.currency_from_id]
        if source_code == CURRENCY_CODE:
            return discoin.EventStatus.HANDLED

        player = players.find_player(transaction.user_id)
        payout = int(transaction.payout)
        if player is None or payout < MINIMUM_PAYOUT:
            util.logger.warning("Refunding Discoin transaction %s", transaction.id)
            await _send_dm(transaction.user_id, _refused_embed(transaction))

            return discoin.EventStatus.REFUNDED

        await self.mark_completed(transaction.id)
        player.money += payout
        player.save()
        stats.increment_stat(Stat.DISCOIN_RECEIVED, payout)

        await _send_dm(transaction.user_id, _received_embed(transaction, source_code))
        await log_transaction(
            transaction, "Exchange", f"{transaction.amount:.2f} {source_code} => {payout} {CURRENCY_CODE}"
        )

        return discoin.EventStatus.HANDLED

    async def on_transaction_cancelled(self, event: discoin.TransactionEvent) -> discoin.EventStatus:
        return await _settle_undone_event(event)

    async def on_transaction_reversed(self, event: discoin.TransactionEvent) -> discoin.EventStatus:
        return await _settle_undone_event(event)

    async def on_error(self, error: Exception, event: discoin.TransactionEvent | None):
        util.logger.error("The Discoin event feed failed on %s", event, exc_info=error)

    async def make_exchange(
        self, channel: discord.abc.Messageable, player: players.Player, amount: int, currency: str
    ) -> discoin.Transaction:
        """Sends the BBT to Discoin, takes it from the player and records the amount a refund gives back."""
        transaction = await self._create_exchange(channel, player, amount, currency)
        player.money -= amount
        player.save()
        dbconn.record_discoin_deduction(transaction.id, player.id, amount)

        return transaction

    async def settle_undone_transactions(self):
        """Gives back the exchanges undone since the last call, including those the receiving bot refunded, which the
        event feed sends nothing for, then marks every undone transaction handled."""
        for transaction in await self.fetch_undone_transactions():
            deduction = dbconn.pop_discoin_deduction(transaction.id)
            if deduction is not None:
                await _refund(transaction, deduction, transaction.status.value.lower())

            await self.mark_handled(transaction.id)

    async def _create_exchange(
        self, channel: discord.abc.Messageable, player: players.Player, amount: int, currency: str
    ) -> discoin.Transaction:
        try:
            return await self.create_transaction(currency, amount, player.id)
        except discoin_errors.InternalServerError as server_error:
            raise util.BattleBananaException(
                channel, f"Something went wrong at Discoin! {server_error}"
            ) from server_error
        except discoin_errors.BadRequest as request_error:
            raise util.BattleBananaException(channel, str(request_error)) from request_error
        except (discoin_errors.WebTimeoutError, aiohttp.ClientError) as connection_error:
            util.logger.error("Discoin exchange failed %s", connection_error)
            raise util.BattleBananaException(channel, "Something went wrong at Discoin!") from connection_error


def receipt_url(transaction_id: str) -> str:
    return f"{DISCOIN_SITE}/transactions/{transaction_id}"


async def log_transaction(transaction: AnyTransaction, name: str, value: str):
    embed = Embed(
        title=TRANSACTION_TITLE,
        description=f"Receipt ID: [{transaction.id}]({receipt_url(transaction.id)})",
        type="rich",
        colour=gconf.DUE_COLOUR,
    )
    embed.add_field(name="User:", value=f"{transaction.user_id}")
    embed.add_field(name=name, value=value, inline=False)

    util.logger.info("Discoin transaction %s: %s", transaction.id, value)
    await util.say(gconf.discoin_channel, embed=embed)


async def _settle_undone_event(event: discoin.TransactionEvent) -> discoin.EventStatus:
    if event.test:
        return discoin.EventStatus.HANDLED

    transaction = event.transaction
    word = event.event.removeprefix("transaction.")
    deduction = dbconn.pop_discoin_deduction(transaction.id)
    if deduction is None:
        await log_transaction(transaction, f"Exchange {word}", "Nothing given back")
    else:
        await _refund(transaction, deduction, word)

    return discoin.EventStatus.HANDLED


async def _refund(transaction: AnyTransaction, deduction: tuple[int, int], word: str):
    player_id, amount = deduction

    player = players.find_player(player_id)
    if player is None:
        return

    player.money += amount
    player.save()

    await _send_dm(player.id, _refunded_embed(transaction, word, amount))
    await log_transaction(transaction, f"Exchange {word}", f"{amount} {CURRENCY_CODE} given back")


def _dm_embed(transaction: AnyTransaction) -> Embed:
    embed = Embed(
        title=TRANSACTION_TITLE, description=f"Receipt ID: {transaction.id}", type="rich", colour=gconf.DUE_COLOUR
    )
    embed.set_footer(text="Keep the receipt in case something goes wrong!")

    return embed


def _received_embed(transaction: AnyTransaction, source_code: str) -> Embed:
    embed = _dm_embed(transaction)
    embed.add_field(
        name=f"Exchange amount ({source_code}):", value="$" + util.format_number_precise(transaction.amount)
    )
    embed.add_field(
        name=f"Result amount ({CURRENCY_CODE}):",
        value=util.format_number(int(transaction.payout), money=True, full_precision=True),
    )
    embed.add_field(name="Receipt:", value=receipt_url(transaction.id), inline=False)

    return embed


def _refused_embed(transaction: AnyTransaction) -> Embed:
    embed = _dm_embed(transaction)
    embed.add_field(name=":warning: Your Discoin exchange has been reversed", value=REFUSED_EXCHANGE)

    return embed


def _refunded_embed(transaction: AnyTransaction, word: str, amount: int) -> Embed:
    embed = _dm_embed(transaction)
    embed.add_field(
        name=f":warning: Your Discoin exchange has been {word}",
        value=f"You got your {util.format_number(amount, money=True, full_precision=True)} back.",
    )

    return embed


async def _send_dm(user_id: int, embed: Embed):
    try:
        user = await util.fetch_user(user_id)
        await user.send(embed=embed)
    except discord.HTTPException as error:
        util.logger.warning("Could not send the Discoin receipt to user %s: %s", user_id, error)
