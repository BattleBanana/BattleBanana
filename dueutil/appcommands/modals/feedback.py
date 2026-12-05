from collections.abc import Awaitable, Callable

import discord
from discord import ui

from dueutil.appcommands import checks, errors
from dueutil.appcommands.context import slash_command

FEEDBACK_MODAL_TIMEOUT = 900
MAX_FEEDBACK_LENGTH = 900


class FeedbackModal(ui.Modal):
    """
    A form with one paragraph input, for feedback that can span several lines.

    Submitting the form uses the cooldown of the command that opened it; a submission that fails gives it back.

    Args:
        command_interaction: The interaction of the command that opens the form.
        title: The title of the form and of its input.
        send: Called with the interaction of the submitted form and the feedback typed into it.
    """

    def __init__(
        self,
        command_interaction: discord.Interaction,
        title: str,
        send: Callable[[discord.Interaction, str], Awaitable[None]],
    ):
        super().__init__(title=title, timeout=FEEDBACK_MODAL_TIMEOUT)
        self._command_interaction = command_interaction
        self._send = send
        self._feedback: ui.TextInput = ui.TextInput(style=discord.TextStyle.paragraph, max_length=MAX_FEEDBACK_LENGTH)
        self.add_item(ui.Label(text=title, component=self._feedback))

    async def on_submit(self, interaction: discord.Interaction, /):
        checks.retake_cooldown(self._command_interaction)

        try:
            await self._send(interaction, self._feedback.value)
        except Exception:
            checks.release_unsaved_cooldown(self._command_interaction)

            raise

        checks.persist_cooldown(self._command_interaction)

    async def on_error(self, interaction: discord.Interaction, error: Exception, /):
        command_name = slash_command(self._command_interaction).qualified_name

        await errors.on_component_error(interaction, error, f"/{command_name} → form")
