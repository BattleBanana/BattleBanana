import asyncio
import math
import random
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands
from pydealer import Deck

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.context import context, must_exist
from dueutil.appcommands.interactions.blackjack import STAND, TURN_TIMEOUT, BlackjackInteraction
from dueutil.appcommands.interactions.ridethebus import RideTheBusInteraction
from dueutil.appcommands.transformers.amount import Amount
from dueutil.game import gamble as card_games
from dueutil.game import players, stats
from dueutil.game.gamble import RideTheBusValidators
from dueutil.permissions import Permission

GAMBLE_COOLDOWN = 5
MIN_BET = 1
SHUFFLE_COUNT = 5

BLACKJACK = 21
BLACKJACK_COOLDOWN_NAME = "blackjack" + checks.SAVED_COOLDOWN_SUFFIX
BLACKJACK_BONUS = 1.5
DEALER_STANDS_AT = 17
TURN_PROMPT = f'Click on "hit" or "stand". This prompt will close in {TURN_TIMEOUT} seconds'

REVOLVER_CHAMBERS = 6
SURVIVING_CHAMBER = 1
SURVIVAL_REWARD_MULTIPLIER = 4
LONGEST_SUSPENSE_SECONDS = 2


@dataclass
class BlackjackHands:
    """The cards of the player and of the dealer in a blackjack game."""

    dealer: Any
    user: Any

    @property
    def user_value(self) -> int:
        return card_games.get_deck_value(self.user)

    @property
    def dealer_value(self) -> int:
        return card_games.get_deck_value(self.dealer)


@dataclass(frozen=True)
class BusStep:
    """
    A guess of ride the bus. is_right takes the drawn card, the cards drawn before it and the answer in lowercase.
    """

    name: str
    choices: tuple[str, ...]
    multiplier: float
    is_right: Callable[[Any, list, str], bool]


@dataclass
class BusRide:
    """How far a ride the bus game went: the cards drawn, and the multiplier of the last step passed."""

    bet: int
    dealt_cards: list = field(default_factory=list)
    multiplier: float = 0.0

    @property
    def has_passed_a_step(self) -> bool:
        return len(self.dealt_cards) > 0

    @property
    def payout(self) -> int:
        return math.floor(self.bet * self.multiplier)


BUS_STEPS = (
    BusStep(
        "Red/Black",
        ("Red", "Black"),
        0.65,
        lambda card, _, choice: RideTheBusValidators.validate_red_black(card, choice),
    ),
    BusStep(
        "Higher/Lower",
        ("Higher", "Lower"),
        1.30,
        lambda card, dealt_cards, choice: RideTheBusValidators.validate_higher_lower(card, dealt_cards[0], choice),
    ),
    BusStep(
        "In-Between/Outside",
        ("In-Between", "Outside"),
        1.75,
        lambda card, dealt_cards, choice: RideTheBusValidators.validate_in_between(
            card, dealt_cards[0], dealt_cards[1], choice
        ),
    ),
    BusStep(
        "Suit Guess",
        ("Hearts", "Diamonds", "Clubs", "Spades"),
        5.30,
        lambda card, _, choice: RideTheBusValidators.validate_suit_guess(card, choice),
    ),
)


