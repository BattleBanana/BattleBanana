"""
Registers the slash commands with Discord.

Global commands are only synced on request: a global sync is limited to 200 command creates per day.
"""

import discord
from discord import app_commands

import generalconfig as gconf

UNCOMPARED_KEYS = (
    "id",
    "application_id",
    "name_localizations",
    "description_localizations",
    "dm_permission",
    "contexts",
    "integration_types",
)


async def sync_global_commands(tree: app_commands.CommandTree) -> list[app_commands.AppCommand]:
    return await tree.sync()


async def sync_test_commands(tree: app_commands.CommandTree) -> list[app_commands.AppCommand]:
    support_server = discord.Object(gconf.THE_DEN)
    tree.copy_global_to(guild=support_server)

    return await tree.sync(guild=support_server)


async def sync_staff_commands_if_changed(tree: app_commands.CommandTree):
    support_server = discord.Object(gconf.THE_DEN)

    registered = [_registered_payload(command) for command in await tree.fetch_commands(guild=support_server)]
    local = [command.to_dict(tree) for command in tree.get_commands(guild=support_server)]
    if _signatures(registered) != _signatures(local):
        await tree.sync(guild=support_server)


def _registered_payload(command: app_commands.AppCommand) -> dict:
    permissions = command.default_member_permissions

    return {
        **command.to_dict(),
        "nsfw": command.nsfw,
        "default_member_permissions": None if permissions is None else permissions.value,
    }


def _signatures(payloads: list[dict]) -> list[dict]:
    return sorted((_signature(payload) for payload in payloads), key=lambda signature: signature["name"])


def _signature(payload: dict) -> dict:
    return {
        key: _comparable(value) for key, value in payload.items() if key not in UNCOMPARED_KEYS and not _is_unset(value)
    }


def _comparable(value):
    if isinstance(value, list):
        return [_comparable(item) for item in value]

    if isinstance(value, dict):
        return _signature(value)

    return value


def _is_unset(value) -> bool:
    return value is None or value is False or value == [] or value == {}
