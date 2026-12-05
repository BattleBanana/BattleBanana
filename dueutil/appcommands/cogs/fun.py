import time
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any
from unittest.mock import AsyncMock, patch

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import dbconn, llm, util
from dueutil.appcommands import checks
from dueutil.appcommands.context import author_player, context, must_exist, server_prefix
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.game import awards, emojis, players
from dueutil.game.helpers import imagehelper, misc
from dueutil.permissions import Permission

BENCHMARK_COOLDOWN = 5
BENCHMARKED_TEXT_COMMANDS = ("topdog show", "botstats", "help")
UNDER_A_MILLISECOND = "<1 ms"
MILLISECONDS_PER_SECOND = 1000
EMBED_DESCRIPTION_LIMIT = 4096
GIFTS_FOR_KING_AWARD = 100
PERCENT = 100
PANDEMIC_LEVEL_STEP = 33
WORST_PANDEMIC_LEVEL = 2
PANDEMIC_HEALTH = {0: ":heart: - Healthy", 1: ":yellow_heart: - Worrisome", 2: ":black_heart: - Doomed"}
PANDEMIC_THUMBNAILS = {
    0: "https://i.imgur.com/NENJMOP.jpg",
    1: "https://i.imgur.com/we6XgpG.gif",
    2: "https://i.imgur.com/EJVYJ9C.gif",
}

BENFONT_GIF = "assets/images/nod.gif"
BENFONT_OFF = "Your font is back to normal."
GLITTER_FETCH_FAILED = ":cry: Could not fetch glitter text! Please try again later."
AI_WARMING_UP = ":hourglass: BattleBanana AI is still warming up. Please try again in a moment!"
AI_UNAVAILABLE = ":x: BattleBanana AI is unavailable right now. Try again later!"
AI_DISCLAIMER = (
    "AI responses may not always be accurate. If in doubt, join our support server: https://discord.gg/P7DBDEC"
)


