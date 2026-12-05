"""
The staff slash commands, one module per /staff subgroup.

The package is one extension: discord.py reloads its modules together with it.
"""

from discord.ext import commands

from dueutil.appcommands.cogs.staff import groups
from dueutil.appcommands.cogs.staff.bot import BotCommands
from dueutil.appcommands.cogs.staff.content import ContentCommands
from dueutil.appcommands.cogs.staff.economy import EconomyCommands
from dueutil.appcommands.cogs.staff.moderation import ModerationCommands


class Staff(EconomyCommands, ModerationCommands, ContentCommands, BotCommands):
    """The staff slash commands, registered only in the support server."""

    staff = groups.staff


async def setup(bot: commands.Bot):
    await bot.add_cog(Staff())
