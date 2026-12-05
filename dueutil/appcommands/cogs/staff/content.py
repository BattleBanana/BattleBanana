import json
import os
import re
from typing import TextIO

import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image

from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.cogs.staff import groups
from dueutil.appcommands.context import author_player, context, must_exist
from dueutil.appcommands.transformers.amount import Amount
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.game import awards, customizations, leaderboards, players, quests
from dueutil.game.helpers import imagehelper
from dueutil.permissions import Permission

BACKGROUND_IMAGES_PATH = "assets/backgrounds/"
BACKGROUND_SIZE = (256, 299)
DEFAULT_BACKGROUND = "default"


class ContentCommands(commands.Cog):
    """The /staff content commands: backgrounds, test quests and the leaderboard."""

    @checks.requires(Permission.BANANA_MOD)
    @groups.content.command(extras={checks.LEGACY_EXTRA: "uploadbg"})
    @app_commands.describe(
        icon="An emoji available on this guild.",
        name="The name of the background.",
        description="The description shown in the shop.",
        url="The link to the image, which must be 256*299.",
        price="The price in the shop, such as 1000 or 10k.",
        submitter="The player who made the background.",
    )
    async def uploadbg(
        self,
        interaction: discord.Interaction,
        *,
        icon: str,
        name: str,
        description: str,
        url: str,
        price: Amount,
        submitter: PlayerArg | None = None,
    ):
        """
        Adds a background to the shop.

        /staff content uploadbg (icon) (name) (description) (url) (price) (@submitter)

        The submitter gets the Background Accepted award.

        NOTE: Make event/shitty backgrounds (xmas) etc **free** (so we can delete them)
        """

        ctx = await context(interaction)

        if not (util.char_is_emoji(icon) or util.is_server_emoji(ctx.guild, icon)):
            raise util.BattleBananaException(ctx.channel, "Icon must be emoji available on this guild!")

        background_name = _new_background_name(ctx, name)

        if price < 0:
            raise util.BattleBananaException(ctx.channel, "Cannot have a negative background price!")

        await ctx.defer()
        image = await _background_image(ctx, url)
        background_id = background_name.lower()
        image_name = background_id.replace(" ", "_") + ".png"

        uploaded_backgrounds = _load_uploaded_backgrounds(ctx)
        image.save(BACKGROUND_IMAGES_PATH + image_name)
        uploaded_backgrounds[background_id] = {
            "name": background_name,
            "icon": icon,
            "description": description,
            "image": image_name,
            "price": price,
        }
        _write_uploaded_backgrounds(uploaded_backgrounds)
        customizations.backgrounds.reload()

        await util.reply(ctx, f":white_check_mark: Background **{background_name}** has been uploaded!")
        await util.duelogger.info(f"**{author_player(ctx).name_clean}** added the background **{background_name}**")

        if submitter is not None:
            await awards.give_award(ctx.channel, submitter, "BgAccepted", "Background Accepted!")

    @checks.requires(Permission.BANANA_MOD)
    @groups.content.command(extras={checks.LEGACY_EXTRA: "testbg"})
    @app_commands.describe(url="The link to the image to test.")
    async def testbg(self, interaction: discord.Interaction, url: str):
        """
        Tests if a background is the correct dimensions.

        /staff content testbg (image url)
        """

        ctx = await context(interaction)
        await ctx.defer()

        image = await imagehelper.load_image_url(url)
        if image is None:
            raise util.BattleBananaException(ctx.channel, "Failed to load image!")

        if imagehelper.has_dimensions(image, BACKGROUND_SIZE):
            await util.reply(ctx, ":thumbsup: **That looks good to me!**\nP.s. I can't check for low quality images!")
        else:
            await util.reply(ctx, _wrong_dimensions_message(image))

    @checks.requires(Permission.BANANA_MOD)
    @groups.content.command(extras={checks.LEGACY_EXTRA: "deletebg"})
    @app_commands.describe(name="The name of the background to delete.")
    async def deletebg(self, interaction: discord.Interaction, name: str):
        """
        Deletes a background.

        /staff content deletebg (background name)

        DO NOT DO THIS UNLESS THE BACKGROUND IS FREE
        """

        ctx = await context(interaction)

        background_id = name.lower()
        if background_id not in customizations.backgrounds:
            raise util.BattleBananaException(ctx.channel, "Background not found!")

        if background_id == DEFAULT_BACKGROUND:
            raise util.BattleBananaException(ctx.channel, "Can't delete default background!")

        background = customizations.backgrounds[background_id]
        _remove_uploaded_background(ctx, background_id)
        os.remove(BACKGROUND_IMAGES_PATH + background["image"])
        customizations.backgrounds.reload()

        await util.reply(ctx, ":wastebasket: Background **" + background.name_clean + "** has been deleted!")
        await util.duelogger.info(
            f"**{author_player(ctx).name_clean}** deleted the background **{background.name_clean}**"
        )

    @checks.requires(Permission.BANANA_MOD)
    @groups.content.command(extras={checks.LEGACY_EXTRA: "spawnquest"})
    @app_commands.describe(
        name="A quest of this guild. Leave it empty for a random quest of this channel.",
        player="Who gets the quest. Leave it empty to get it yourself.",
        level="The level of the spawned quest.",
    )
    async def spawnquest(
        self,
        interaction: discord.Interaction,
        name: str | None = None,
        player: PlayerArg | None = None,
        level: app_commands.Range[int, 1] | None = None,
    ):
        """
        Spawns a quest. For TESTING only, please do not abuse this power.

        /staff content spawnquest (name) (@player) (level)
        """

        ctx = await context(interaction)
        quest = _quest_to_spawn(ctx, name)
        quester = author_player(ctx) if player is None else player
        try:
            active_quest = await _spawn_quest(quest, quester, level)
            await util.reply(
                ctx, ":cloud_lightning: Spawned **" + quest.name_clean + "** [Level " + str(active_quest.level) + "]"
            )
        except Exception as error:
            raise util.BattleBananaException(ctx.channel, "Failed to spawn quest!") from error

    @checks.requires(Permission.BANANA_MOD)
    @groups.content.command(extras={checks.LEGACY_EXTRA: "updateleaderboard"})
    async def updateleaderboard(self, interaction: discord.Interaction):
        """
        Updates the global leaderboard now.

        /staff content updateleaderboard
        """

        ctx = await context(interaction)
        leaderboards.last_leaderboard_update = 0
        await leaderboards.update_leaderboards(ctx)
        await util.reply(ctx, ":ferris_wheel: Updating leaderboard!")