class Gamble(commands.Cog):
    """This is a super cool category with some ~~gambling~~ surprise mechanics."""

    gamble = app_commands.Group(name="gamble", description="Bet your money on a game.", guild_only=True)

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(GAMBLE_COOLDOWN, "You can use blackjack again **[COOLDOWN]**!", save=True)
    @gamble.command(extras={checks.LEGACY_EXTRA: "blackjack"})
    @app_commands.describe(bet="How much to bet, such as 1000 or 10k.")
    async def blackjack(self, interaction: discord.Interaction, bet: Amount):
        """
        Play blackjack with BattleBanana.

        /gamble blackjack (bet)

        Game objective: Obtain 21 or the closest to win!
        [Card Values](https://battlebanana.xyz/img/21Values.png)

        Game Rules:
        - You and the dealer each get two cards
        - Click "hit" to draw a card or "stand" to stop; an unanswered turn is a stand
        - Cards 2 to 10 count as shown, Jack, Queen and King count 10, and an Ace counts 11 or 1
        - Going over 21 is a bust and loses your bet
        - Once you stand, the dealer draws until their hand reaches 17

        Rewards:
        - Beat the dealer: you win your bet
        - Beat the dealer with exactly 21: you win 1.5x your bet
        - Tie: you keep your bet
        """

        ctx = await context(interaction)
        player = interaction.extras[checks.PLAYER_EXTRA]
        _refuse_bet(ctx, player, bet)
        _keep_blackjack_on_cooldown(player)

        deck = _shuffled_deck()
        hands = BlackjackHands(dealer=deck.deal(2), user=deck.deal(2))

        table = discord.Embed(
            title="Blackjack dealer",
            description=f"{player.get_name_possession()} game. Current bet: ¤{bet}",
            type="rich",
            colour=gconf.DUE_COLOUR,
        )
        _show_hands(table, hands)
        table.set_footer(text=TURN_PROMPT)

        turn = BlackjackInteraction(interaction)
        message = await util.reply(ctx, embed=table, view=turn)

        while hands.user_value < BLACKJACK and hands.dealer_value < BLACKJACK:
            player.last_played = time.time()
            _keep_blackjack_on_cooldown(player)
            await turn.wait()

            if turn.value == STAND:
                break

            hands.user += deck.deal(1)
            _show_hands(table, hands)
            turn = BlackjackInteraction(interaction)
            await message.edit(embed=table, view=turn)

        while hands.dealer_value < DEALER_STANDS_AT and hands.user_value <= BLACKJACK:
            hands.dealer += deck.deal()

        winnings, result = _blackjack_outcome(hands, bet)
        gain = math.floor(winnings)
        player.money += gain
        player.command_rate_limits[BLACKJACK_COOLDOWN_NAME] = int(time.time())
        player.save()

        _show_hands(table, hands)
        table.add_field(name="Result", value=result + _blackjack_settlement(ctx, bet, gain), inline=False)
        table.set_footer()

        await message.edit(embed=table, view=None)

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(GAMBLE_COOLDOWN, "You can use russian roulette again **[COOLDOWN]**!", save=True)
    @gamble.command(extras={checks.LEGACY_EXTRA: "russianroulette"})
    @app_commands.describe(bet="How much to bet, such as 1000 or 10k.")
    async def roulette(self, interaction: discord.Interaction, bet: Amount):
        """
        Play Russian Roulette with your friends, the gun.

        /gamble roulette (bet)

        Game objective: Pray to survive.

        Game Rules:
        - The gun has 6 chambers and one pull decides the game
        - You survive 1 time in 6 and win 4x your bet: a bet of 1000 wins 4000
        - Otherwise you die and lose your bet
        """

        ctx = await context(interaction)
        player = interaction.extras[checks.PLAYER_EXTRA]
        _refuse_bet(ctx, player, bet)

        message = await util.reply(ctx, "Click...")
        await asyncio.sleep(random.random() * LONGEST_SUSPENSE_SECONDS)

        if secrets.randbelow(REVOLVER_CHAMBERS) == SURVIVING_CHAMBER:
            ending = _survive_roulette(player, bet)
        else:
            ending = _die_at_roulette(ctx, player, bet)

        await message.edit(content=message.content + ending)
        player.save()

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(GAMBLE_COOLDOWN, "You can use ride the bus again **[COOLDOWN]**!", save=True)
    @gamble.command(extras={checks.LEGACY_EXTRA: "ridethebus"})
    @app_commands.describe(bet="How much to bet, such as 1000 or 10k.")
    async def ridethebus(self, interaction: discord.Interaction, bet: Amount):
        """
        Play Ride the Bus with your very own chauffeur, BattleBanana.

        /gamble ridethebus (bet)

        Game objective: Ride the bus until the end!

        Game Rules:
        - Step 1: Guess the color of the card (Red or Black)
          - Reds are Hearts and Diamonds
          - Blacks are Spades and Clubs
        - Step 2: Guess if the next card is higher or lower than the previous card
          - Lowest card is a 2
          - Highest card is an Ace
        - Step 3: Guess if the next card is in-between or outside the previous two cards
        - Step 4: Guess the suit of the next card

        Reward multipliers (highest step reached):
        - Step 1: Red/Black (0.65x)
        - Step 2: Higher/Lower (1.30x)
        - Step 3: In-Between/Outside (1.75x)
        - Step 4: Suit Guess (5.30x)
        """

        ctx = await context(interaction)
        player = interaction.extras[checks.PLAYER_EXTRA]
        _refuse_bet(ctx, player, bet)

        deck = _shuffled_deck()
        ride = BusRide(bet)
        board = discord.Embed(
            title="Ride the Bus",
            description=f"Bet: **¤{bet}**\nGet ready to ride the bus!",
            colour=gconf.DUE_COLOUR,
        )
        message = await util.reply(ctx, embed=board)

        for step in BUS_STEPS:
            _show_step(board, ride, step)
            guess = _step_buttons(interaction, ride, step)
            await message.edit(embed=board, view=guess)
            await guess.wait()

            if guess.value is None:
                break

            card = deck.deal(1)[0]
            is_right = step.is_right(card, ride.dealt_cards, guess.value)
            ride.dealt_cards.append(card)

            if not is_right:
                _show_wrong_guess(board, ride, guess.value)
                await message.edit(embed=board, view=None)
                _lose_bet(ctx, player, bet)

                return

            ride.multiplier = step.multiplier

        if ride.multiplier == 0:
            board.title = "Ride the Bus"
            board.description = "The bus ride ended before it started. No money was lost."
            await message.edit(embed=board, view=None)

            return

        gain = ride.payout - bet
        player.money += gain
        player.save()
        board.colour = _settle_ride(ctx, gain)
        board.title = "Ride the Bus - Result"
        board.description = (
            f"Multiplier: **{ride.multiplier}x**\n"
            f"Cards drawn:\n- {"\n- ".join(str(card) for card in ride.dealt_cards)}\n"
            f"{"Won" if gain >= 0 else "Lost"}: **¤{abs(gain)}**"
        )

        await message.edit(embed=board, view=None)


