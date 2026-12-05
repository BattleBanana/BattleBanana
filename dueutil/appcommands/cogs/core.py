import inspect
import os
import random
import secrets
import sys
import time
from datetime import datetime
from itertools import chain

import discord
import psutil
import repoze.timeago
from discord import app_commands
from discord.ext import commands

import dueutil.permissions
import generalconfig as gconf
from dueutil import dbconn, util
from dueutil.appcommands import checks
from dueutil.appcommands.context import channel_mute_level, context, must_exist
from dueutil.game import awards, emojis, game, players, quests, stats
from dueutil.game.helpers import imagehelper
from dueutil.game.stats import Stat
from dueutil.permissions import Permission

DAILY_AMOUNT = 50
DAILY_COOLDOWN = 86400
TRAIN_RANGE = (0.1, 0.3)
TRAIN_COOLDOWN = 21600
TRAIN_STAT_CAP = 100
WEEKLY_COOLDOWN = 604800
SUPPORT_SERVER_BONUS = 1.1
SUPPORT_SERVER_HINT = (
    "Did you know? You can get 10% more by joining the [support server](<https://battlebanana.xyz/support>)!"
)

HELP_LOGO = "https://cdn.discordapp.com/attachments/173443449863929856/275299953528537088/helo_458x458.jpg"
EVERYONE_PERMISSIONS = (Permission.PLAYER, Permission.DISCORD_USER)
OS_NAMES = {"linux": "Linux", "win32": "Windows", "darwin": "macOS"}
BYTES_PER_GB = 1024 * 1024 * 1024

NO_WEEKLY_QUEST = "There are no quests in this channel, so there is no weekly reward to collect here!"
WEEKLY_QUEST_WITHOUT_IMAGE = "Your weekly quest has been added to your quests!"


