import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image

import generalconfig as gconf
from dueutil import commandtypes, permissions, util
from dueutil.appcommands import checks
from dueutil.appcommands.autocomplete import name_choices
from dueutil.appcommands.context import author_player, context, must_exist, slash_command
from dueutil.appcommands.images import give_checked_image
from dueutil.appcommands.interactions.confirm import confirm
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate
from dueutil.appcommands.items import MORE_ON_THE_NEXT_PAGE
from dueutil.appcommands.modals.edit import IMAGE_PROPERTY, Edit, finish_edit
from dueutil.appcommands.modals.quest import (
    ACCURACY_PROPERTY,
    ATTACK_PROPERTY,
    HP_PROPERTY,
    PERCENT,
    SPAWN_PROPERTY,
    STRENGTH_PROPERTY,
    QuestEditModal,
)
from dueutil.game import awards, battles, emojis, game, players, quests, stats, weapons
from dueutil.game.helpers import imagehelper, misc
from dueutil.permissions import Permission

WEAPON_PROPERTY = "weapon"
TASK_PROPERTY = "task"
CHANNEL_PROPERTY = "channel"

QUESTS_PER_PAGE = 5
DEFAULT_SPAWN_CHANCE = 25.0
MIN_SPAWN_CHANCE = 1
MAX_SPAWN_CHANCE = 25
MIN_BASE_STAT = 1
MIN_BASE_HP = 30
LOSS_SPAWN_BUILD_UP = 0.1
LOSING_STREAK_FOR_AWARD = 10
MAX_EXP_PER_PRESTIGE = 10000
EVERY_CHANNEL_OR_NONE = ("ALL", "NONE")

ACCEPT_ALL_WARNING = (
    "Check your equipped weapon, cash and stats.\n"
    + "This command will accept **all your quests** "
    + "and could potentially result in :bangbang:**MASSIVE money loss**:bangbang: "
    + f"{emojis.NOT_STONK}.\nAre you sure you want to continue?"
)
DECLINE_ALL_WARNING = "This will **__permanently__** delete **__all__** your quests!"
RESET_WARNING = "This will **__permanently__** delete all your quests!"
NO_QUEST_CHANGES = "You need to provide a valid list of changes for the quest!"
NOT_A_NUMBER = "Must be a number!"
QUESTS_CHANGED = "Your quests changed since this list was made, run `/quest list` again."
FORGOTTEN_QUEST_TASK = "do a long forgotten quest:"


class RejectedValue(Exception):
    """A value /quest edit refuses for a property; the message tells its user why."""


@dataclass(frozen=True)
class QuestFight:
    """A battle a player fought against one of their quests."""

    player: players.Player
    quest: quests.ActiveQuest
    turns: int


@dataclass(frozen=True)
class StatsBefore:
    """What a player had before accepting all their quests."""

    exp: float
    attack: float
    strg: float
    accy: float
    money: float


@dataclass
class QuestSpree:
    """The battles of a player who accepts all their quests. turn_counts starts with the player's average."""

    player: players.Player
    turn_counts: list[float]
    wins: int = 0
    losses: int = 0
    draws: int = 0

    def average_turns(self) -> float:
        return sum(self.turn_counts) / len(self.turn_counts)

    def quests_fought(self) -> int:
        return self.wins + self.losses + self.draws


