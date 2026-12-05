import discord
from discord import app_commands
from discord.ext import commands

from dueutil.game import players
from dueutil.game.configs import dueserverconfig


class MissingContext(app_commands.AppCommandError):
    """An interaction lacks something every guild slash command has."""


class MissingRecord(app_commands.AppCommandError):
    """A record a stored object points to is gone from the database."""


async def context(interaction: discord.Interaction) -> commands.Context:
    return await commands.Context.from_interaction(interaction)


def must_exist[Value](value: Value | None, name: str) -> Value:
    if value is None:
        raise MissingContext(f"The interaction has no {name}")

    return value


def must_be_stored[Value](value: Value | None, name: str) -> Value:
    if value is None:
        raise MissingRecord(f"The {name} is no longer stored")

    return value


def slash_command(interaction: discord.Interaction) -> app_commands.Command:
    command = interaction.command
    if not isinstance(command, app_commands.Command):
        raise MissingContext("The interaction does not run a slash command")

    return command


def guild_channel(interaction: discord.Interaction) -> discord.abc.GuildChannel | discord.Thread:
    channel = interaction.channel
    if not isinstance(channel, (discord.abc.GuildChannel, discord.Thread)):
        raise MissingContext("The interaction is not in a guild channel")

    return channel


def guild_member(ctx: commands.Context) -> discord.Member:
    member = ctx.author
    if not isinstance(member, discord.Member):
        raise MissingContext("The command author is not a guild member")

    return member


def author_player(ctx: commands.Context) -> players.Player:
    return must_exist(players.find_player(ctx.author.id), "player")


def channel_mute_level(channel: discord.abc.Snowflake) -> int:
    mute_level = dueserverconfig.mute_level(channel)
    if not isinstance(mute_level, int):
        raise MissingContext(f"The mute level of the channel is not a number: {mute_level!r}")

    return mute_level


def server_prefix(guild: discord.Guild | None) -> str:
    return must_exist(dueserverconfig.server_cmd_key(must_exist(guild, "guild")), "command prefix")