class Core(commands.Cog):
    """The general and daily-reward slash commands."""

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "permissions"})
    @app_commands.guild_only()
    async def permissions(self, interaction: discord.Interaction):
        """
        A check command for the permissions system.

        /permissions
        """

        ctx = await context(interaction)
        permissions_report = ""

        for permission in dueutil.permissions.permissions:
            permissions_report += (
                "``"
                + permission.value[1]
                + "`` → "
                + (":white_check_mark:" if dueutil.permissions.has_permission(ctx.author, permission) else ":no_entry:")
                + "\n"
            )

        await util.reply(ctx, permissions_report)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "ping"})
    @app_commands.guild_only()
    async def ping(self, interaction: discord.Interaction):
        """
        Pong! Gives you the response time.

        /ping
        """

        ctx = await context(interaction)
        message = await util.reply(ctx, ":ping_pong:")
        t1 = time.time()
        dbconn.db.command("ping")
        t2 = time.time()
        dbms = round((t2 - t1) * 1000)

        apims = round((message.created_at - interaction.created_at).total_seconds() * 1000)

        embed = discord.Embed(title=":ping_pong: Pong!", type="rich", colour=gconf.DUE_COLOUR)
        embed.add_field(name="Bot Latency:", value=f"`{apims}ms`")
        try:
            shard_index = util.get_shard_index(must_exist(ctx.guild, "guild").id)
            latency = round(util.clients[0].latencies[shard_index][1] * 1000)

            embed.add_field(name="API Latency:", value=f"`{latency}ms`")
        except OverflowError:
            embed.add_field(name="API Latency:", value="``NaN``")

        embed.add_field(name="Database Latency:", value=f"``{dbms}ms``", inline=False)
        await message.edit(embed=embed)

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "vote"})
    @app_commands.guild_only()
    async def vote(self, interaction: discord.Interaction):
        """
        Obtain up to ¤40'000 for voting

        /vote
        """

        ctx = await context(interaction)
        vote_embed = discord.Embed(title="Vote for your favorite Discord Bot", type="rich", colour=gconf.DUE_COLOUR)
        vote_embed.add_field(
            name="Vote:",
            value="[top.gg](https://top.gg/bot/464601463440801792/vote)\n"
            "[discordbotlist.com](https://discordbotlist.com/bots/battlebanana/upvote)\n"
            "[bots.ondiscord.xyz](https://bots.ondiscord.xyz/bots/464601463440801792)",
        )
        vote_embed.set_footer(text="You will receive your reward shortly after voting! (Up to 5 minutes)")

        await util.reply(ctx, embed=vote_embed)

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "help"})
    @app_commands.guild_only()
    @app_commands.describe(topic="A command name or a category")
    async def help(self, interaction: discord.Interaction, topic: str | None = None):
        """
        INCEPTION SOUND

        /help (command name or category)
        """

        ctx = await context(interaction)
        help_embed = discord.Embed(title="BattleBanana's Help", type="rich", color=gconf.DUE_COLOUR)

        if topic is None:
            _show_help_overview(help_embed, ctx)
        elif _names_only_a_category(ctx, topic.lower()):
            _show_category_help(help_embed, ctx, topic.lower())
        else:
            await _show_command_help(help_embed, ctx, topic.lower())

        await util.reply(ctx, embed=help_embed)

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "invite"})
    @app_commands.guild_only()
    async def invite(self, interaction: discord.Interaction):
        """
        Display BattleBanana invite link & Support guild.

        /invite
        """

        ctx = await context(interaction)
        invite_embed = discord.Embed(title="BattleBanana's invites", type="rich", color=gconf.DUE_COLOUR)
        invite_embed.description = "Here are 2 important links about me! :smiley:"
        invite_embed.add_field(name="Invite me:", value=f"[Here]({gconf.BOT_INVITE})", inline=True)
        invite_embed.add_field(name="Support server:", value="[Here](https://discord.gg/P7DBDEC)", inline=True)
        await util.reply(ctx, embed=invite_embed)

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "donate"})
    @app_commands.guild_only()
    async def donate(self, interaction: discord.Interaction):
        """
        This command shows where you can donate to BattleBanana.

        /donate

        All money received is used to pay BattleBanana's cost.
        """

        ctx = await context(interaction)
        donation_embed = discord.Embed(title="Donate", type="rich", color=gconf.DUE_COLOUR)
        donation_embed.add_field(name="Patreon", value="[Here](https://patreon.com/developeranonymous)", inline=True)

        await util.reply(ctx, embed=donation_embed)

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "botinfo"})
    @app_commands.guild_only()
    async def botinfo(self, interaction: discord.Interaction):
        """
        General information about BattleBanana.

        /botinfo
        """

        ctx = await context(interaction)
        info_embed = discord.Embed(title="BattleBanana's Information", type="rich", color=gconf.DUE_COLOUR)
        info_embed.description = (
            "BattleBanana is customizable bot to add fun commands, quests and battles to your guild."
        )
        info_embed.add_field(name="Owner", value="[DeveloperAnonymous#9830](https://battlebanana.xyz/)")
        info_embed.add_field(
            name="Framework",
            value=f"[discord.py {discord.__version__} :two_hearts:](https://discordpy.readthedocs.io/en/latest/)",
        )
        info_embed.add_field(name="Version", value=gconf.VERSION)
        info_embed.add_field(name="Invite BB!", value=gconf.BOT_INVITE, inline=False)
        info_embed.add_field(
            name="Support server", value="For help with the bot or a laugh join **https://discord.gg/P7DBDEC**!"
        )
        await util.reply(ctx, embed=info_embed)

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "botstats"})
    @app_commands.guild_only()
    async def botstats(self, interaction: discord.Interaction):
        """
        BattleBanana's stats since the dawn of time!

        /botstats
        """

        ctx = await context(interaction)
        game_stats = stats.get_stats()
        stats_embed = discord.Embed(title="BattleBanana's Statistics!", type="rich", color=gconf.DUE_COLOUR)

        guild = must_exist(ctx.guild, "guild")
        created_at = datetime.fromtimestamp(guild.me.created_at.timestamp())
        stats_embed.description = (
            "The numbers and stuff of BattleBanana right now!\nThe **worst** Discord bot since"
            + f" {created_at.strftime("%d/%m/%Y")}, {repoze.timeago.get_elapsed(created_at)}!"
        )

        stats_embed.add_field(name="General", value=_general_stats(game_stats))
        stats_embed.add_field(name="Game", value=_game_stats(game_stats), inline=False)
        stats_embed.add_field(name="Shard", value=_shard_stats(guild), inline=False)
        stats_embed.add_field(name="System infos", value=_system_stats(), inline=False)

        await util.reply(ctx, embed=stats_embed)

    @checks.requires(Permission.DISCORD_USER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "servers"})
    @app_commands.guild_only()
    async def servers(self, interaction: discord.Interaction):
        """
        Shows the number of servers BattleBanana is chillin on.

        /servers
        """

        ctx = await context(interaction)
        server_count = util.get_server_count()
        await util.reply(
            ctx,
            "BattleBanana is active on **" + str(server_count) + " guild" + ("s" if server_count != 1 else "") + "**",
        )

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(DAILY_COOLDOWN, "You can collect your daily reward again **[COOLDOWN]**!", save=True)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "daily"})
    @app_commands.guild_only()
    async def daily(self, interaction: discord.Interaction):
        """
        ¤50 * your level! Your daily pocket money!

        /daily

        You can use this command once every 24 hours!

        Joining the support server will give you 10% more! <https://battlebanana.xyz/support>
        """

        ctx = await context(interaction)
        await ctx.defer()
        player = interaction.extras[checks.PLAYER_EXTRA]
        responses = game.get_responses()

        balanced_amount = DAILY_AMOUNT * player.level * player.prestige_multiplicator()

        is_in_support_server = await _support_server_member(player)
        if is_in_support_server:
            balanced_amount = int(balanced_amount * SUPPORT_SERVER_BONUS)

        player.money += balanced_amount
        player.save()
        stats.increment_stat(stats.Stat.MONEY_GENERATED, balanced_amount, source="daily")

        response = secrets.choice(responses).format(user=f"**{player}**", daily=f"{util.format_money(balanced_amount)}")
        support_server_hint = "" if is_in_support_server else "-# " + SUPPORT_SERVER_HINT
        await util.reply(ctx, emojis.BBT + f" {response}\n{support_server_hint}")

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(
        TRAIN_COOLDOWN,
        "You've done all the training you can for now! You can train again **[COOLDOWN]**!",
        save=True,
    )
    @app_commands.command(extras={checks.LEGACY_EXTRA: "train"})
    @app_commands.guild_only()
    async def train(self, interaction: discord.Interaction):
        """
        Train to get a little exp to help you with quests.

        /train

        This will never give you much exp! But should help you out with quests early on!

        You can use this command once every 6 hours!
        """

        ctx = await context(interaction)
        await ctx.defer()
        player = interaction.extras[checks.PLAYER_EXTRA]
        maxstats = TRAIN_STAT_CAP * player.prestige_multiplicator()

        attack_increase = random.uniform(*TRAIN_RANGE) * player.level * player.prestige_multiplicator()
        strg_increase = random.uniform(*TRAIN_RANGE) * player.level * player.prestige_multiplicator()
        accy_increase = random.uniform(*TRAIN_RANGE) * player.level * player.prestige_multiplicator()

        is_in_support_server = await _support_server_member(player)
        if is_in_support_server:
            attack_increase *= SUPPORT_SERVER_BONUS
            strg_increase *= SUPPORT_SERVER_BONUS
            accy_increase *= SUPPORT_SERVER_BONUS

        player.progress(attack_increase, strg_increase, accy_increase, max_exp=maxstats, max_attr=maxstats)
        progress_message = players.STAT_GAIN_FORMAT % (attack_increase, strg_increase, accy_increase)

        train_embed = discord.Embed(
            title="You trained like a mad man!",
            description="After a hard moment, you feel stronger!",
            type="rich",
            color=gconf.DUE_COLOUR,
        )
        train_embed.add_field(name="Training result:", value=progress_message, inline=True)
        train_embed.set_footer(text="You feel exhausted and may train again in 6 hours!")

        if not is_in_support_server:
            train_embed.set_footer(text=SUPPORT_SERVER_HINT)

        await game.check_for_level_up(ctx, player)
        player.save()
        await util.reply(ctx, f"**{player}** training complete!\n", embed=train_embed)

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(WEEKLY_COOLDOWN, "You can collect your weekly reward again **[COOLDOWN]**!", save=True)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "weekly"})
    @app_commands.guild_only()
    async def weekly(self, interaction: discord.Interaction):
        """
        Your weekly free and easy to get quest!

        /weekly

        You can use this command once very 7 days!
        """

        ctx = await context(interaction)
        player = interaction.extras[checks.PLAYER_EXTRA]

        channel = ctx.channel
        if not isinstance(channel, discord.abc.GuildChannel) or not quests.has_quests(channel):
            checks.release_cooldown(interaction)
            await ctx.send(NO_WEEKLY_QUEST, ephemeral=True)

            return

        player.last_quest = time.time()
        quest = must_exist(quests.get_random_quest_in_channel(channel), "quest in this channel")
        new_quest = await quests.ActiveQuest.create(quest.q_id, player)
        stats.increment_stat(stats.Stat.QUESTS_GIVEN)

        if channel_mute_level(ctx.channel) >= 0:
            util.logger.info("Won't send weekly image - channel blocked.")
            await ctx.send(WEEKLY_QUEST_WITHOUT_IMAGE, ephemeral=True)

            return

        await ctx.defer()
        image = await imagehelper.new_quest(ctx, new_quest, player)

        quest_file = imagehelper.image_to_discord_file(image, "quest.png")

        embed = discord.Embed(
            title="Weekly Reward!", description="Here is your weekly reward!", type="rich", color=gconf.DUE_COLOUR
        )
        embed.set_image(url="attachment://quest.png")

        await util.reply(ctx, file=quest_file, embed=embed)


