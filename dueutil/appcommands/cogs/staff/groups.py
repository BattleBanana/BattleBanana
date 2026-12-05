"""
The /staff group and its subgroups, registered only in the support server.
"""

import discord
from discord import app_commands

import generalconfig as gconf
from dueutil.appcommands import checks
from dueutil.permissions import Permission

staff = checks.requires(Permission.BANANA_MOD)(
    app_commands.Group(
        name="staff",
        description="BattleBanana staff commands.",
        guild_ids=[gconf.THE_DEN],
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )
)
economy = app_commands.Group(name="economy", description="Commands that change what players own.", parent=staff)
moderation = app_commands.Group(
    name="moderation", description="Commands that ban, block and set permissions.", parent=staff
)
content = app_commands.Group(
    name="content", description="Commands that manage backgrounds, quests and leaderboards.", parent=staff
)
bot = app_commands.Group(name="bot", description="Commands that manage the bot.", parent=staff)