async def _server_quests(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    if not permissions.has_permission(interaction.user, checks.required_permission(slash_command(interaction))):
        return []

    guild = must_exist(interaction.guild, "guild")

    return name_choices((quest.name for quest in quests.get_server_quest_list(guild).values()), current)


async def _server_weapons(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    guild = must_exist(interaction.guild, "guild")

    return name_choices((weapon.name for weapon in weapons.get_weapons_for_server(guild).values()), current)


class Quest(commands.Cog):
    """The slash commands about quests: the ones you received, and the ones a server spawns."""

    quest = app_commands.Group(name="quest", description="Your quests and the server's.", guild_only=True)

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @quest.command(name="list", extras={checks.LEGACY_EXTRA: "myquests"})
    @app_commands.describe(page="The page to start on.")
    async def list_quests(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        Shows the list of active quests you have pending.

        /quest list (page)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        first_page_index = page - 1
        if first_page_index != 0 and first_page_index * QUESTS_PER_PAGE >= len(player.quests):
            raise util.BattleBananaException(ctx.channel, "Page not found")

        checks.persist_cooldown(interaction)
        await ctx.defer()
        await paginate(ctx, await _quest_pages(ctx, player), first_page_index)

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @quest.command(extras={checks.LEGACY_EXTRA: "questinfo"})
    @app_commands.describe(number="The number of the quest in your quest list.")
    async def info(self, interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        """
        Shows a simple stats page for the quest

        /quest info (quest number)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        quest_index = number - 1
        if quest_index >= len(player.quests):
            raise util.BattleBananaException(ctx.channel, quests.QUEST_NOT_FOUND)

        checks.persist_cooldown(interaction)
        await ctx.defer()
        await imagehelper.quest_screen(ctx, player.quests[quest_index])

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @quest.command(extras={checks.LEGACY_EXTRA: "acceptquest"})
    @app_commands.describe(number="The number of the quest in your quest list.")
    async def accept(self, interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        """
        You know what to do. Spam ``/quest accept 1``!

        /quest accept (quest number)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        quest = _take_quest_to_fight(ctx, player, number - 1)
        await ctx.defer()

        battle_log = battles.get_battle_log(player_one=player, player_two=quest, p2_prefix="the ")
        stats.increment_stat(stats.Stat.QUESTS_ATTEMPTED)
        fight = QuestFight(player, quest, battle_log.turn_count)
        quest_results = await _resolve_quest_fight(ctx, fight, battle_log.winner)
        battle_log.embed.add_field(name="Quest results", value=quest_results, inline=False)

        await imagehelper.battle_screen(ctx, player, quest)
        await util.reply(ctx, embed=battle_log.embed)
        await _give_quest_fight_award(ctx, fight, battle_log.winner)
        player.save()

    @checks.requires(Permission.PLAYER)
    @quest.command(extras={checks.LEGACY_EXTRA: "acceptallquests"})
    async def acceptall(self, interaction: discord.Interaction):
        """
        ``/quest accept``, but without the spamming!

        /quest acceptall
        """

        ctx = await context(interaction)
        if not await confirm(ctx, ACCEPT_ALL_WARNING):
            return

        player = author_player(ctx)
        _refuse_quest_spree(ctx, player)

        if player.quest_day_start == 0:
            player.quest_day_start = time.time()

        stats_before = StatsBefore(player.exp, player.attack, player.strg, player.accy, player.money)
        spree = QuestSpree(player, [player.misc_stats["average_quest_battle_turns"]])

        for quest in list(player.quests):
            await _fight_in_spree(ctx, spree, quest)

        player.misc_stats["average_quest_battle_turns"] = round(spree.average_turns(), 2)

        await util.reply(ctx, embed=_spree_embed(spree, stats_before))
        await _give_spree_awards(ctx, spree)
        player.save()

    @checks.requires(Permission.PLAYER)
    @quest.command(extras={checks.LEGACY_EXTRA: "declinequest"})
    @app_commands.describe(number="The number of the quest in your quest list.")
    async def decline(self, interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        """
        Declines a quest because you're too wimpy to accept it.

        /quest decline (quest number)
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        quest_index = number - 1
        if quest_index >= len(player.quests):
            raise util.BattleBananaException(ctx.channel, quests.QUEST_NOT_FOUND)

        quest = player.quests.pop(quest_index)
        player.save()
        quest_info = quest.info
        quest_task = quest_info.task if isinstance(quest_info, quests.Quest) else FORGOTTEN_QUEST_TASK

        await util.reply(
            ctx, f"**{player.name_clean}** declined to {quest_task} **{quest.name_clean} [Level {quest.level}]**!"
        )

    @checks.requires(Permission.PLAYER)
    @quest.command(extras={checks.LEGACY_EXTRA: "declineallquests"})
    async def declineall(self, interaction: discord.Interaction):
        """
        Declines all of your quests because you're too wimpy to do any of them.

        /quest declineall
        """

        ctx = await context(interaction)
        if not await confirm(ctx, DECLINE_ALL_WARNING):
            return

        player = author_player(ctx)
        quests_count = len(player.quests)
        if quests_count == 0:
            raise util.BattleBananaException(ctx.channel, "You have no quests to decline!")

        player.quests.clear()
        player.save()

        await util.reply(ctx, f"Declined {quests_count} quests!")

    @checks.requires(Permission.SERVER_ADMIN)
    @quest.command(extras={checks.LEGACY_EXTRA: "createquest"})
    @app_commands.describe(
        name="The name of the quest.",
        attack="The base attack: how strong the quest would be at level 1.",
        strength="The base strength.",
        accuracy="The base accuracy.",
        hp="The base HP.",
        task='What players are asked to do, such as "Kill the".',
        weapon="The weapon the quest fights with.",
        image_url="The address of an image of the quest.",
        spawn_chance="How often the quest spawns, in percent.",
    )
    @app_commands.autocomplete(weapon=_server_weapons)
    async def create(
        self,
        interaction: discord.Interaction,
        *,
        name: str,
        attack: float,
        strength: float,
        accuracy: float,
        hp: float,
        task: str | None = None,
        weapon: str | None = None,
        image_url: str | None = None,
        spawn_chance: float = DEFAULT_SPAWN_CHANCE,
    ):
        """
        Creates a quest for the guild!

        /quest create (name) (base attack) (base strength) (base accuracy) (base hp)

        You can also add (task) (weapon) (image url) (spawn chance)

        Note a base value is how strong the quest would be at level 1

        __Example__:
        Basic Quest:
            ``/quest create name:Mega Mouse attack:1.3 strength:2 accuracy:1.1 hp:32``
            This creates a quest named "Mega Mouse".
        Advanced Quest:
            Add ``task:Kill the weapon:Dagger image_url:https://battlebanana.xyz/img/snek_man.png spawn_chance:21``
            This quest has the message "Kill the" when it pops up, a dagger,
            a quest icon image and a spawn chance of 21%
        """

        ctx = await context(interaction)
        guild = must_exist(ctx.guild, "guild")
        if len(quests.get_server_quest_list(guild)) >= gconf.THING_AMOUNT_CAP:
            raise util.BattleBananaException(
                ctx.channel, f"Whoa, you've reached the limit of {gconf.THING_AMOUNT_CAP} quests!"
            )

        extras: dict[str, object] = {"spawn_chance": spawn_chance}

        if task is not None:
            extras["task"] = task

        if weapon is not None:
            extras["weapon_id"] = _quest_weapon(ctx, weapon).w_id

        new_quest = quests.Quest(name, attack, strength, accuracy, hp, **extras, ctx=ctx)
        await util.reply(
            ctx,
            f":white_check_mark: {util.ultra_escape_string(new_quest.task)} **{new_quest.name_clean}** is now active!",
        )
        await give_checked_image(ctx, new_quest, image_url)

    @checks.requires(Permission.SERVER_ADMIN)
    @quest.command(extras={checks.LEGACY_EXTRA: "editquest"})
    @app_commands.describe(
        name="The quest to edit.",
        weapon="The new weapon of the quest.",
        image="The address of the new image of the quest.",
        task="The new task message of the quest.",
        channel='Where the quest spawns: "all", "none" or channel mentions.',
    )
    @app_commands.autocomplete(name=_server_quests, weapon=_server_weapons)
    async def edit(
        self,
        interaction: discord.Interaction,
        *,
        name: str,
        weapon: str | None = None,
        image: str | None = None,
        task: str | None = None,
        channel: str | None = None,
    ):
        """
        Opens a form to edit a quest of the guild.

        /quest edit (quest name) (weapon) (image) (task) (channel)

        The form shows the base stats and the spawn chance of the quest.
        Only the values you change in it are updated.
        This is also how you set quest channels!

        Example usage:

            /quest edit name:snek man task:Kill the monster

            /quest edit name:slime channel:#slime_fields
        """

        quest = _server_quest(interaction, name)
        options = {WEAPON_PROPERTY: weapon, IMAGE_PROPERTY: image, TASK_PROPERTY: task, CHANNEL_PROPERTY: channel}
        option_changes = {changed_property: value for changed_property, value in options.items() if value is not None}
        form = QuestEditModal(slash_command(interaction), quest, QuestEditRequest(quest.name, option_changes).apply)

        await interaction.response.send_modal(form)

    @checks.requires(Permission.SERVER_ADMIN)
    @quest.command(extras={checks.LEGACY_EXTRA: "removequest"})
    @app_commands.describe(name="The quest to remove.")
    @app_commands.autocomplete(name=_server_quests)
    async def remove(self, interaction: discord.Interaction, name: str):
        """
        Systematically exterminates all instances of the quest...

        /quest remove (quest name)

        ...Even those yet to be born
        """

        ctx = await context(interaction)
        quest = _server_quest(interaction, name)

        quests.remove_quest_from_server(must_exist(ctx.guild, "guild"), name.lower())
        await util.reply(ctx, ":white_check_mark: **" + quest.name_clean + "** is no more!")

    @checks.requires(Permission.REAL_SERVER_ADMIN)
    @quest.command(extras={checks.LEGACY_EXTRA: "resetquests"})
    async def reset(self, interaction: discord.Interaction):
        """
        Genocide in a command!

        /quest reset

        This command will **delete all quests** on your guild.
        """

        ctx = await context(interaction)
        if not await confirm(ctx, RESET_WARNING):
            return

        quests_deleted = quests.remove_all_quests(must_exist(ctx.guild, "guild"))
        if quests_deleted == 0:
            await util.reply(ctx, "There's no quests to delete!")

            return

        await util.reply(
            ctx,
            ":wastebasket: Your quests have been reset — "
            + f"**{quests_deleted} {util.s_suffix("quest", quests_deleted)}** deleted.",
        )

    @checks.requires(Permission.SERVER_ADMIN)
    @quest.command(extras={checks.LEGACY_EXTRA: "serverquests"})
    @app_commands.describe(name="A quest to see the base stats of.", page="The page to start on.")
    @app_commands.autocomplete(name=_server_quests)
    async def server(
        self, interaction: discord.Interaction, name: str | None = None, page: app_commands.Range[int, 1] = 1
    ):
        """
        Lists the quests active on your guild.

        /quest server (quest name) (page)

        If you would like to see the base stats of a quest do /quest server (quest name)

        Remember you can edit any of the quests on your guild with /quest edit
        """

        ctx = await context(interaction)
        guild = must_exist(ctx.guild, "guild")

        if name is None:
            await paginate(ctx, _server_quest_pages(guild), page - 1)
        else:
            await util.reply(ctx, embed=_quest_info_embed(guild, _server_quest(interaction, name)))


async def _quest_pages(ctx: commands.Context, player: players.Player) -> Pages:
    listed_quests = list(player.quests)
    quest_page_count = page_count(len(listed_quests), QUESTS_PER_PAGE)
    images = [await imagehelper.quests_image(ctx, player, page_index) for page_index in range(quest_page_count)]

    return Pages(partial(_quests_page, player, listed_quests, images), quest_page_count, checks.IMAGE_REQUEST_COOLDOWN)


def _quests_page(
    player: players.Player, listed_quests: list[quests.ActiveQuest], images: list[Image.Image], page_index: int
) -> Page:
    if player.quests != listed_quests:
        raise util.BattleBananaException(None, QUESTS_CHANGED)

    stats.increment_stat(stats.Stat.IMAGES_SERVED)

    return Page(
        content=emojis.QUEST + " **" + player.get_name_possession_clean() + "** Quests!",
        file=imagehelper.image_to_discord_file(images[page_index], "myquests.png"),
    )


def _take_quest_to_fight(ctx: commands.Context, player: players.Player, quest_index: int) -> quests.ActiveQuest:
    if quest_index >= len(player.quests):
        raise util.BattleBananaException(ctx.channel, quests.QUEST_NOT_FOUND)

    if player.money - player.quests[quest_index].money // 2 < 0:
        raise util.BattleBananaException(ctx.channel, "You can't afford the risk!")

    if player.quests_completed_today >= quests.MAX_DAILY_QUESTS:
        raise util.BattleBananaException(ctx.channel, f"You can't do more than {quests.MAX_DAILY_QUESTS} quests a day!")

    return player.quests.pop(quest_index)


async def _resolve_quest_fight(ctx: commands.Context, fight: QuestFight, winner) -> str:
    player = fight.player
    # Not really an average: the new value is halfway between the old one and this fight.
    average_turns = (player.misc_stats["average_quest_battle_turns"] + fight.turns) / 2
    player.misc_stats["average_quest_battle_turns"] = average_turns

    if winner == fight.quest:
        return await _lose_quest_fight(ctx, fight)

    if winner == player:
        return await _win_quest_fight(ctx, fight, average_turns)

    return ":question: Against all you drew with the quest!"


async def _lose_quest_fight(ctx: commands.Context, fight: QuestFight) -> str:
    money_dropped = fight.quest.money // 2
    await _take_quest_loss(ctx, fight)

    return (
        f":skull: **{fight.player.name_clean}** lost to the **{fight.quest.name_clean}** "
        + f"and dropped ``{util.format_money(money_dropped)}``"
    )


async def _take_quest_loss(ctx: commands.Context, fight: QuestFight):
    player = fight.player
    player.money -= fight.quest.money // 2
    stats.increment_stat(stats.Stat.MONEY_REMOVED, fight.quest.money // 2, source="quests")
    player.quest_spawn_build_up += LOSS_SPAWN_BUILD_UP
    player.misc_stats["quest_losing_streak"] += 1

    if player.misc_stats["quest_losing_streak"] == LOSING_STREAK_FOR_AWARD:
        await awards.give_award(ctx.channel, player, "QuestLoser")


async def _win_quest_fight(ctx: commands.Context, fight: QuestFight, average_turns: float) -> str:
    player, quest = fight.player, fight.quest

    if player.quest_day_start == 0:
        player.quest_day_start = time.time()

    player.quests_completed_today += 1
    player.quests_won += 1
    reward = (
        f":sparkles: **{player.name_clean}** defeated the **{quest.name}** "
        + f"and was rewarded with ``{util.format_money(quest.money)}`` "
    )

    gains = player.calculate_progress(quest, fight.turns, average_turns)
    add_strg, add_attack, add_accy, _ = gains
    exp_before = player.total_exp
    _progress_from_quest(player, gains)
    exp_gain = player.total_exp - exp_before

    player.money += quest.money
    await _record_quest_win(ctx, fight)

    return f"{reward}and `{round(exp_gain)}` EXP\n" + players.STAT_GAIN_FORMAT % (add_attack, add_strg, add_accy)


def _progress_from_quest(player: players.Player, gains: tuple[float, float, float, float]):
    add_strg, add_attack, add_accy, max_stats_gain = gains
    player.progress(
        add_attack,
        add_strg,
        add_accy,
        max_attr=max_stats_gain,
        max_exp=MAX_EXP_PER_PRESTIGE * player.prestige_multiplicator(),
    )


async def _record_quest_win(ctx: commands.Context, fight: QuestFight):
    player, quest = fight.player, fight.quest
    stats.increment_stat(stats.Stat.MONEY_CREATED, quest.money)
    stats.increment_stat(stats.Stat.MONEY_GENERATED, quest.money, source="quests")

    quest_info = quest.info
    if isinstance(quest_info, quests.Quest):
        quest_info.times_beaten += 1
        quest_info.save()

    await game.check_for_level_up(ctx, player)
    player.misc_stats["quest_losing_streak"] = 0


async def _give_quest_fight_award(ctx: commands.Context, fight: QuestFight, winner):
    if winner == fight.player:
        await awards.give_award(ctx.channel, fight.player, "QuestDone", "*Saved* the guild!")
    elif winner == fight.quest:
        await awards.give_award(ctx.channel, fight.player, "RedMist", "Red mist...")
    else:
        await awards.give_award(ctx.channel, fight.player, "InconceivableQuest")


def _refuse_quest_spree(ctx: commands.Context, player: players.Player):
    if not player.donor:
        raise util.BattleBananaException(ctx.channel, "This command is for donors only!")

    total_quests = len(player.quests)
    if total_quests == 0:
        raise util.BattleBananaException(ctx.channel, "You have no quests!")

    if player.money < sum(quest.money for quest in player.quests) // 2:
        raise util.BattleBananaException(ctx.channel, "You can't afford the risk of doing all of your quests!")

    if player.quests_completed_today + total_quests >= quests.MAX_DAILY_QUESTS:
        raise util.BattleBananaException(
            ctx.channel,
            "You can't accept all your quests because it will exceed your daily quest limit of "
            + str(quests.MAX_DAILY_QUESTS),
        )


async def _fight_in_spree(ctx: commands.Context, spree: QuestSpree, quest: quests.ActiveQuest):
    player = spree.player
    battle_log = battles.get_battle_log(player_one=player, player_two=quest, p2_prefix="the ")
    fight = QuestFight(player, quest, battle_log.turn_count)
    spree.turn_counts.append(fight.turns)
    stats.increment_stat(stats.Stat.QUESTS_ATTEMPTED)

    if battle_log.winner == quest:
        spree.losses += 1
        await _take_quest_loss(ctx, fight)
    elif battle_log.winner == player:
        spree.wins += 1
        await _win_quest_in_spree(ctx, fight, spree.average_turns())
    else:
        spree.draws += 1

    player.quests.remove(quest)


async def _win_quest_in_spree(ctx: commands.Context, fight: QuestFight, average_turns: float):
    player, quest = fight.player, fight.quest
    player.money += quest.money
    player.quests_completed_today += 1
    player.quests_won += 1
    _progress_from_quest(player, player.calculate_progress(quest, fight.turns, average_turns))

    await _record_quest_win(ctx, fight)


def _spree_embed(spree: QuestSpree, stats_before: StatsBefore) -> discord.Embed:
    player = spree.player
    battle_embed = discord.Embed(title="Battle Results", type="rich", color=gconf.DUE_COLOUR)
    battle_embed.add_field(
        name="Quests Fought",
        value=(
            f"Total quests: {spree.quests_fought()}\n"
            + f"Won: {spree.wins}\n"
            + f"Lost: {spree.losses}\n"
            + f"Draw: {spree.draws}\n"
            + f"Total Turns: {int(sum(spree.turn_counts))}\n"
            + f"Average Turns: {player.misc_stats["average_quest_battle_turns"]}"
        ),
    )
    battle_embed.add_field(
        name="Results",
        value=(
            f"{emojis.ATK}: {round(player.attack - stats_before.attack, 2)}\n"
            + f"{emojis.ACCY}: {round(player.accy - stats_before.accy, 2)}\n"
            + f"{emojis.STRG}: {round(player.strg - stats_before.strg, 2)}\n"
            + f"Money: ¤{player.money - stats_before.money}\n"
            + f"EXP: {round(player.exp - stats_before.exp)}"
        ),
    )
    battle_embed.set_footer(
        text="If the money is negative, then you lost more money from losing battles than you gained from winning them."
    )

    return battle_embed


async def _give_spree_awards(ctx: commands.Context, spree: QuestSpree):
    player = spree.player

    if spree.wins > 0:
        await awards.give_award(ctx.channel, player, "QuestDone", "*Saved* the guild!")

    if spree.losses > 0:
        await awards.give_award(ctx.channel, player, "RedMist", "Red mist...")

    if spree.draws > 0:
        await awards.give_award(ctx.channel, player, "InconceivableQuest")


def _quest_weapon(ctx: commands.Context, weapon_name_or_id: str) -> weapons.Weapon:
    weapon = weapons.find_weapon(must_exist(ctx.guild, "guild"), weapon_name_or_id)
    if weapon is None:
        raise util.BattleBananaException(ctx.channel, "Weapon for the quest not found!")

    return weapon


def _server_quest(interaction: discord.Interaction, name: str) -> quests.Quest:
    quest = quests.get_quest_on_server(must_exist(interaction.guild, "guild"), name)
    if quest is None:
        raise util.BattleBananaException(interaction.channel, quests.QUEST_NOT_FOUND)

    return quest


def _server_quest_pages(guild: discord.Guild) -> Pages:
    server_quests = list(quests.get_server_quest_list(guild).values())
    server_quests.sort(key=lambda server_quest: server_quest.times_beaten, reverse=True)

    return Pages(
        partial(_server_quests_page, guild, server_quests), page_count(len(server_quests), misc.PAGINATOR_PAGE_SIZE)
    )


def _server_quests_page(guild: discord.Guild, server_quests: list[quests.Quest], page_index: int) -> Page:
    return Page(
        embed=_server_quest_fields(
            server_quests,
            page_index,
            title=emojis.QUEST + " Quests on " + util.ultra_escape_string(guild.name),
            footer_more=MORE_ON_THE_NEXT_PAGE,
            empty_list="There are no quests on this guild!\nHow sad.",
            guild=guild,
        )
    )


@misc.paginator
def _server_quest_fields(quests_embed: discord.Embed, quest: quests.Quest, **extras):
    quests_embed.add_field(
        name=quest.name_clean,
        value=f"Completed {quest.times_beaten} {util.s_suffix("time", quest.times_beaten)}\n"
        + f"Active channel: {quest.get_channel_mention(extras["guild"])}",
    )


def _quest_info_embed(guild: discord.Guild, quest: quests.Quest) -> discord.Embed:
    quest_info_embed = discord.Embed(
        type="rich",
        color=gconf.DUE_COLOUR,
        title=f"Quest information for the {quest.name_clean}",
        description=f"You can edit these values with /quest edit name:{quest.name_clean.lower()}",
    )
    base_stats = tuple(
        util.format_number(base_value, full_precision=True)
        for base_value in (*quest.base_values(), quest.spawn_chance * PERCENT)
    )
    quest_info_embed.add_field(
        name="Base stats",
        value=(
            f"{emojis.ATK} **ATK** - %s \n"
            + f"{emojis.STRG} **STRG** - %s\n"
            + f"{emojis.ACCY} **ACCY** - %s\n"
            + f"{emojis.HP} **HP** - %s\n"
            + f"{emojis.QUEST} **Spawn %%** - %s\n"
        )
        % base_stats,
    )
    quest_weapon = weapons.get_weapon_from_id(must_exist(quest.w_id, "quest weapon"))
    quest_info_embed.add_field(
        name="Other attributes",
        value=(
            f"{emojis.QUESTINFO} **Image** - [Click to view]({util.ultra_escape_string(quest.image_url)})\n"
            + f':speech_left: **Task message** - "{util.ultra_escape_string(quest.task)}"\n'
            + f"{emojis.WPN} **Weapon** - {quest_weapon}\n"
            + f"{emojis.CHANNEL} **Channel** - {quest.get_channel_mention(guild)}\n"
        ),
        inline=False,
    )
    quest_info_embed.set_thumbnail(url=quest.image_url)

    return quest_info_embed


@dataclass(frozen=True)
class QuestEditRequest:
    """A /quest edit command waiting for its form: the quest it names and the changes given as options."""

    quest_name: str
    option_changes: dict[str, str]

    async def apply(self, submission: discord.Interaction, stat_changes: dict[str, str]):
        quest = _server_quest(submission, self.quest_name)
        changes = {**stat_changes, **self.option_changes}
        if len(changes) == 0:
            await submission.response.send_message(NO_QUEST_CHANGES, ephemeral=True)

            return

        results = {
            changed_property: _edit_result(QUEST_EDITS[changed_property], quest, value)
            for changed_property, value in changes.items()
        }
        heading = f"{emojis.QUEST} **{quest.name_clean}** updates!\n"

        await finish_edit(submission, Edit(quest, heading, results, changes.get(IMAGE_PROPERTY)))


def _edit_result(apply_edit: Callable[[quests.Quest, str], object], quest: quests.Quest, value: str) -> object:
    try:
        return apply_edit(quest, value)
    except RejectedValue as rejection:
        return str(rejection)


def _number(text: str) -> float:
    number = commandtypes.parse_float(text)
    if number is False:
        raise RejectedValue(NOT_A_NUMBER)

    return number


def _base_stat(text: str) -> float:
    base_stat = _number(text)
    if base_stat < MIN_BASE_STAT:
        raise RejectedValue(f"Must be at least {MIN_BASE_STAT}!")

    return base_stat


def _set_attack(quest: quests.Quest, text: str) -> float:
    quest.base_attack = _base_stat(text)

    return quest.base_attack


def _set_strength(quest: quests.Quest, text: str) -> float:
    quest.base_strg = _base_stat(text)

    return quest.base_strg


def _set_accuracy(quest: quests.Quest, text: str) -> float:
    quest.base_accy = _base_stat(text)

    return quest.base_accy


def _set_hp(quest: quests.Quest, text: str) -> float:
    base_hp = _number(text)
    if base_hp < MIN_BASE_HP:
        raise RejectedValue(f"Must be at least {MIN_BASE_HP}!")

    quest.base_hp = base_hp

    return base_hp


def _set_spawn_chance(quest: quests.Quest, text: str) -> float:
    spawn_chance = _number(text.rstrip("%"))
    if not MIN_SPAWN_CHANCE <= spawn_chance <= MAX_SPAWN_CHANCE:
        raise RejectedValue(f"Must be {MIN_SPAWN_CHANCE}-{MAX_SPAWN_CHANCE}%!")

    quest.spawn_chance = spawn_chance / PERCENT

    return spawn_chance


def _set_weapon(quest: quests.Quest, weapon_name: str) -> weapons.Weapon:
    weapon = weapons.get_weapon_for_server(quest.server_id, weapon_name)
    if weapon is None:
        raise RejectedValue("Weapon not found!")

    quest.w_id = weapon.w_id

    return weapon


def _set_image(quest: quests.Quest, image_url: str) -> str:
    quest.image_url = image_url

    return util.ultra_escape_string(image_url)


def _set_task(quest: quests.Quest, task: str) -> str:
    quest.task = task

    return f'"{util.ultra_escape_string(task)}"'


def _set_channels(quest: quests.Quest, channels: str) -> str:
    if channels.upper() in EVERY_CHANNEL_OR_NONE:
        quest.channel = channels.upper()

        return channels.title()

    quest_channels = []
    channel_list = ""

    for mention in channels.replace(",", " ").split():
        channel_id = mention.replace("<#", "").replace(">", "")
        channel = util.get_channel(channel_id)
        if channel is None:
            channel_list += f"\n\t{mention} Channel not found!"
        else:
            quest_channels.append(channel_id)
            channel_list += f"\n\t{channel.mention}"

    if quest_channels:
        quest.channel = quest_channels

    return channel_list


QUEST_EDITS: dict[str, Callable[[quests.Quest, str], object]] = {
    ATTACK_PROPERTY: _set_attack,
    STRENGTH_PROPERTY: _set_strength,
    ACCURACY_PROPERTY: _set_accuracy,
    HP_PROPERTY: _set_hp,
    SPAWN_PROPERTY: _set_spawn_chance,
    WEAPON_PROPERTY: _set_weapon,
    IMAGE_PROPERTY: _set_image,
    TASK_PROPERTY: _set_task,
    CHANNEL_PROPERTY: _set_channels,
}


async def setup(bot: commands.Bot):
    await bot.add_cog(Quest())