def _categories(ctx: commands.Context) -> list[str]:
    return [cog.qualified_name.lower() for cog in ctx.bot.cogs.values() if len(_visible_commands(ctx, cog)) > 0]


def _names_only_a_category(ctx: commands.Context, name: str) -> bool:
    return _find_command(ctx, name) is None and name in _categories(ctx)


def _visible_commands(ctx: commands.Context, cog: commands.Cog) -> list[app_commands.Command]:
    return [
        command
        for command in cog.walk_app_commands()
        if isinstance(command, app_commands.Command) and _can_see(ctx.author, command)
    ]


def _can_see(member: discord.User | discord.Member, command: app_commands.Command) -> bool:
    required = checks.required_permission(command)

    return required < Permission.BANANA_MOD or dueutil.permissions.has_permission(member, required)


def _show_help_overview(help_embed: discord.Embed, ctx: commands.Context):
    help_embed.set_thumbnail(url=ctx.bot.user.display_avatar.url)

    help_embed.description = "Welcome to the help!\n Simply do /help (category) or (command name)."
    help_embed.add_field(name=":file_folder: Command categories", value=", ".join(_categories(ctx)))
    help_embed.add_field(
        name=emojis.THINKY_FONK + " Tips",
        value=(
            "Not sure what you're looking for? Try `/chat` with BattleBanana AI!\n\n"
            + "If BattleBanana answers your command with one of these it means something is wrong!\n"
            + ":question: - Something is wrong with the command's syntax.\n"
            + ":x: - You don't have the required permissions to use the command."
        ),
    )
    help_embed.add_field(
        name=":link: Links",
        value=(
            f"**Invite me: {gconf.BOT_INVITE}**\n"
            + "BattleBanana guide: https://battlebanana.xyz/howto\n"
            + "Need more help?: https://discord.gg/P7DBDEC\n"
            + "Support BattleBanana: https://patreon.com/developeranonymous"
        ),
        inline=False,
    )
    help_embed.set_footer(
        text="To use admin commands you must have the manage guild permission or the 'Banana Commander' role."
    )


