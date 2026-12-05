"""
The checks every slash command goes through.
"""

import time
from dataclasses import dataclass

import discord
from discord import app_commands

import generalconfig as gconf
from dueutil import bananaguard, blacklist, permissions, util
from dueutil.appcommands.context import channel_mute_level, context, guild_channel, slash_command
from dueutil.game import players, stats
from dueutil.game.configs import dueserverconfig
from dueutil.permissions import Permission

LEGACY_EXTRA = "legacy"
MERGED_LEGACY_EXTRA = "merged_legacy"
PERMISSION_EXTRA = "permission"
COOLDOWN_EXTRA = "cooldown"
PLAYER_EXTRA = "player"
STATE_AT_STAMP_EXTRA = "state_at_stamp"

SAVED_COOLDOWN_SUFFIX = "_saved_cooldown"
COOLDOWN_PLACEHOLDER = "[COOLDOWN]"
IMAGE_REQUEST_COOLDOWN = 3
IMAGE_COOLDOWN_ERROR = ":cold_sweat: Please don't break me!"

BLACKLISTED_USER = ":no_entry: You are not allowed to use BattleBanana."
RATE_LIMITED = ":no_entry: You are being rate limited. Please slow down."
NO_PERMISSION = ":x: You don't have the required permissions to use this command."
OPTED_OUT = "You are opted out. Use `/account optin`!"
OPTED_OUT_HERE = "You are opted out. Use `/account optinhere`!"
ACCOUNT_REQUIRED = "Please run `/account create` if you want to use BattleBanana."
MUTED_CHANNEL = ":mute: Commands are disabled in this channel!"
BLACKLISTED_COMMAND = ":anger: That command is blacklisted in this channel!"
BLACKLIST_MARKER = "is_blacklist"


class Refusal(app_commands.CheckFailure):
    """The global check refused the command; the message is the reason shown to the user."""


@dataclass(frozen=True)
class Cooldown:
    """How long a player waits between two uses of a command."""

    seconds: int
    error: str
    save: bool

    def name_for(self, command: app_commands.Command) -> str:
        if self.save:
            return command.extras[LEGACY_EXTRA] + SAVED_COOLDOWN_SUFFIX

        return command.extras[LEGACY_EXTRA]

    def error_after(self, time_since_last_used: int) -> str:
        time_to_wait = f"<t:{(self.seconds - time_since_last_used) + round(time.time())}:R>"

        return self.error.replace(COOLDOWN_PLACEHOLDER, time_to_wait)


def requires(permission: Permission):
    def store_permission[CommandT: app_commands.Command | app_commands.Group](command: CommandT) -> CommandT:
        command.extras[PERMISSION_EXTRA] = permission

        return command

    return store_permission


def required_permission(command: app_commands.Command | app_commands.Group) -> Permission:
    if PERMISSION_EXTRA in command.extras:
        return command.extras[PERMISSION_EXTRA]

    if command.parent is None:
        raise LookupError(f"/{command.qualified_name} does not declare a required permission")

    return required_permission(command.parent)


def also_replaces(*merged_names: str):
    """Names the other prefix commands a slash command merges, next to the one in its legacy extra."""

    def store_merged_legacy_names[CommandT: app_commands.Command](command: CommandT) -> CommandT:
        command.extras[MERGED_LEGACY_EXTRA] = merged_names

        return command

    return store_merged_legacy_names


def legacy_names(command: app_commands.Command) -> tuple[str, ...]:
    return (command.extras[LEGACY_EXTRA], *command.extras.get(MERGED_LEGACY_EXTRA, ()))


def cooldown(seconds: int, error: str, *, save: bool = False):
    """
    The slash version of commands.ratelimit, enforced by the global check.

    The check stamps the shared player and keeps it in interaction.extras[PLAYER_EXTRA] for the whole command.
    Any save of that player stores the stamp: the command saves it, or calls persist_cooldown.
    A command that gives up without using its cooldown calls release_cooldown.
    The tree error handler calls release_unsaved_cooldown for a command that raised.
    """

    def store_cooldown[CommandT: app_commands.Command](command: CommandT) -> CommandT:
        command.extras[COOLDOWN_EXTRA] = Cooldown(seconds, error, save)

        return command

    return store_cooldown


def persist_cooldown(interaction: discord.Interaction):
    """Saves the stamp of a cooldown command whose body does not save the stamped player itself."""
    interaction.extras[PLAYER_EXTRA].save()


def release_cooldown(interaction: discord.Interaction):
    """
    Removes the stamp of a command that gave up.

    The player is saved without it, because a save made since the check may already have stored the stamp.
    """
    command = slash_command(interaction)
    cooldown_name = command.extras[COOLDOWN_EXTRA].name_for(command)
    player = interaction.extras[PLAYER_EXTRA]

    # A reset or prestige during the command has already cleared the stamps.
    player.command_rate_limits.pop(cooldown_name, None)
    player.save()


