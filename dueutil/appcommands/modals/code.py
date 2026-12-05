from collections.abc import Awaitable, Callable

import discord
from discord import app_commands, ui

from dueutil.appcommands import errors

CODE_MODAL_TIMEOUT = 900


class CodeModal(ui.Modal):
    """
    A form with one paragraph input, for code that does not fit a one-line option.

    Args:
        command: The slash command that opens the form.
        run: Called with the interaction of the submitted form and the code typed into it.
    """

    def __init__(self, command: app_commands.Command, run: Callable[[discord.Interaction, str], Awaitable[None]]):
        super().__init__(title=f"/{command.qualified_name}", timeout=CODE_MODAL_TIMEOUT)
        self._command = command
        self._run = run
        self._code: ui.TextInput = ui.TextInput(style=discord.TextStyle.paragraph)
        self.add_item(ui.Label(text="Code", component=self._code))

    async def on_submit(self, interaction: discord.Interaction, /):
        await self._run(interaction, self._code.value)

    async def on_error(self, interaction: discord.Interaction, error: Exception, /):
        await errors.on_component_error(interaction, error, f"/{self._command.qualified_name} → code form")
