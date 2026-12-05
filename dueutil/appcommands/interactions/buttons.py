from typing import Any

import discord
from discord import ui

from dueutil.appcommands import errors
from dueutil.appcommands.context import slash_command

NOT_YOUR_INTERACTION = "You cannot use this interaction!"
TOKEN_SAFETY_MARGIN = 30


class CommandView(ui.View):
    """
    A view with the buttons of one slash command.

    Only the user of the command can press them, and their errors go to the slash error handler.

    Args:
        command_interaction: The interaction of the command that sends the view.
        timeout: The seconds without a press after which the view stops.
    """

    def __init__(self, command_interaction: discord.Interaction, timeout: float):
        super().__init__(timeout=timeout)
        self._command_interaction = command_interaction

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self._command_interaction.user.id:
            return True

        await interaction.response.send_message(NOT_YOUR_INTERACTION, ephemeral=True)

        return False

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: ui.Item[Any], /):
        command_name = slash_command(self._command_interaction).qualified_name

        await errors.on_component_error(interaction, error, f"/{command_name} → {_item_name(item)}")


def timeout_within_token(command_interaction: discord.Interaction, timeout: float) -> float:
    """Shortens the timeout of a view, so it stops while the token of its command can still edit the message."""
    token_expires_in = (command_interaction.expires_at - discord.utils.utcnow()).total_seconds()

    return min(timeout, token_expires_in - TOKEN_SAFETY_MARGIN)


def _item_name(item: ui.Item[Any]) -> str:
    if isinstance(item, ui.Button) and item.label is not None:
        return item.label + " button"

    return type(item).__name__


async def remove_buttons(message: discord.Message):
    try:
        await message.edit(view=None)
    except discord.NotFound:
        # The message was deleted while its view was waiting, so there are no buttons left to remove.
        return
