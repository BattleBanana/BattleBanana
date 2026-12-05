import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import commands as prefix_commands
from dueutil import events, util
from dueutil.appcommands import checks
from dueutil.appcommands.autocomplete import name_choices
from dueutil.appcommands.context import context, must_exist
from dueutil.appcommands.interactions.confirm import confirm
from dueutil.game.configs import dueserverconfig
from dueutil.permissions import Permission

MAX_CHOICE_LENGTH = 100

LEAVE_WARNING = "The bot will leave your guild and __**everything**__ will be reset!"
MUTE_COMMANDS_HINT = "``/server mute all_commands:True``"
UNMUTE_HINT = "``/server unmute``"
COMMAND_NAMES_HINT = "Prefix command names separated by spaces, such as: help battle shop. Leave it empty to reset."


async def _prefix_command_names(_: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Suggests the last name being typed, after the names already typed."""
    chosen_names, separator, typed_name = current.rpartition(" ")
    player_commands = events.command_event.command_list(filter=_is_for_players_or_server_admins)
    completed_lists = (chosen_names + separator + choice.value for choice in name_choices(player_commands, typed_name))

    return [
        app_commands.Choice(name=completed_list, value=completed_list)
        for completed_list in completed_lists
        if len(completed_list) <= MAX_CHOICE_LENGTH
    ]


def _is_for_players_or_server_admins(prefix_command) -> bool:
    return prefix_command.permission < Permission.BANANA_MOD


class Server(commands.Cog):
    """The slash commands for server admins: where and how BattleBanana answers."""

    server = app_commands.Group(name="server", description="How BattleBanana behaves on this server.", guild_only=True)

    @checks.requires(Permission.SERVER_ADMIN)
    @server.command(extras={checks.LEGACY_EXTRA: "shutup"})
    @app_commands.describe(all_commands="Whether BattleBanana also ignores the commands of non-admins here.")
    async def mute(self, interaction: discord.Interaction, all_commands: bool = False):
        """
        Mutes BattleBanana in the channel the command is used in.

        /server mute (all commands)

        By default this stops alerts (level ups, ect).
        With "all commands" BattleBanana also ignores all commands from non-admins.
        """

        ctx = await context(interaction)

        if all_commands:
            await _mute_commands(ctx)
        else:
            await _mute_alerts(ctx)

    @checks.requires(Permission.SERVER_ADMIN)
    @server.command(extras={checks.LEGACY_EXTRA: "unshutup"})
    async def unmute(self, interaction: discord.Interaction):
        """
        Reverts /server mute, allowing BattleBanana to give alerts and be used again.

        /server unmute
        """

        ctx = await context(interaction)

        if dueserverconfig.unmute_channel(ctx.channel):
            await util.reply(ctx, ":speaker: Okay! I'll once more send alerts and listen for commands in this channel!")
        else:
            await ctx.send(":thinking: Okay... I'm unmuted but I was not muted anyway.", ephemeral=True)

    @checks.requires(Permission.SERVER_ADMIN)
    @server.command(extras={checks.LEGACY_EXTRA: "whitelist"})
    @app_commands.rename(command_names="commands")
    @app_commands.describe(command_names=COMMAND_NAMES_HINT)
    @app_commands.autocomplete(command_names=_prefix_command_names)
    async def whitelist(self, interaction: discord.Interaction, command_names: str | None = None):
        """
        Choose what BattleBanana commands you want to allow in a channel.

        /server whitelist (commands)

        E.g. ``/server whitelist commands:help battle shop myinfo info``

        The commands are named as in the prefix system. A slash command is allowed
        when a prefix command it replaces is.

        Normal users will not be able to use any other commands than the ones you
        choose.
        The whitelist does not effect guild admins.

        To reset the whitelist run the command with no commands.

        Note: Whitelisting a command like info will also whitelist myinfo
        """

        ctx = await context(interaction)

        whitelisted_commands = _named_prefix_commands(command_names)
        if len(whitelisted_commands) == 0:
            dueserverconfig.set_command_whitelist(ctx.channel, [])
            await util.reply(ctx, ":pencil: Command whitelist set back to all commands.")

            return

        unknown_commands = _unknown_commands(whitelisted_commands)
        if len(unknown_commands) > 0:
            await ctx.send(_unknown_commands_refusal("whitelist", unknown_commands), ephemeral=True)

            return

        dueserverconfig.set_command_whitelist(ctx.channel, list(whitelisted_commands))
        await util.reply(
            ctx,
            ":notepad_spiral: Whitelist in this channel set to the following commands: ``"
            + ", ".join(whitelisted_commands)
            + "``",
        )

    @checks.requires(Permission.SERVER_ADMIN)
    @server.command(extras={checks.LEGACY_EXTRA: "blacklist"})
    @app_commands.rename(command_names="commands")
    @app_commands.describe(command_names=COMMAND_NAMES_HINT)
    @app_commands.autocomplete(command_names=_prefix_command_names)
    async def blacklist(self, interaction: discord.Interaction, command_names: str | None = None):
        """
        Choose what BattleBanana commands you want to ban in a channel.

        /server blacklist (commands)

        E.g. ``/server blacklist commands:acceptquest battleme sell``

        The commands are named as in the prefix system. A slash command is banned
        when every prefix command it replaces is.

        Normal users will only be able to use commands not in the blacklist.
        The blacklist does not effect guild admins.

        To reset the blacklist run the command with no commands.

        The blacklist is not independent from the whitelist.

        Note: Blacklisting a command like info will also blacklist myinfo
        """

        ctx = await context(interaction)

        blacklisted_commands = _named_prefix_commands(command_names)
        if len(blacklisted_commands) == 0:
            dueserverconfig.set_command_whitelist(ctx.channel, [])
            await util.reply(ctx, ":pencil: Command blacklist removed.")

            return

        unknown_commands = _unknown_commands(blacklisted_commands)
        if len(unknown_commands) > 0:
            await ctx.send(_unknown_commands_refusal("blacklist", unknown_commands), ephemeral=True)

            return

        every_command = set(events.command_event.command_list(aliases=True))
        dueserverconfig.set_command_whitelist(
            ctx.channel, [*every_command.difference(blacklisted_commands), checks.BLACKLIST_MARKER]
        )
        await util.reply(
            ctx,
            ":notepad_spiral: Blacklist in this channel set to the following commands: ``"
            + ", ".join(blacklisted_commands)
            + "``",
        )

    @checks.requires(Permission.REAL_SERVER_ADMIN)
    @server.command(extras={checks.LEGACY_EXTRA: "setuproles"})
    async def setuproles(self, interaction: discord.Interaction):
        """
        Creates any discord roles BattleBanana needs.

        /server setuproles

        These will have been made when BattleBanana joined your guild but if you deleted
        any & need them you'll want to run this command.
        """

        ctx = await context(interaction)
        await ctx.defer()

        roles_made = await util.set_up_roles(must_exist(ctx.guild, "guild"))
        roles_count = len(roles_made)
        if roles_count == 0:
            await util.reply(ctx, "No roles need to be created!")

            return

        created_roles = "".join(f"→ ``{role["name"]}``\n" for role in roles_made)
        await util.reply(
            ctx,
            f":white_check_mark: Created **{roles_count} {util.s_suffix("role", roles_count)}**!\n" + created_roles,
        )

    @checks.requires(Permission.REAL_SERVER_ADMIN)
    @server.command(extras={checks.LEGACY_EXTRA: "leave"})
    async def leave(self, interaction: discord.Interaction):
        """
        Makes BattleBanana leave your guild cleanly.

        /server leave

        This will delete all quests & weapons created on your guild.

        This command can only be run by real guild admins
        (you must have manage guild permissions).
        """

        ctx = await context(interaction)
        if not await confirm(ctx, LEAVE_WARNING):
            return

        bye_embed = discord.Embed(title="Goodbye!", color=gconf.DUE_COLOUR)
        bye_embed.set_image(url="https://i.imgur.com/N65P9gL.gif")
        await util.reply(ctx, embed=bye_embed)

        try:
            await must_exist(ctx.guild, "guild").leave()
        except discord.HTTPException as error:
            raise util.BattleBananaException(ctx.channel, f"Could not leave guild! ({error.text})") from error


async def _mute_alerts(ctx: commands.Context):
    if dueserverconfig.mute_channel(ctx.channel):
        await util.reply(
            ctx,
            ":mute: I won't send any alerts in this channel!\n"
            + f"If you meant to disable commands too do {MUTE_COMMANDS_HINT}.",
        )
    else:
        await ctx.send(
            ":mute: I've already been set not to send alerts in this channel!\n"
            + f"If you want to disable commands too do {MUTE_COMMANDS_HINT}.\n"
            + f"To unmute me do {UNMUTE_HINT}.",
            ephemeral=True,
        )


async def _mute_commands(ctx: commands.Context):
    if dueserverconfig.mute_channel(ctx.channel, mute_all=True):
        await util.reply(ctx, ":mute: Disabled all commands in this channel for non-admins!")
    else:
        await ctx.send(
            f":mute: Already mute af in this channel!.\nTo allow commands & alerts again do {UNMUTE_HINT}.",
            ephemeral=True,
        )


def _named_prefix_commands(command_names: str | None) -> set[str]:
    """Gives the prefix commands named in a space-separated list, with their my-variants. Aliases become names."""
    if command_names is None:
        return set()

    return set(prefix_commands.replace_aliases(command_names.lower().split()))


def _unknown_commands(command_names: set[str]) -> set[str]:
    return command_names.difference(events.command_event.command_list(aliases=True))


def _unknown_commands_refusal(list_name: str, unknown_commands: set[str]) -> str:
    return (
        f":confounded: Cannot set {list_name}! The following commands don't exist: ``"
        + ", ".join(unknown_commands)
        + "``"
    )


async def setup(bot: commands.Bot):
    await bot.add_cog(Server())
