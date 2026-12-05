import discord
from discord import ui
from discord.enums import ButtonStyle

from dueutil.appcommands.interactions.buttons import CommandView, timeout_within_token

TURN_TIMEOUT = 120
HIT = "hit"
STAND = "stand"


class BlackjackInteraction(CommandView):
    """
    The buttons of one blackjack turn. A turn nobody answers is a stand.

    Args:
        command_interaction: The interaction of the command that started the game.
    """

    def __init__(self, command_interaction: discord.Interaction):
        super().__init__(command_interaction, timeout_within_token(command_interaction, TURN_TIMEOUT))
        self.value = STAND

    @ui.button(label="Hit", style=ButtonStyle.primary)
    async def hit(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.defer()
        self.value = HIT
        self.stop()

    @ui.button(label="Stand", style=ButtonStyle.primary)
    async def stand(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.defer()
        self.value = STAND
        self.stop()