def _show_category_help(help_embed: discord.Embed, ctx: commands.Context, category: str):
    help_embed.set_thumbnail(url=HELP_LOGO)
    help_embed.description = "Showing ``" + category + "`` commands."

    category_commands = _category_commands(ctx, category)
    commands_for_all = _command_names(category_commands, EVERYONE_PERMISSIONS)
    admin_commands = _command_names(category_commands, (Permission.SERVER_ADMIN,))
    server_op_commands = _command_names(category_commands, (Permission.REAL_SERVER_ADMIN,))

    if len(commands_for_all) > 0:
        help_embed.add_field(name="Commands for everyone", value=", ".join(commands_for_all), inline=False)

    if len(admin_commands) > 0:
        help_embed.add_field(name="Admins only", value=", ".join(admin_commands), inline=False)

    if len(server_op_commands) > 0:
        help_embed.add_field(name="Guild managers only", value=", ".join(server_op_commands), inline=False)


def _category_commands(ctx: commands.Context, category: str) -> list[app_commands.Command]:
    cog = next(cog for cog in ctx.bot.cogs.values() if cog.qualified_name.lower() == category)

    return _visible_commands(ctx, cog)


def _command_names(category_commands: list[app_commands.Command], allowed_permissions: tuple) -> list[str]:
    return [
        command.qualified_name
        for command in category_commands
        if checks.required_permission(command) in allowed_permissions
    ]