def _refuse_bet(ctx: commands.Context, player: players.Player, bet: int):
    if bet < MIN_BET:
        raise util.BattleBananaException(ctx.channel, "You cannot bet under ¤1")

    if bet > player.money:
        raise util.BattleBananaException(ctx.channel, "You cannot bet more than you have!")


def _shuffled_deck() -> Deck:
    deck = Deck() + Deck() + Deck() + Deck()
    deck.shuffle(SHUFFLE_COUNT)

    return deck


def _pay_battle_banana(ctx: commands.Context, amount: int):
    battle_banana = players.find_player(must_exist(ctx.guild, "guild").me.id)
    if battle_banana is not None:
        battle_banana.money += amount
        battle_banana.save()


def _keep_blackjack_on_cooldown(player: players.Player):
    player.command_rate_limits[BLACKJACK_COOLDOWN_NAME] = int(time.time()) + TURN_TIMEOUT


def _show_hands(table: discord.Embed, hands: BlackjackHands):
    table.clear_fields()
    table.add_field(name=f"Your hand ({hands.user_value})", value=str(hands.user))
    table.add_field(name=f"Dealer's hand ({hands.dealer_value})", value=str(hands.dealer))


def _blackjack_outcome(hands: BlackjackHands, bet: int) -> tuple[float, str]:
    user_value, dealer_value = hands.user_value, hands.dealer_value

    if user_value > dealer_value:
        return _outcome_of_higher_hand(hands, bet)

    if user_value < dealer_value:
        return _outcome_of_lower_hand(hands, bet)

    return 0, f"This is a tie! {user_value}-{dealer_value}"


