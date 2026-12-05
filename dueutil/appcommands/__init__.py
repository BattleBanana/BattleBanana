"""
BattleBanana slash commands.
"""

import pkgutil

import discord
from discord import app_commands
from discord.ext import commands

from dueutil.appcommands import checks, cogs, errors


class BattleBananaTree(app_commands.CommandTree):
    """The slash command tree, with BattleBanana's global check and error handler."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.command is None:
            return True

        try:
            return await checks.interaction_check(interaction)
        except app_commands.AppCommandError:
            raise
        except Exception as error:
            raise app_commands.CommandInvokeError(interaction.command, error) from error

    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        await errors.on_error(interaction, error)


def cog_extensions() -> list[str]:
    return [module.name for module in pkgutil.iter_modules(cogs.__path__, cogs.__name__ + ".")]


async def load_cogs(bot: commands.Bot | commands.AutoShardedBot):
    for extension in cog_extensions():
        await bot.load_extension(extension)


async def reload_cogs(bot: commands.Bot | commands.AutoShardedBot):
    for extension in cog_extensions():
        await bot.reload_extension(extension)