def release_unsaved_cooldown(interaction: discord.Interaction):
    """
    Removes the stamp of a command that raised, unless the player was saved or changed since the check.

    A save or change since the check may be work the command already did, so its cooldown stays used.
    """
    if PLAYER_EXTRA not in interaction.extras:
        return

    player = interaction.extras[PLAYER_EXTRA]
    if player.state_marker() != interaction.extras[STATE_AT_STAMP_EXTRA]:
        return

    command = slash_command(interaction)

    del player.command_rate_limits[command.extras[COOLDOWN_EXTRA].name_for(command)]


image_cooldown = cooldown(IMAGE_REQUEST_COOLDOWN, IMAGE_COOLDOWN_ERROR)


async def interaction_check(interaction: discord.Interaction) -> bool:
    if interaction.type is not discord.InteractionType.application_command:
        return True

    _refuse_abuse(interaction)
    _grant_owner_permission(interaction.user)
    _refuse_without_access(interaction)
    stats.increment_stat(stats.Stat.COMMANDS_USED)

    return await _is_off_cooldown(interaction)


async def _is_off_cooldown(interaction: discord.Interaction) -> bool:
    command = slash_command(interaction)
    if COOLDOWN_EXTRA not in command.extras:
        return True

    player = players.find_player(interaction.user.id)
    if player is None:
        raise Refusal(ACCOUNT_REQUIRED)

    limit: Cooldown = command.extras[COOLDOWN_EXTRA]

    time_since_last_used = _time_since_last_used(command, player)
    if time_since_last_used < limit.seconds:
        await util.reply(await context(interaction), limit.error_after(time_since_last_used))

        return False

    _stamp(interaction, player)

    return True


def _time_since_last_used(command: app_commands.Command, player: players.Player) -> int:
    cooldown_name = command.extras[COOLDOWN_EXTRA].name_for(command)

    return int(time.time()) - player.command_rate_limits.get(cooldown_name, 0)


def _stamp(interaction: discord.Interaction, player: players.Player):
    command = slash_command(interaction)
    player.command_rate_limits[command.extras[COOLDOWN_EXTRA].name_for(command)] = int(time.time())
    interaction.extras[PLAYER_EXTRA] = player
    interaction.extras[STATE_AT_STAMP_EXTRA] = player.state_marker()


def retake_cooldown(interaction: discord.Interaction):
    """
    Stamps again a command that called release_cooldown until its form was submitted.

    interaction is the one of the command. The submission is refused when the command was used in the meantime.
    """
    command = slash_command(interaction)
    limit: Cooldown = command.extras[COOLDOWN_EXTRA]
    player = interaction.extras[PLAYER_EXTRA]

    time_since_last_used = _time_since_last_used(command, player)
    if time_since_last_used < limit.seconds:
        raise Refusal(limit.error_after(time_since_last_used))

    _stamp(interaction, player)


def _refuse_abuse(interaction: discord.Interaction):
    if blacklist.exists(interaction.user.id):
        raise Refusal(BLACKLISTED_USER)

    if bananaguard.is_interaction_ratelimited(interaction) or bananaguard.record_interaction(interaction):
        raise Refusal(RATE_LIMITED)


def _grant_owner_permission(member: discord.User | discord.Member):
    is_owner = member.id == gconf.other_configs["owner"]
    if is_owner and not permissions.has_permission(member, Permission.BANANA_OWNER):
        permissions.give_permission(member, Permission.BANANA_OWNER)


def _refuse_without_access(interaction: discord.Interaction):
    member = interaction.user
    command = slash_command(interaction)
    required = required_permission(command)
    player = players.find_player(member.id)

    if not permissions.has_permission(member, required):
        raise Refusal(_permission_refusal(member, player))

    if player is None and required > Permission.DISCORD_USER:
        raise Refusal(ACCOUNT_REQUIRED)

    if not permissions.has_permission(member, Permission.SERVER_ADMIN):
        _refuse_by_channel_rules(guild_channel(interaction), legacy_names(command))


def _permission_refusal(member: discord.User | discord.Member, player: players.Player | None) -> str:
    can_play = permissions.has_permission(member, Permission.PLAYER)
    if can_play or permissions.has_special_permission(member, Permission.BANNED):
        return NO_PERMISSION

    if player is None:
        return ACCOUNT_REQUIRED

    if player.is_playing(member, local=True):
        return OPTED_OUT

    return OPTED_OUT_HERE


def _refuse_by_channel_rules(channel: discord.abc.GuildChannel | discord.Thread, command_names: tuple[str, ...]):
    if channel_mute_level(channel) == 1:
        raise Refusal(MUTED_CHANNEL)

    command_whitelist = dueserverconfig.whitelisted_commands(channel)
    if command_whitelist is None or any(name in command_whitelist for name in command_names):
        return

    if BLACKLIST_MARKER in command_whitelist:
        raise Refusal(BLACKLISTED_COMMAND)

    raise Refusal(
        ":anger: That command is not whitelisted in this channel!\n"
        + " You can only use the following commands: ``"
        + ", ".join(command_whitelist)
        + "``."
    )