def _outcome_of_higher_hand(hands: BlackjackHands, bet: int) -> tuple[float, str]:
    if hands.user_value > BLACKJACK:
        return -bet, "You busted!"

    if hands.user_value == BLACKJACK:
        return bet * BLACKJACK_BONUS, "You win with a blackjack!"

    return bet, f"You win with an hand of {hands.user_value} against {hands.dealer_value}."


def _outcome_of_lower_hand(hands: BlackjackHands, bet: int) -> tuple[float, str]:
    if hands.dealer_value == BLACKJACK:
        return -bet, "Dealer win with a blackjack!"

    if hands.dealer_value < BLACKJACK:
        return -bet, f"Dealer win with an hand of {hands.dealer_value} against {hands.user_value}."

    if hands.user_value == BLACKJACK:
        return bet * BLACKJACK_BONUS, "Dealer busted!"

    return bet, "Dealer busted!"


def _blackjack_settlement(ctx: commands.Context, bet: int, gain: int) -> str:
    if gain > 0:
        stats.increment_stat(stats.Stat.MONEY_GENERATED, gain, source="blackjack")

        return f" You were rewarded with `¤{gain}`"

    if gain < 0:
        stats.increment_stat(stats.Stat.MONEY_REMOVED, bet, source="blackjack")
        _pay_battle_banana(ctx, bet)

        return f" You lost `¤{bet}`."

    return " You got your bet back!"


def _survive_roulette(player: players.Player, bet: int) -> str:
    reward = bet * SURVIVAL_REWARD_MULTIPLIER
    player.money += reward
    stats.increment_stat(stats.Stat.MONEY_GENERATED, reward, source="russianroulette")

    return f"\nYou survived and won `¤{reward}`!"


def _die_at_roulette(ctx: commands.Context, player: players.Player, bet: int) -> str:
    player.money -= bet
    stats.increment_stat(stats.Stat.MONEY_REMOVED, bet, source="russianroulette")
    _pay_battle_banana(ctx, bet)

    return f"\nYou died and lost `¤{bet}`!"


def _show_step(board: discord.Embed, ride: BusRide, step: BusStep):
    cards_text = f"\nCards drawn: {", ".join(str(card) for card in ride.dealt_cards)}" if ride.dealt_cards else ""
    payout_line = f"Current Payout (if you stop here): **¤{ride.payout}**\n" if ride.has_passed_a_step else ""

    board.title = f"Ride the Bus - Step {len(ride.dealt_cards) + 1}: {step.name}"
    board.description = f"Bet: **¤{ride.bet}**\n{payout_line}**{step.name}**: Make your choice!{cards_text}"


def _step_buttons(interaction: discord.Interaction, ride: BusRide, step: BusStep) -> RideTheBusInteraction:
    guess = RideTheBusInteraction(interaction, step.choices)

    if ride.has_passed_a_step:
        guess.allow_stopping()

    return guess


def _show_wrong_guess(board: discord.Embed, ride: BusRide, choice: str):
    card = ride.dealt_cards[-1]
    colour_hint = ""

    if len(ride.dealt_cards) == 1:
        colour_hint = f" ({"Red" if card.suit in card_games.RTB_COLORS["red"] else "Black"})"

    board.title = "Ride the Bus - Game Over"
    board.description = f"You chose **{choice.title()}** but drew **{card}{colour_hint}**!\nYou lost **¤{ride.bet}**."
    board.colour = discord.Colour.red()


def _lose_bet(ctx: commands.Context, player: players.Player, bet: int):
    player.money -= bet
    player.save()
    stats.increment_stat(stats.Stat.MONEY_REMOVED, bet, source="ridethebus")
    _pay_battle_banana(ctx, bet)


def _settle_ride(ctx: commands.Context, gain: int) -> discord.Colour:
    if gain > 0:
        stats.increment_stat(stats.Stat.MONEY_GENERATED, gain, source="ridethebus")

    if gain >= 0:
        return discord.Colour.green()

    stats.increment_stat(stats.Stat.MONEY_REMOVED, abs(gain), source="ridethebus")
    _pay_battle_banana(ctx, abs(gain))

    return discord.Colour.red()


async def setup(bot: commands.Bot):
    await bot.add_cog(Gamble())
