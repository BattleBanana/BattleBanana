"""
The error handler of the slash command tree.
"""

import os
import traceback
from collections.abc import Mapping
from typing import Any

import discord
import pymongo.errors
import sentry_sdk
from discord import app_commands

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.context import guild_channel, must_exist, slash_command
from dueutil.game import emojis

STACKTRACE_FORMAT = "__Stack trace:__ ```py\n%s\n```"
STACKTRACE_LIMIT = 1500

SOMETHING_WENT_WRONG = ":bangbang: **Something went wrong...**"
WRONG_SYNTAX = ":question: Wrong syntax was used, please run `/help %s` for help."


async def on_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    trigger = "/" + _invocation_text(must_exist(interaction.data, "data"))
    try:
        await _handle(interaction, error, trigger)
    finally:
        await _release_unsaved_cooldown(interaction, trigger)


async def _release_unsaved_cooldown(interaction: discord.Interaction, trigger: str):
    try:
        checks.release_unsaved_cooldown(interaction)
    except Exception as release_error:
        await _report_unexpected_error(interaction, release_error, trigger)


async def on_component_error(interaction: discord.Interaction, error: Exception, trigger: str):
    """Handles the error of a message component. trigger tells staff which command and component failed."""
    await _handle(interaction, error, trigger)


async def _handle(interaction: discord.Interaction, error: Exception, trigger: str):
    cause = _cause(error)
    if isinstance(cause, util.BattleBananaException):
        await _respond(interaction, cause.get_message())
    elif isinstance(cause, discord.Forbidden):
        await _respond(interaction, _missing_permissions_checklist(interaction))
    elif isinstance(cause, app_commands.CheckFailure):
        await _respond(interaction, str(cause))
    elif isinstance(cause, app_commands.TransformerError):
        await _respond(interaction, WRONG_SYNTAX % slash_command(interaction).qualified_name)
    elif isinstance(cause, pymongo.errors.ServerSelectionTimeoutError):
        await _exit_after_losing_database()
    else:
        await _report_unexpected_error(interaction, cause, trigger)


def _cause(error: Exception) -> BaseException:
    if isinstance(error, app_commands.CommandInvokeError):
        return error.original

    if isinstance(error, app_commands.TransformerError) and isinstance(error.__cause__, util.BattleBananaException):
        return error.__cause__

    return error


async def _respond(interaction: discord.Interaction, message: str):
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


def _missing_permissions_checklist(interaction: discord.Interaction) -> str:
    perms = guild_channel(interaction).permissions_for(must_exist(interaction.guild, "guild").me)

    return (
        "The action could not be performed as I'm **missing permissions**! "
        + "Make sure I have the following permissions:\n"
        + "- Manage Roles "
        + f"{emojis.CHECK_REACT if perms.manage_roles else emojis.CROSS_REACT};\n"
        + "- Manage messages "
        + f"{emojis.CHECK_REACT if perms.manage_messages else emojis.CROSS_REACT};\n"
        + "- Embed links "
        + f"{emojis.CHECK_REACT if perms.embed_links else emojis.CROSS_REACT};\n"
        + "- Attach files "
        + f"{emojis.CHECK_REACT if perms.attach_files else emojis.CROSS_REACT};\n"
        + "- Read Message History "
        + f"{emojis.CHECK_REACT if perms.read_message_history else emojis.CROSS_REACT};\n"
        + "- Use external emojis "
        + f"{emojis.CHECK_REACT if perms.external_emojis else emojis.CROSS_REACT};\n"
        + "- Add reactions "
        + f"{emojis.CHECK_REACT if perms.add_reactions else emojis.CROSS_REACT}"
    )


async def _exit_after_losing_database():
    await util.duelogger.error(
        "Something went wrong and we disconnected from database " + f"<@{gconf.other_configs["owner"]}>"
    )
    util.logger.critical("Something went wrong and we disconnected from database")
    os._exit(1)


async def _report_unexpected_error(interaction: discord.Interaction, error: BaseException, trigger: str):
    sentry_sdk.capture_exception(error)
    traceback.print_exception(error)

    try:
        await _respond(interaction, SOMETHING_WENT_WRONG)
    finally:
        stack_trace = "".join(traceback.format_exception(error))
        await util.duelogger.error(
            "**Slash command triggered error!**\n" + STACKTRACE_FORMAT % stack_trace[-STACKTRACE_LIMIT:],
            embed=_trigger_embed(interaction.user, trigger),
        )


def _trigger_embed(user: discord.User | discord.Member, trigger: str) -> discord.Embed:
    trigger_message = discord.Embed(title="Trigger", type="rich", color=gconf.DUE_COLOUR)
    trigger_message.add_field(name="Command", value=user.mention + ":\n" + trigger)

    return trigger_message


def _invocation_text(option: Mapping[str, Any]) -> str:
    if "value" in option:
        return f"{option["name"]}:{option["value"]}"

    return " ".join([option["name"], *map(_invocation_text, option.get("options", []))])
