from functools import partial

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import dbconn, util
from dueutil.appcommands import checks
from dueutil.appcommands.context import author_player, context, must_exist
from dueutil.appcommands.interactions.confirm import confirm
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate
from dueutil.appcommands.transformers.amount import Count
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.game import awards as game_awards
from dueutil.game import emojis, gamerules, players, stats
from dueutil.game.configs import codes
from dueutil.game.helpers import imagehelper
from dueutil.permissions import Permission

AWARDS_PER_PAGE = 5
QUEST_LEVEL_MARGIN = 10
RECEIVE_LIMIT_MULTIPLIER = 10
SENDER_WITHOUT_RECEIVE_LIMIT = 426822266412728323
SUGAR_DADDY_MINIMUM = 50
WISH_BUILD_UP = 0.005

PRESTIGE_WARNING = "This action cannot be reverted, are you sure you want to prestige?"
WISH_MADE = ":stars: You made a wish! Does it increase the chance of a quest spawn?! Who knows?"


class Player(commands.Cog):
    """The slash commands about players: profiles, awards and transfers."""

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @checks.also_replaces("myinfo")
    @app_commands.command(extras={checks.LEGACY_EXTRA: "info"})
    @app_commands.guild_only()
    @app_commands.describe(player="The player to show. Leave it empty to show yourself.")
    async def info(self, interaction: discord.Interaction, player: PlayerArg | None = None):
        """
        Shows your info, or the info of another player!

        /info (player)
        """

        ctx = await context(interaction)
        checks.persist_cooldown(interaction)
        await ctx.defer()
        await imagehelper.stats_screen(ctx, _chosen_player(interaction, player))

    @checks.requires(Permission.PLAYER)
    @checks.also_replaces("myprofile")
    @app_commands.command(extras={checks.LEGACY_EXTRA: "profile"})
    @app_commands.guild_only()
    @app_commands.describe(player="The player to link. Leave it empty to link your own profile.")
    async def profile(self, interaction: discord.Interaction, player: PlayerArg | None = None):
        """
        Gives the link to your battlebanana.xyz profile, or to a player's profile!

        /profile (player)
        """

        ctx = await context(interaction)

        if player is None:
            await util.reply(ctx, _own_profile_message(_player_profile_url(ctx.author.id)))
        else:
            await util.reply(ctx, _profile_message(player, _player_profile_url(player.id)))

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @checks.also_replaces("myawards")
    @app_commands.command(extras={checks.LEGACY_EXTRA: "awards"})
    @app_commands.guild_only()
    @app_commands.describe(player="The player to show. Leave it empty to show yourself.", page="The page to start on.")
    async def awards(
        self,
        interaction: discord.Interaction,
        player: PlayerArg | None = None,
        page: app_commands.Range[int, 1] = 1,
    ):
        """
        Shows your awards, or a player's awards!

        /awards (player) (page number)
        """

        ctx = await context(interaction)
        checks.persist_cooldown(interaction)
        awarded_player = _chosen_player(interaction, player)
        first_page_index = page - 1
        if first_page_index != 0 and first_page_index * AWARDS_PER_PAGE >= len(awarded_player.awards):
            raise util.BattleBananaException(ctx.channel, "Page not found")

        await ctx.defer()
        award_pages = Pages(
            partial(_awards_page, ctx, awarded_player),
            page_count(len(awarded_player.awards), AWARDS_PER_PAGE),
            checks.IMAGE_REQUEST_COOLDOWN,
        )
        await paginate(ctx, award_pages, first_page_index)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "compare"})
    @app_commands.guild_only()
    @app_commands.describe(
        player1="The first player.", player2="The second player. Leave it empty to compare yourself."
    )
    async def compare(self, interaction: discord.Interaction, player1: PlayerArg, player2: PlayerArg | None = None):
        """
        Compares 2 player's statistic!

        /compare Player1 (Player2)

        If the "Player2" argument is not given, it will compare you to the "Player1"
        """

        ctx = await context(interaction)
        author = author_player(ctx)
        if player2 is None and player1 == author:
            raise util.BattleBananaException(
                ctx.channel, "There is no reason to compare yourself! You are as good as yourself (:"
            )

        if player1 == player2:
            raise util.BattleBananaException(ctx.channel, "There is no reason to compare the same player!")

        if player2 is None:
            player2 = player1
            player1 = author

        compare_embed = discord.Embed(title=f"Comparing **{player1.name_clean}** with **{player2.name_clean}**!")
        compare_embed.add_field(name=player1.name_clean, value=_compared_stats(player1), inline=True)
        compare_embed.add_field(name=player2.name_clean, value=_compared_stats(player2), inline=True)

        await util.reply(ctx, embed=compare_embed)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "sendcash"})
    @app_commands.guild_only()
    @app_commands.describe(
        receiver="The player who gets the cash.",
        amount="How much to send, such as 1000 or 10k.",
        message="A note to attach to the receipt.",
    )
    async def sendcash(
        self, interaction: discord.Interaction, receiver: PlayerArg, amount: Count, message: str | None = None
    ):
        """
        Sends some cash to another player.

        /sendcash @player amount (optional message)

        Note: The maximum amount someone can receive is ten times their limit.
        """

        ctx = await context(interaction)
        sender = author_player(ctx)
        amount_string = util.format_money(amount)

        if receiver.id == sender.id:
            raise util.BattleBananaException(ctx.channel, "There is no reason to send money to yourself!")

        if sender.money - amount < 0:
            await ctx.send(_cannot_afford_transfer(sender, amount_string), ephemeral=True)

            return

        max_receive = int(receiver.item_value_limit * RECEIVE_LIMIT_MULTIPLIER)
        if amount > max_receive and sender.id != SENDER_WITHOUT_RECEIVE_LIMIT:
            await ctx.send(
                f"**{amount_string}** is more than ten times **{receiver.name_clean}**'s limit!\n"
                + f"The maximum **{receiver.name_clean}** can receive is **{util.format_money(max_receive)}**!",
                ephemeral=True,
            )

            return

        sender.money -= amount

        battle_banana = players.find_player(must_exist(ctx.guild, "guild").me.id)
        taxed_amount = await util.tax(amount, battle_banana, "sendcash")
        taxed_amount_string = util.format_money(taxed_amount)
        receiver.money += taxed_amount

        sender.save()
        receiver.save()

        stats.increment_stat(stats.Stat.MONEY_TRANSFERRED, taxed_amount)

        if taxed_amount >= SUGAR_DADDY_MINIMUM:
            await game_awards.give_award(ctx.channel, sender, "SugarDaddy", "Sugar daddy!")

        transaction_log = _receipt(f"{emojis.BBT_WITH_WINGS} transaction complete!", sender, receiver)
        transaction_log.add_field(name="Transaction amount (BBT):", value=taxed_amount_string, inline=False)
        _attach_note(transaction_log, message)
        transaction_log.set_footer(
            text="Please keep this receipt for your records • "
            + f"{util.format_money(amount - taxed_amount)} (13%) was subtracted for taxes"
        )
        util.logger.info(
            "%s (%s) sent %s (%s) to %s (%s)",
            sender.name,
            sender.id,
            amount_string,
            taxed_amount_string,
            receiver.name,
            receiver.id,
        )

        await util.reply(ctx, embed=transaction_log)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "sendquest"})
    @app_commands.guild_only()
    @app_commands.describe(
        receiver="The player who gets the quest.",
        quest_number="The number of the quest in your quest list.",
        message="A note to attach to the receipt.",
    )
    async def sendquest(
        self,
        interaction: discord.Interaction,
        receiver: PlayerArg,
        quest_number: app_commands.Range[int, 1],
        message: str | None = None,
    ):
        """
        Sends one of your quest to another player.

        /sendquest @player (quest number) (optional message)

        Note: The quest can't be 10 level higher the other player's level.
        """

        ctx = await context(interaction)
        sender = author_player(ctx)
        quest_index = quest_number - 1

        if receiver.id == sender.id:
            raise util.BattleBananaException(ctx.channel, "There is no reason to send a quest to yourself!")

        if quest_index >= len(sender.quests):
            raise util.BattleBananaException(ctx.channel, "Quest not found!")

        quest = sender.quests[quest_index]
        highest_quest_level = receiver.level + QUEST_LEVEL_MARGIN
        if quest.level > highest_quest_level:
            raise util.BattleBananaException(
                ctx.channel,
                "The quest is too strong for the player! Highest quest level for this player is "
                + str(highest_quest_level)
                + "!",
            )

        sent_quest = quest.name + ", level " + str(quest.level)

        receiver.quests.append(quest)
        del sender.quests[quest_index]

        quest.quester_id = receiver.id
        quest.quester = receiver

        receiver.save()
        sender.save()

        transaction_log = _receipt(emojis.QUESTER + " Transaction complete!", sender, receiver)
        transaction_log.add_field(name="Transaction:", value=sent_quest, inline=False)
        _attach_note(transaction_log, message)
        transaction_log.set_footer(text="Please keep this receipt for your records.")
        util.logger.info("%s (%s) sent %s to %s (%s)", sender.name, sender.id, sent_quest, receiver.name, receiver.id)

        await util.reply(ctx, embed=transaction_log)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "prestige"})
    @app_commands.guild_only()
    async def prestige(self, interaction: discord.Interaction):
        """
        Make you restart from 0, keeping few stats and having some bonuses :)

        /prestige
        """

        ctx = await context(interaction)
        if not await confirm(ctx, PRESTIGE_WARNING):
            return

        player = author_player(ctx)
        if player.is_top_dog():
            raise util.BattleBananaException(ctx.channel, "You cannot prestige when you are the Top Dog!")

        required_level = gamerules.get_level_for_prestige(player.prestige_level)
        required_money = gamerules.get_money_for_prestige(player.prestige_level)

        if player.level < required_level:
            raise util.BattleBananaException(
                ctx.channel, f"You need to be level {required_level} or higher to go to the next prestige!"
            )

        if player.money < required_money:
            raise util.BattleBananaException(
                ctx.channel,
                f"You need atleast {util.format_number_precise(required_money)} {emojis.BBT} "
                + "to afford the next prestige!",
            )

        player.money -= required_money
        stats.increment_stat(stats.Stat.MONEY_REMOVED, required_money, source="prestige")
        player.prestige()

        if required_level > 0:
            await game_awards.give_award(ctx.channel, player, "Prestige")

        await util.reply(ctx, f"You successfully prestiged! You are now at prestige {player.prestige_level}, congrats!")

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "redeem"})
    @app_commands.guild_only()
    @app_commands.describe(code="The code to redeem.")
    async def redeem(self, interaction: discord.Interaction, code: str):
        """
        Redeem your code

        /redeem (code)
        """

        ctx = await context(interaction)
        price = codes.redeem(code)
        if price is None:
            raise util.BattleBananaException(ctx.channel, "Code does not exist!")

        player = author_player(ctx)
        player.money += price
        player.save()

        await util.reply(ctx, f"You successfully redeemed **{util.format_money(price)}** !!")

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "wish"})
    @app_commands.guild_only()
    async def wish(self, interaction: discord.Interaction):
        """
        Does this increase the chance of a quest spawn?!

        /wish

        Who knows?

        Me.
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        player.quest_spawn_build_up += WISH_BUILD_UP

        await ctx.send(WISH_MADE, ephemeral=True)


def _chosen_player(interaction: discord.Interaction, player: players.Player | None) -> players.Player:
    if player is None:
        return interaction.extras[checks.PLAYER_EXTRA]

    return player


def _player_profile_url(player_id: int) -> str | None:
    private_record = dbconn.conn()["public_profiles"].find_one({"_id": player_id})

    if private_record is None or private_record["private"]:
        return None

    return f"https://battlebanana.xyz/player/id/{player_id}"


def _own_profile_message(profile_url: str | None) -> str:
    if profile_url is None:
        return (
            ":lock: Your profile is currently set to private!\n"
            + "If you want a public profile login to <https://battlebanana.xyz/>"
            + " and make your profile public in the settings."
        )

    return f"Your profile is at {profile_url}"


def _profile_message(player: players.Player, profile_url: str | None) -> str:
    if profile_url is None:
        return f":lock: **{player.get_name_possession_clean()}** profile is private!"

    return f"**{player.get_name_possession_clean()}** profile is at {profile_url}"


def _awards_page(ctx: commands.Context, player: players.Player, page_index: int) -> Page:
    image = imagehelper.awards_image(ctx, player, page_index, is_player_sender=ctx.author.id == player.id)
    stats.increment_stat(stats.Stat.IMAGES_SERVED)

    return Page(
        content=":trophy: **" + player.get_name_possession_clean() + "** Awards!",
        file=imagehelper.image_to_discord_file(image, "awards_list.png"),
    )


def _compared_stats(player: players.Player) -> str:
    return (
        f"Prestige: {player.prestige_level}\n"
        + f"Level: {player.level}\n"
        + f"Health: {player.hp * player.strg:.2f}\n"
        + f"Attack: {player.attack:.2f}\n"
        + f"Strength: {player.strg:.2f}\n"
        + f"Accuracy: {player.accy:.2f}"
    )


def _cannot_afford_transfer(sender: players.Player, amount_string: str) -> str:
    if sender.money > 0:
        return (
            "You do not have **" + amount_string + "**!\n"
            "The maximum you can transfer is **" + util.format_money(sender.money) + "**"
        )

    return "You do not have any money to transfer!"


def _receipt(title: str, sender: players.Player, receiver: players.Player) -> discord.Embed:
    transaction_log = discord.Embed(title=title, type="rich", color=gconf.DUE_COLOUR)
    transaction_log.add_field(name="Sender:", value=sender.name_clean)
    transaction_log.add_field(name="Recipient:", value=receiver.name_clean)

    return transaction_log


def _attach_note(transaction_log: discord.Embed, message: str | None):
    if message is not None:
        transaction_log.add_field(name=":pencil: Attached note:", value=message, inline=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(Player())
