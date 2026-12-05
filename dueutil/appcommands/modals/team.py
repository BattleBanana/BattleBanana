from collections.abc import Awaitable, Callable

import discord
from discord import app_commands

from dueutil.appcommands.modals.edit import EditModal
from dueutil.game import teams

LEVEL_PROPERTY = "minimum level"
RECRUITING_PROPERTY = "recruiting"
DESCRIPTION_PROPERTY = "description"
MAX_DESCRIPTION_LENGTH = 1024


class TeamEditModal(EditModal):
    """
    The form of /team edit, pre-filled with the current settings of the team.

    Args:
        command: The slash command that opens the form.
        team: The team to edit.
        apply: Called with the interaction of the submitted form and the settings its user changed.
    """

    def __init__(
        self,
        command: app_commands.Command,
        team: teams.Team,
        apply: Callable[[discord.Interaction, dict[str, str]], Awaitable[None]],
    ):
        super().__init__(command, f"Edit {team.name}", apply)
        self.add_field(LEVEL_PROPERTY, "Minimum level", str(team.level))
        self.add_field(RECRUITING_PROPERTY, "Recruiting (true or false)", str(team.open).lower())
        self.add_paragraph_field(DESCRIPTION_PROPERTY, "Description", team.description, MAX_DESCRIPTION_LENGTH)
