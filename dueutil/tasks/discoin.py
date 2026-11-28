import asyncio

import discoin
from discord import Embed
from discord.ext import tasks

import generalconfig as gconf
from dueutil import util
from dueutil.game import players, stats
from dueutil.game.stats import Stat

DISCOIN_SITE = "https://discoin.dev"
CURRENCY_CODE = "BBT"
MINIMUM_PAYOUT = 1
POLL_INTERVAL_SECONDS = 150

client = discoin.Client(gconf.other_configs["discoinKey"], CURRENCY_CODE)

currencies = []
codes = []


def receipt_url(transaction_id):
    return f"{DISCOIN_SITE}/transactions/{transaction_id}"


async def update_discoin():
    new_currencies = await client.fetch_currencies()

    global currencies, codes
    currencies = sorted(new_currencies, key=lambda currency: currency.abbreviation)
    codes = [currency.abbreviation for currency in currencies]


async def make_transaction(sender_id, amount, to):
    return await client.create_transaction(to, amount, sender_id)


async def refund_transaction(transaction):
    await client.mark_refunded(transaction.id)
    util.logger.warning("Reversed transaction: %s", transaction.id)


@tasks.loop(seconds=POLL_INTERVAL_SECONDS)
async def process_transactions():
    if not util.clients[0].is_ready():
        return

    await update_discoin()
    util.logger.info("Processing Discoin transactions.")

    transactions = await client.fetch_pending_transactions()
    for transaction in transactions:
        await process_or_skip_transaction(transaction)


@process_transactions.error
async def restart_failed_polling(error):
    util.logger.error("Discoin polling failed, restarting in %s seconds", POLL_INTERVAL_SECONDS, exc_info=error)
    await asyncio.sleep(POLL_INTERVAL_SECONDS)
    process_transactions.restart()


async def process_or_skip_transaction(transaction):
    try:
        await process_transaction(transaction)
    except Exception:
        util.logger.exception(
            "Discoin transaction %s for user %s with payout %s failed",
            transaction.id,
            transaction.user_id,
            transaction.payout,
        )


async def process_transaction(transaction):
    client = util.clients[0]
    user_id = transaction.user_id
    payout = int(transaction.payout)

    player = players.find_player(user_id)
    if player is None or payout < MINIMUM_PAYOUT:
        await refund_transaction(transaction)
        client.run_task(notify_complete, user_id, transaction, failed=True)

        return

    await client.mark_completed(transaction.id)
    await credit_completed_transaction(player, transaction)
    client.run_task(notify_complete, user_id, transaction)
    await log_received_transaction(user_id, transaction)


async def credit_completed_transaction(player, transaction):
    try:
        add_payout(player, int(transaction.payout))
    except Exception:
        await report_uncredited_transaction(transaction)
        raise


def add_payout(player, payout):
    stats.increment_stat(Stat.DISCOIN_RECEIVED, payout)
    player.money += payout
    player.save()


async def report_uncredited_transaction(transaction):
    message = "Discoin transaction %s is Completed on Discoin but user %s was not credited the payout of %s" % (
        transaction.id,
        transaction.user_id,
        transaction.payout,
    )
    util.logger.critical(message)
    await util.duelogger.error(message + f" <@{gconf.other_configs['owner']}>")


async def log_received_transaction(user_id, transaction):
    amount = transaction.amount
    payout = int(transaction.payout)

    embed = Embed(
        title="Discion Transaction",
        description="Receipt ID: [%s](%s)" % (transaction.id, receipt_url(transaction.id)),
        type="rich",
        colour=gconf.DUE_COLOUR,
    )
    embed.add_field(name="User:", value=f"{user_id}")
    embed.add_field(
        name="Exchange",
        value="%.2f %s => %s %s" % (amount, transaction.currency_from.abbreviation, payout, CURRENCY_CODE),
        inline=False,
    )

    util.logger.info("Processed discoin transaction %s", transaction.id)
    await util.say(gconf.discoin_channel, embed=embed)


async def notify_complete(user_id, transaction, failed=False):
    user_id = int(user_id)
    client = util.clients[0]
    user = await client.fetch_user(user_id)
    try:
        await user.create_dm()
        embed = Embed(
            title="Discion Transaction",
            description="Receipt ID: %s" % transaction.id,
            type="rich",
            colour=gconf.DUE_COLOUR,
        )
        embed.set_footer(text="Keep the receipt in case something goes wrong!")

        if not failed:
            payout = int(transaction.payout)
            amount = transaction.amount

            embed.add_field(
                name="Exchange amount (%s):" % transaction.currency_from.abbreviation,
                value="$" + util.format_number_precise(amount),
            )
            embed.add_field(
                name=f"Result amount ({CURRENCY_CODE}):",
                value=util.format_number(payout, money=True, full_precision=True),
            )
            embed.add_field(name="Receipt:", value=receipt_url(transaction.id), inline=False)
        else:
            embed.add_field(
                name=":warning: Your Discoin exchange has been reversed",
                value="To exchange to BattleBanana you must be a player and the amount has to be worth at least 1 BBT.",
            )

        try:
            await user.send(embed=embed)
        except Exception as error:
            util.logger.error(
                f"Could not notify the {'successful' if not failed else 'failed'} transaction to the user: %s", error
            )

    except Exception as error:
        util.logger.error("Could not notify discoin complete %s", error)
