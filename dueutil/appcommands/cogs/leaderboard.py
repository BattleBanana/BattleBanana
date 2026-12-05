import math
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any

import discord
import repoze.timeago
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import dbconn, util
from dueutil.appcommands import checks
from dueutil.appcommands.context import author_player, context, must_be_stored, must_exist
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate, start_page_index
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.game import awards, battles, emojis, leaderboards, players
from dueutil.game.helpers import imagehelper
from dueutil.permissions import Permission

RANKS_PER_PAGE = 10
TOPDOGS_PER_PAGE = 10
LEVEL_RANKS = "levels"
TOP_DOG_AWARD = "TopDog"
MEDALS = {0: "     :first_place:", 1: "     :second_place:", 2: "     :third_place:"}

TOPDOG_NOT_FOUND = "Sorry there was an error trying to find the topdog!"


@dataclass(frozen=True)
class Board:
    """
    A leaderboard. name is its /leaderboard subcommand, and rank_label what a rank message calls it.

    player_ids are its players from the first rank.
    """

    name: str
    rank_label: str
    title: str
    player_ids: list[int]


class Leaderboard(commands.Cog):
    """The slash commands about the leaderboards and the top dog."""

    leaderboard = app_commands.Group(
        name="leaderboard", description="The leaderboards of BattleBanana.", guild_only=True
    )
    topdog = app_commands.Group(name="topdog", description="The top dog of BattleBanana.", guild_only=True)

    @checks.requires(Permission.PLAYER)
    @leaderboard.command(extras={checks.LEGACY_EXTRA: "leaderboard"})
    @app_commands.describe(page="The page to start on.")
    async def local(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        The leaderboard of this server!

        /leaderboard local (page)

        The leaderboard updated every hour*.

        *May be longer.
        """

        ctx = await context(interaction)
        await ctx.defer()

        guild = must_exist(ctx.guild, "guild")
        if not guild.chunked:
            await guild.chunk()

        await _show_board(ctx, _local_board(guild), page)

    @checks.requires(Permission.PLAYER)
    @checks.also_replaces("leaderboard")
    @leaderboard.command(name="global", extras={checks.LEGACY_EXTRA: "globalranks"})
    @app_commands.describe(page="The page to start on.")
    async def global_ranks(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        The global leaderboard of BattleBanana!

        /leaderboard global (page)

        The leaderboard updated every hour*.

        *May be longer.
        """

        ctx = await context(interaction)
        await ctx.defer()

        await _show_board(ctx, _global_board(), page)

    @checks.requires(Permission.PLAYER)
    @checks.also_replaces("myrank")
    @leaderboard.command(extras={checks.LEGACY_EXTRA: "rank"})
    @app_commands.describe(player="The player to look for. Leave it empty to look for yourself.")
    async def rank(self, interaction: discord.Interaction, player: PlayerArg | None = None):
        """
        Tells you where you or a player are on the leaderboard of this server.

        /leaderboard rank (player)
        """

        ctx = await context(interaction)
        await ctx.defer()
        board = _local_board(must_exist(ctx.guild, "guild"))

        await util.reply(ctx, _rank_message(ctx, _chosen_player(ctx, player), board))

    @checks.requires(Permission.PLAYER)
    @checks.also_replaces("rank", "myrank")
    @leaderboard.command(extras={checks.LEGACY_EXTRA: "globalrank"})
    @app_commands.describe(player="The player to look for. Leave it empty to look for yourself.")
    async def globalrank(self, interaction: discord.Interaction, player: PlayerArg | None = None):
        """
        Finds your or another player's global rank.

        /leaderboard globalrank (player)
        """

        ctx = await context(interaction)
        await ctx.defer()

        await util.reply(ctx, _rank_message(ctx, _chosen_player(ctx, player), _global_board()))

    @checks.requires(Permission.PLAYER)
    @topdog.command(extras={checks.LEGACY_EXTRA: "topdog"})
    async def show(self, interaction: discord.Interaction):
        """
        View the "top dog"

        /topdog show
        """

        ctx = await context(interaction)
        top_dog_stats = _top_dog_stats()
        if top_dog_stats is None:
            await util.reply(ctx, "There is not a top dog yet!")

            return

        top_dog = must_be_stored(players.find_player(_top_dog_id(top_dog_stats)), "top dog")
        await util.reply(
            ctx,
            f":dog: The current top dog is **{top_dog}** ({top_dog.id})!\n"
            + f"They are the **{util.int_to_ordinal(top_dog_stats["times_given"])}** to earn the rank of top dog!",
        )

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @topdog.command(extras={checks.LEGACY_EXTRA: "battletopdog"})
    async def battle(self, interaction: discord.Interaction):
        """
        Battle the "top dog"

        /topdog battle
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        top_dog = _top_dog(ctx)
        if top_dog == player:
            raise util.BattleBananaException(ctx.channel, "Don't beat yourself up!")

        checks.persist_cooldown(interaction)
        await ctx.defer()

        battle_log = battles.get_battle_log(player_one=player, player_two=top_dog)
        await imagehelper.battle_screen(ctx, player, top_dog)
        await util.reply(ctx, embed=battle_log.embed)

        if battle_log.winner is None:
            await awards.give_award(ctx.channel, player, "InconceivableBattle")
            await awards.give_award(ctx.channel, top_dog, "InconceivableBattle")

        await battles.give_awards_for_battle(ctx.channel, battle_log)

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @topdog.command(extras={checks.LEGACY_EXTRA: "viewtopdog"})
    async def view(self, interaction: discord.Interaction):
        """
        See the info page of the "top dog"

        /topdog view
        """

        ctx = await context(interaction)
        top_dog = _top_dog(ctx)
        checks.persist_cooldown(interaction)
        await ctx.defer()

        await imagehelper.stats_screen(ctx, top_dog)

    @checks.requires(Permission.PLAYER)
    @topdog.command(extras={checks.LEGACY_EXTRA: "topdoghistory"})
    @app_commands.describe(page="The page to start on.")
    async def history(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        Display the current and the previous topdogs

        /topdog history (page)
        """

        ctx = await context(interaction)
        past_top_dog_count = dbconn.conn().get_collection("Topdogs").estimated_document_count()
        history_pages = Pages(_top_dog_history_page, page_count(past_top_dog_count, TOPDOGS_PER_PAGE))

        await paginate(ctx, history_pages, start_page_index(ctx, history_pages, page))


def _local_board(guild: discord.Guild) -> Board:
    return Board(
        "local",
        "leaderboard",
        f"BattleBanana Leaderboard on {util.ultra_escape_string(guild.name)}",
        leaderboards.get_local_leaderboard(guild, LEVEL_RANKS),
    )


def _global_board() -> Board:
    return Board(
        "global",
        "global leaderboard",
        "BattleBanana Global Leaderboard",
        leaderboards.get_leaderboard(LEVEL_RANKS),
    )


async def _show_board(ctx: commands.Context, board: Board, page: int):
    if len(board.player_ids) == 0:
        await util.reply(ctx, f"The {board.name} leaderboard has yet to be calculated!\nCheck again soon!")

        return

    board_pages = Pages(
        partial(_board_page, must_exist(ctx.guild, "guild"), board), page_count(len(board.player_ids), RANKS_PER_PAGE)
    )

    await paginate(ctx, board_pages, start_page_index(ctx, board_pages, page))


def _board_page(guild: discord.Guild, board: Board, page_index: int) -> Page:
    page_title = f": Page {page_index + 1}" if page_index > 0 else ""
    board_embed = discord.Embed(
        title=f"{emojis.QUESTER} {board.title}{page_title}", type="rich", color=gconf.DUE_COLOUR
    )

    first_index = page_index * RANKS_PER_PAGE
    next_page_index = min(first_index + RANKS_PER_PAGE, len(board.player_ids))
    for index in range(first_index, next_page_index):
        _add_rank_field(board_embed, guild, index, board.player_ids[index])

    remaining_players = len(board.player_ids) - next_page_index
    if remaining_players > 0:
        board_embed.add_field(
            name=f"+{remaining_players} more!", value="Press **Next** for the next page!", inline=False
        )

    last_updated = datetime.fromtimestamp(leaderboards.last_leaderboard_update)
    board_embed.set_footer(text="Leaderboard calculated " + repoze.timeago.get_elapsed(last_updated))

    return Page(embed=board_embed)


def _add_rank_field(board_embed: discord.Embed, guild: discord.Guild, index: int, player_id: int):
    player = must_be_stored(players.find_player(player_id), "ranked player")
    user_info = guild.get_member(player.id)
    if user_info is None:
        user_info = player.id

    board_embed.add_field(
        name=f"#{index + 1}{MEDALS.get(index, "")}",
        value=(
            f"[{player.name_clean} **``Level {player.level}, Prestige {player.prestige_level}``**]"
            + f"(https://battlebanana.xyz/player/id/{player.id}) "
            + f"({util.ultra_escape_string(str(user_info))}) | **Total EXP** {player.total_exp}"
        ),
        inline=False,
    )


def _chosen_player(ctx: commands.Context, player: players.Player | None) -> players.Player:
    if player is None:
        return author_player(ctx)

    return player


def _rank_message(ctx: commands.Context, player: players.Player, board: Board) -> str:
    is_author = ctx.author.id == player.id
    player_name = f"**{player.name_clean}**"

    if player.id not in board.player_ids:
        missing_player = "you" if is_author else player_name
        wait_advice = "You'll need to wait till it next updates!" if is_author else ""

        return f":confounded: I can't find {missing_player} on the {board.rank_label}!?\n{wait_advice}"

    position = board.player_ids.index(player.id) + 1
    page = math.ceil(position / RANKS_PER_PAGE)
    page_option = f" page:{page}" if page > 1 else ""

    return (
        f":sparkles: {"You're" if is_author else player_name + " is"} **{util.int_to_ordinal(position)}** "
        + f"on the {board.rank_label}!\n"
        + f"That's on page {page} (``/leaderboard {board.name}{page_option}``)!"
    )


def _top_dog_stats() -> dict[str, Any] | None:
    """Gives the stats of the top dog award, or None while nobody is top dog."""
    award_stats = awards.get_award_stat(TOP_DOG_AWARD)
    if award_stats is None or "top_dog" not in award_stats:
        return None

    return award_stats


def _top_dog_id(top_dog_stats: dict[str, Any]) -> int:
    return int(top_dog_stats["top_dog"])


def _top_dog(ctx: commands.Context) -> players.Player:
    top_dog_stats = _top_dog_stats()
    if top_dog_stats is None:
        raise util.BattleBananaException(ctx.channel, TOPDOG_NOT_FOUND)

    top_dog = players.find_player(_top_dog_id(top_dog_stats))
    if top_dog is None:
        raise util.BattleBananaException(ctx.channel, TOPDOG_NOT_FOUND)

    return top_dog


def _top_dog_history_page(page_index: int) -> Page:
    past_top_dogs = (
        dbconn.conn()["Topdogs"]
        .find({}, {"_id": 0})
        .sort("date", -1)
        .skip(TOPDOGS_PER_PAGE * page_index)
        .limit(TOPDOGS_PER_PAGE)
    )
    history = "".join(_history_line(past_top_dog) for past_top_dog in past_top_dogs)

    history_embed = discord.Embed(title="Topdog History", type="rich", color=gconf.DUE_COLOUR)
    history_embed.set_footer(text="Times are displayed according to your timezone.")
    history_embed.add_field(name="Current topdog:", value=_current_top_dog_name())
    history_embed.add_field(name="Previous topdogs:", value=history or "No previous topdogs", inline=False)

    return Page(embed=history_embed)


def _current_top_dog_name() -> str:
    top_dog_stats = _top_dog_stats()
    if top_dog_stats is None:
        return ":bangbang: Failed to parse current topdog"

    return must_be_stored(players.find_player(_top_dog_id(top_dog_stats)), "top dog").name


def _history_line(past_top_dog: dict[str, Any]) -> str:
    player = players.find_player(past_top_dog["user_id"])
    if player is None:
        return ""

    date: datetime = past_top_dog["date"]
    timestamp = round(date.timestamp())

    if util.is_today(date):
        return f"- **{player.name}**, today until <t:{timestamp}:t>\n"

    if util.is_yesterday(date):
        return f"- **{player.name}**, yesterday until <t:{timestamp}:t>\n"

    return f"- **{player.name}**, at <t:{timestamp}:D>\n"


async def setup(bot: commands.Bot):
    await bot.add_cog(Leaderboard())
