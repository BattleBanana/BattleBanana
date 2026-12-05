from collections.abc import Iterable

import discord
from discord import ui
from discord.enums import ButtonStyle

from dueutil.appcommands.context import must_exist
from dueutil.appcommands.interactions.buttons import CommandView

STEP_TIMEOUT = 120


class RideTheBusInteraction(CommandView):
    """
    The buttons of one ride the bus step. value is the chosen answer in lowercase, or None when the ride stops.

    Args:
        command_interaction: The interaction of the command that started the game.
        choices: The answers of the step.
    """

    def __init__(self, command_interaction: discord.Interaction, choices: Iterable[str]):
        super().__init__(command_interaction, STEP_TIMEOUT)
        self.value: str | None = None

        for choice in choices:
            self.add_item(ChoiceButton(choice))

    def allow_stopping(self):
        self.add_item(StopButton())


class ChoiceButton(ui.Button[RideTheBusInteraction]):
    def __init__(self, choice: str):
        super().__init__(label=choice, style=ButtonStyle.primary)
        self._choice = choice.lower()

    async def callback(self, interaction: discord.Interaction):
        view = must_exist(self.view, "view")
        view.value = self._choice
        await interaction.response.defer()
        view.stop()


class StopButton(ui.Button[RideTheBusInteraction]):
    def __init__(self):
        super().__init__(label="Stop", style=ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction):
        view = must_exist(self.view, "view")
        view.value = None
        await interaction.response.defer()
        view.stop()