def _new_background_name(ctx: commands.Context, name: str) -> str:
    if name != util.filter_string(name):
        raise util.BattleBananaException(ctx.channel, "Invalid background name!")

    background_name = re.sub(" +", " ", name)
    if background_name.lower() in customizations.backgrounds:
        raise util.BattleBananaException(ctx.channel, "That background name has already been used!")

    return background_name


async def _background_image(ctx: commands.Context, url: str) -> Image.Image:
    image = await imagehelper.load_image_url(url, raw=True)
    if image is None:
        raise util.BattleBananaException(ctx.channel, "Failed to load image!")

    if not imagehelper.has_dimensions(image, BACKGROUND_SIZE):
        raise util.BattleBananaException(ctx.channel, "Image must be ``256*299``!")

    return image


def _wrong_dimensions_message(image: Image.Image) -> str:
    width, height = image.size

    return (
        ":thumbsdown: **That does not meet the requirements!**\n"
        + "The tested image had the dimensions ``"
        + str(width)
        + "*"
        + str(height)
        + "``!\n"
        + "It should be ``256*299``!"
    )


def _load_uploaded_backgrounds(ctx: commands.Context) -> dict:
    try:
        with open(customizations.BACKGROUND_PATH, "r", encoding="utf-8") as backgrounds_file:
            return json.load(backgrounds_file)
    except (IOError, ValueError) as error:
        raise util.BattleBananaException(
            ctx.channel, f"The backgrounds file ``{customizations.BACKGROUND_PATH}`` is missing or invalid!"
        ) from error


def _write_uploaded_backgrounds(uploaded_backgrounds: dict):
    with open(customizations.BACKGROUND_PATH, "w", encoding="utf-8") as backgrounds_file:
        json.dump(uploaded_backgrounds, backgrounds_file, indent=4)


def _remove_uploaded_background(ctx: commands.Context, background_id: str):
    try:
        with open(customizations.BACKGROUND_PATH, "r+", encoding="utf-8") as backgrounds_file:
            _remove_background_entry(ctx, backgrounds_file, background_id)
    except IOError as io_error:
        raise util.BattleBananaException(
            ctx.channel, "Only uploaded backgrounds can be deleted and there are no uploaded backgrounds!"
        ) from io_error


def _remove_background_entry(ctx: commands.Context, backgrounds_file: TextIO, background_id: str):
    uploaded_backgrounds = json.load(backgrounds_file)
    if background_id not in uploaded_backgrounds:
        raise util.BattleBananaException(ctx.channel, "You cannot delete this background!")

    del uploaded_backgrounds[background_id]
    _rewrite(backgrounds_file, uploaded_backgrounds)


def _rewrite(backgrounds_file: TextIO, uploaded_backgrounds: dict):
    backgrounds_file.seek(0)
    backgrounds_file.truncate()
    json.dump(uploaded_backgrounds, backgrounds_file, indent=4)


def _quest_to_spawn(ctx: commands.Context, name: str | None) -> quests.Quest:
    if name is not None:
        return quests.get_quest_from_id(f"{must_exist(ctx.guild, "guild").id}/{name.lower()}")

    channel = ctx.channel
    if not isinstance(channel, discord.abc.GuildChannel) or not quests.has_quests(channel):
        raise util.BattleBananaException(ctx.channel, "Could not find a quest in this channel to spawn!")

    return must_exist(quests.get_random_quest_in_channel(channel), "quest in this channel")


async def _spawn_quest(quest: quests.Quest, quester: players.Player, level: int | None) -> quests.ActiveQuest:
    active_quest = await quests.ActiveQuest.create(quest.q_id, quester)

    if level is not None:
        await active_quest.set_level(level)

    quester.save()

    return active_quest