async def _show_command_help(help_embed: discord.Embed, ctx: commands.Context, name: str):
    help_embed.set_thumbnail(url=HELP_LOGO)

    chosen_command = _find_command(ctx, name)
    if chosen_command is not None:
        command_name = chosen_command.qualified_name
        command_help = _long_help(chosen_command)
    elif name != "dumbledore":
        command_name = "Not found"
        command_help = f"That command was not found! Try `/chat {name}` to ask BattleBanana's AI!"
    else:
        command_name = "dumbledore?!?"
        command_help = "Some stupid *joke?* reference to old due!!!111"
        help_embed.set_image(url="https://i.imgur.com/UrWhI9P.gif")
        await awards.give_award(
            ctx.channel, players.find_player(ctx.author.id), "Daddy", "I have no memory of this award..."
        )

    help_embed.description = "Showing help for **" + command_name + "**"
    help_embed.add_field(name=":gear: " + command_name, value=command_help)


def _find_command(ctx: commands.Context, name: str) -> app_commands.Command | None:
    visible_commands = chain.from_iterable(_visible_commands(ctx, cog) for cog in ctx.bot.cogs.values())

    return next((command for command in visible_commands if command.qualified_name == name), None)


def _long_help(command: app_commands.Command) -> str:
    long_help = inspect.getdoc(command.callback)
    if long_help is None:
        return "Sorry there is no help for that command!"

    return long_help


def _general_stats(game_stats: dict) -> str:
    commands_used = game_stats[Stat.COMMANDS_USED]
    discoin_received = game_stats[Stat.DISCOIN_RECEIVED]
    images_served = game_stats[Stat.IMAGES_SERVED]

    return (
        f"{emojis.MYINFO} **{util.format_number_precise(images_served)}** images served.\n"
        + f"{emojis.DISCOIN} **Đ{util.format_number_precise(discoin_received)}** Discoin received.\n"
        + f"{emojis.CHANNEL} **%s** commands used.\n" % util.format_number_precise(commands_used)
    )


def _game_stats(game_stats: dict) -> str:
    new_players = game_stats[Stat.NEW_PLAYERS_JOINED]
    quests_given = game_stats[Stat.QUESTS_GIVEN]
    quests_attempted = game_stats[Stat.QUESTS_ATTEMPTED]
    players_leveled = game_stats[Stat.PLAYERS_LEVELED]
    money_created = game_stats[Stat.MONEY_CREATED]
    money_transferred = game_stats[Stat.MONEY_TRANSFERRED]
    money_taxed = game_stats[Stat.MONEY_TAXED]

    return (
        f"{emojis.QUESTER} **{util.format_number_precise(new_players)}** players.\n"
        + f"{emojis.QUEST} **{util.format_number_precise(quests_given)}** quests given.\n"
        + f"{emojis.FIST} **{util.format_number_precise(quests_attempted)}** quests attempted.\n"
        + f"{emojis.LEVEL_UP} **{util.format_number_precise(players_leveled)}** level ups.\n"
        + f"{emojis.BBT} **{util.format_money(money_created)}** awarded.\n"
        + f"{emojis.BBT_WITH_WINGS} **{util.format_money(money_transferred)}** transferred between players.\n"
        + f"{emojis.RECEIPT} **{util.format_money(money_taxed)}** taxed."
    )


def _shard_stats(guild: discord.Guild) -> str:
    client = util.clients[0]
    current_shard = util.get_shard_index(guild.id)

    return (
        f"You're connected to shard **{current_shard + 1}/{client.shard_count}** "
        + f"(that is named {gconf.shard_names[current_shard]}).\n"
        + f"Current uptime is {util.display_time(time.time() - client.start_time, granularity=4)}."
    )


def _system_stats() -> str:
    process = psutil.Process(os.getpid())
    os_platform = OS_NAMES.get(sys.platform, "Unknown")

    cpu_usage = round(process.cpu_percent(), 2)
    cpu_model = util.get_cpu_info()

    used_ram = round(process.memory_info().rss / BYTES_PER_GB, 2)
    total_ram = round(psutil.virtual_memory().total / BYTES_PER_GB, 2)
    percent_ram = round(process.memory_percent(), 2)

    return (
        f"{emojis.OS} **{os_platform}**\n"
        f"{emojis.CPU} **{cpu_model} ({cpu_usage}% usage)**\n"
        f"{emojis.RAM} **{used_ram}/{total_ram} GB ({percent_ram}%)**"
    )


async def _support_server_member(player: players.Player) -> discord.Member | None:
    support_server = util.get_guild(gconf.THE_DEN)
    if not support_server.chunked:
        await support_server.chunk()

    return support_server.get_member(player.id)


async def setup(bot: commands.Bot):
    await bot.add_cog(Core())