class Fun(commands.Cog):
    """The slash commands for fun: glitter, eyes, gifts and BattleBanana's AI."""

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @app_commands.command(extras={checks.LEGACY_EXTRA: "glitter"})
    @app_commands.guild_only()
    @app_commands.describe(text="The text to cover in glitter.")
    async def glitter(
        self, interaction: discord.Interaction, text: app_commands.Range[str, 1, misc.GLITTER_TEXT_MAX_LENGTH]
    ):
        """
        Creates a glitter text gif!

        /glitter (text)

        Text can be at most 40 characters.

        (Glitter text from https://www.gigaglitters.com/)
        """

        ctx = await context(interaction)
        checks.persist_cooldown(interaction)
        await ctx.defer()
        author_player(ctx).misc_stats["art_created"] += 1

        try:
            gif_text = await misc.get_glitter_text(text)
        except misc.GlitterTextError as error:
            util.logger.error("glitter command failed for text %r: %s", text, error, exc_info=error)
            await util.reply(ctx, GLITTER_FETCH_FAILED)

            return

        await util.reply(
            ctx, ":sparkles: Your glitter text!", file=discord.File(fp=gif_text, filename="glittertext.gif")
        )

    @checks.requires(Permission.PLAYER)
    @checks.image_cooldown
    @app_commands.command(extras={checks.LEGACY_EXTRA: "eyes"})
    @app_commands.guild_only()
    @app_commands.describe(modifiers="How the eyes look, such as: snek evil top left. Leave it empty for random eyes.")
    async def eyes(self, interaction: discord.Interaction, modifiers: str = ""):
        """
        Draws a pair of googly eyes.

        /eyes (modifiers)

        __Modifiers:__
            snek - Snek eyes (slits)
            ogre - Ogre colours
            evil - Red eyes
            gay  - Pink stuff
            high - Large pupils + red eyes
            emoji - emoji size + no border
            small - Small size (larger than emoji)
            left - Eyes look left
            right - Eyes look right
            top - Eyes look to the top
            bottom - Eyes look to the bottom
            derp - Random pupil positions
            bottom left - Eyes look bottom left
            bottom right - Eyes look bottom right
            top right - Eyes look top right
            top left - Eyes look top left
            no modifiers - Procedurally generated eyes!!!111
        """

        ctx = await context(interaction)
        checks.persist_cooldown(interaction)
        await ctx.defer()
        author_player(ctx).misc_stats["art_created"] += 1

        await imagehelper.googly_eyes(ctx, modifiers)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "givepotato"})
    @app_commands.guild_only()
    @app_commands.describe(receiver="The player who gets the potato.")
    async def potato(self, interaction: discord.Interaction, receiver: PlayerArg):
        """
        Who doesn't like potatoes?

        /potato @player
        """

        ctx = await context(interaction)
        sender = author_player(ctx)

        await _give_emoji(ctx, receiver, "🥔")
        sender.misc_stats["potatoes_given"] += 1
        receiver.misc_stats["potatoes"] += 1

        await awards.give_award(ctx.channel, sender, "Potato", ":potato: Bringer Of Potatoes :potato:")

        if sender.misc_stats["potatoes_given"] >= GIFTS_FOR_KING_AWARD and "KingTat" not in sender.awards:
            await awards.give_award(
                ctx.channel, sender, "KingTat", ":crown: :potato: **Potato King!** :potato: :crown:"
            )

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "giveemoji"})
    @app_commands.guild_only()
    @app_commands.describe(receiver="The player who gets the emoji.", emoji="The emoji to give.")
    async def emoji(self, interaction: discord.Interaction, receiver: PlayerArg, emoji: str):
        """
        Give a friend an emoji.

        /emoji @player emoji

        Why? Who knows.
        I'm sure you can have loads of game with the :cancer: emoji though!
        Also see ``/potato``
        """

        ctx = await context(interaction)
        sender = author_player(ctx)

        await _give_emoji(ctx, receiver, emoji)
        sender.misc_stats["emojis_given"] += 1
        receiver.misc_stats["emojis"] += 1

        await awards.give_award(ctx.channel, sender, "Emoji", ":fire: __Breakdown Of Society__ :city_dusk:")

        if emoji == "🍆":
            await awards.give_award(ctx.channel, sender, "Sauce", "*Saucy*")

        if sender.misc_stats["emojis_given"] >= GIFTS_FOR_KING_AWARD and "EmojiKing" not in sender.awards:
            await awards.give_award(
                ctx.channel, sender, "EmojiKing", ":biohazard: **__WIPEOUT HUMANITY__** :radioactive:"
            )

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "pandemic"})
    @app_commands.guild_only()
    async def pandemic(self, interaction: discord.Interaction):
        """
        Tracked the passed BattleBanana pandemic.

        /pandemic
        """

        ctx = await context(interaction)

        virus_stats = awards.get_award_stat("Duerus")
        if virus_stats is None or virus_stats["times_given"] == 0:
            await util.reply(ctx, "All looks good now though a pandemic could break out any day.")

            return

        await util.reply(ctx, embed=_pandemic_embed(virus_stats["times_given"]))

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "minecraft"})
    @app_commands.guild_only()
    async def minecraft(self, interaction: discord.Interaction):
        """
        Give you the official BattleBanana minecraft server

        /minecraft
        """

        ctx = await context(interaction)
        embed = discord.Embed(title="BananaCraft", type="rich", color=gconf.DUE_COLOUR)
        embed.add_field(name="Minecraft version:", value="1.21")
        embed.add_field(name="Server address:", value="play.battlebanana.xyz")

        await util.reply(ctx, f"{emojis.QUESTER} Official BananaCraft server!", embed=embed)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "benfont"})
    @app_commands.guild_only()
    async def benfont(self, interaction: discord.Interaction):
        """
        Shhhhh...

        /benfont
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        player.benfont = not player.benfont
        player.save()

        if not player.benfont:
            await ctx.send(BENFONT_OFF, ephemeral=True)

            return

        await util.reply(ctx, file=discord.File(BENFONT_GIF))
        await awards.give_award(ctx.channel, player, "BenFont", "ONE TRUE *type* FONT")

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(BENCHMARK_COOLDOWN, "Please wait to benchmark the bot again **[COOLDOWN]**!", save=True)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "benchmark"})
    @app_commands.guild_only()
    async def benchmark(self, interaction: discord.Interaction):
        """
        Runs a few commands to test time taken to do stuff, and outputs results in a nice pretty embed.

        /benchmark
        """

        ctx = await context(interaction)
        message = await util.reply(ctx, "Results coming within a few seconds!")
        player = interaction.extras[checks.PLAYER_EXTRA]
        image_renders = (
            partial(imagehelper.stats_screen, ctx, player=player),
            partial(imagehelper.quests_screen, ctx, player=player, page=0),
            partial(imagehelper.battle_screen, ctx, player_one=player, player_two=player),
        )

        with (
            patch("dueutil.game.helpers.imagehelper.send_image", new_callable=AsyncMock),
            patch("dueutil.util.say", new_callable=AsyncMock),
            patch("dueutil.util.reply", new_callable=AsyncMock),
        ):
            begin = time.time()
            image_times = [await _time_taken(render) for render in image_renders]
            text_times = [
                await _time_taken(partial(_run_slash_command, ctx, name)) or UNDER_A_MILLISECOND
                for name in BENCHMARKED_TEXT_COMMANDS
            ]

        results = discord.Embed(title="Ping Stats!", type="rich", color=gconf.DUE_COLOUR)
        results.add_field(name="Total Time Taken for Every Command:", value=f"**{_elapsed_since(begin)}**")
        results.add_field(
            name="Pings by Image Command:",
            value=f"Info: **{image_times[0]}**\nQuest list: **{image_times[1]}**\nBattle: **{image_times[2]}**",
        )
        results.add_field(
            name="Pings by Text Command:",
            value=f"Topdog: **{text_times[0]}**\nBotstats: **{text_times[1]}**\nHelp: **{text_times[2]}**",
        )
        api_ping = round(util.clients[0].latency * MILLISECONDS_PER_SECOND, 2)
        results.add_field(name="Discord API Ping:", value=f"**{api_ping}ms**")
        results.set_footer(text="Times don't include the time spent while sending the image/text to Discord!")

        await message.edit(content=None, embed=results)

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "chat"})
    @app_commands.guild_only()
    @app_commands.describe(question="What you want to know about BattleBanana.")
    async def chat(self, interaction: discord.Interaction, question: str):
        """
        Ask BattleBanana's AI a question about the bot and its commands.

        /chat (question)
        """

        ctx = await context(interaction)
        await ctx.defer()

        response = await llm.query(question, server_prefix(ctx.guild))
        if response is llm.WARMING_UP:
            await util.reply(ctx, AI_WARMING_UP)

            return

        if not isinstance(response, str) or response.strip() == "":
            await util.reply(ctx, AI_UNAVAILABLE)

            return

        answers = _chat_embeds(response)
        await util.reply(ctx, embed=answers[0])

        for answer in answers[1:]:
            await ctx.send(embed=answer)


async def _give_emoji(ctx: commands.Context, receiver: players.Player, emoji: str):
    sender = author_player(ctx)

    if not util.char_is_emoji(emoji) and not util.is_server_emoji(ctx.guild, emoji):
        raise util.BattleBananaException(ctx.channel, "You can only send emoji!")

    if sender.id == receiver.id:
        raise util.BattleBananaException(ctx.channel, "You can't send a " + emoji + " to yourself!")

    await util.reply(ctx, "**" + receiver.name_clean + "** " + emoji + " :heart: **" + sender.name_clean + "**")


def _pandemic_embed(total_infected: int) -> discord.Embed:
    total_players = dbconn.get_collection_for_object(players.Player).estimated_document_count()
    total_uninfected = total_players - total_infected
    percent_infected = (total_infected / total_players) * PERCENT
    pandemic_level = min(int(percent_infected // PANDEMIC_LEVEL_STEP), WORST_PANDEMIC_LEVEL)

    pandemic_embed = discord.Embed(
        title=":biohazard: BattleBanana Pandemic :biohazard:", type="rich", color=gconf.DUE_COLOUR
    )
    pandemic_embed.set_thumbnail(url=PANDEMIC_THUMBNAILS[pandemic_level])
    pandemic_embed.description = "Monitoring the spread of the __loser__ pandemic."
    pandemic_embed.add_field(
        name="Pandemic stats",
        value=(
            f"Out of a total of **{total_players}** players:\n"
            + f":biohazard: **{total_infected}** {"are" if total_infected > 1 else "is"} infected.\n"
            + f":pill: **{total_uninfected}** {"are" if total_uninfected > 1 else "is"} uninfected.\n\n"
            + f"This means **{percent_infected:.2g}**% of all players are infected!"
        ),
    )
    pandemic_embed.add_field(name="Health level", value=PANDEMIC_HEALTH[pandemic_level])

    return pandemic_embed


async def _time_taken(run: Callable[[], Awaitable[Any]]) -> str:
    start = time.time()
    await run()

    return _elapsed_since(start)


def _elapsed_since(start: float) -> str:
    return util.display_time(int((time.time() - start) * MILLISECONDS_PER_SECOND), milliseconds=True)


async def _run_slash_command(ctx: commands.Context, qualified_name: str):
    root_name, *subcommand_names = qualified_name.split()
    command = ctx.bot.tree.get_command(root_name)

    for subcommand_name in subcommand_names:
        command = must_exist(command, f"/{qualified_name} command").get_command(subcommand_name)

    if not isinstance(command, app_commands.Command):
        raise LookupError(f"/{qualified_name} is not a slash command")

    cog = must_exist(command.binding, f"/{qualified_name} cog")

    await command.callback(cog, must_exist(ctx.interaction, "interaction"))


def _chat_embeds(response: str) -> list[discord.Embed]:
    chunks = _embed_sized_chunks(response)
    answers = []

    for index, chunk in enumerate(chunks):
        title = f"BattleBanana AI ({index + 1}/{len(chunks)})" if len(chunks) > 1 else "BattleBanana AI"
        answer = discord.Embed(title=title, description=chunk, color=gconf.DUE_COLOUR)
        answer.set_footer(text=AI_DISCLAIMER)
        answers.append(answer)

    return answers


def _embed_sized_chunks(text: str) -> list[str]:
    chunks = []

    remaining = text.strip()
    while len(remaining) > EMBED_DESCRIPTION_LIMIT:
        split_at = _split_position(remaining)
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()

    if remaining:
        chunks.append(remaining)

    return chunks


def _split_position(text: str) -> int:
    split_at = text.rfind("\n", 0, EMBED_DESCRIPTION_LIMIT)
    if split_at < EMBED_DESCRIPTION_LIMIT // 2:
        split_at = text.rfind(" ", 0, EMBED_DESCRIPTION_LIMIT)

    if split_at <= 0:
        return EMBED_DESCRIPTION_LIMIT

    return split_at


async def setup(bot: commands.Bot):
    await bot.add_cog(Fun())
