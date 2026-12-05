from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import discord
from discord import app_commands, ui

from dueutil.appcommands import errors
from dueutil.appcommands.images import INVALID_IMAGE_WARNING
from dueutil.game import quests, weapons
from dueutil.game.helpers import imagehelper

EDIT_MODAL_TIMEOUT = 900
IMAGE_PROPERTY = "image"


class EditModal(ui.Modal):
    """
    A form pre-filled with the current values of what a slash command edits.

    Args:
        command: The slash command that opens the form.
        title: The title of the form.
        apply: Called with the interaction of the submitted form and the fields its user changed.
    """

    def __init__(
        self,
        command: app_commands.Command,
        title: str,
        apply: Callable[[discord.Interaction, dict[str, str]], Awaitable[None]],
    ):
        super().__init__(title=title, timeout=EDIT_MODAL_TIMEOUT)
        self._command = command
        self._apply = apply
        self._fields: dict[str, ui.TextInput] = {}

    def add_field(self, name: str, label: str, current_value: str):
        self._add_input(name, label, ui.TextInput(default=current_value))

    def add_paragraph_field(self, name: str, label: str, current_value: str, max_length: int):
        paragraph = ui.TextInput(default=current_value, style=discord.TextStyle.paragraph, max_length=max_length)
        self._add_input(name, label, paragraph)

    def _add_input(self, name: str, label: str, field: ui.TextInput):
        self._fields[name] = field
        self.add_item(ui.Label(text=label, component=field))

    async def on_submit(self, interaction: discord.Interaction, /):
        await self._apply(interaction, self._changed_values())

    async def on_error(self, interaction: discord.Interaction, error: Exception, /):
        await errors.on_component_error(interaction, error, f"/{self._command.qualified_name} → form")

    def _changed_values(self) -> dict[str, str]:
        return {name: field.value for name, field in self._fields.items() if field.value != field.default}


@dataclass(frozen=True)
class Edit:
    """
    What an edit command changed on a weapon or quest.

    results maps each changed property to what its user is told about it.
    new_image_url is the address the user gave, when the image is one of the changes.
    """

    edited: weapons.Weapon | quests.Quest
    heading: str
    results: dict[str, object]
    new_image_url: str | None


async def finish_edit(submission: discord.Interaction, edit: Edit):
    """Saves the edited weapon or quest and tells the user of the form what became of each property."""
    if edit.new_image_url is not None:
        await _reset_unusable_image(submission, edit, edit.new_image_url)

    edit.edited.save()
    await answer(submission, edit.heading + changes_report(edit.results))


def changes_report(results: dict[str, object]) -> str:
    return "".join(f"``{changed_property}`` → {result}\n" for changed_property, result in results.items())


async def answer(submission: discord.Interaction, message: str):
    if submission.response.is_done():
        await submission.followup.send(message)
    else:
        await submission.response.send_message(message)


async def _reset_unusable_image(submission: discord.Interaction, edit: Edit, new_image_url: str):
    await submission.response.defer()

    if await imagehelper.is_url_image(new_image_url):
        return

    edit.edited.image_url = edit.edited.DEFAULT_IMAGE
    edit.results[IMAGE_PROPERTY] = None
    await submission.followup.send(INVALID_IMAGE_WARNING)
