from collections.abc import Awaitable, Callable

import discord
from discord import app_commands

from dueutil.appcommands.modals.edit import IMAGE_PROPERTY, EditModal
from dueutil.game import weapons

MESSAGE_PROPERTY = "message"
RANGED_PROPERTY = "ranged"
ICON_PROPERTY = "icon"


class WeaponEditModal(EditModal):
    """
    The form of /weapon edit, pre-filled with the current values of the weapon.

    Args:
        command: The slash command that opens the form.
        weapon: The weapon to edit.
        apply: Called with the interaction of the submitted form and the properties its user changed.
    """

    def __init__(
        self,
        command: app_commands.Command,
        weapon: weapons.Weapon,
        apply: Callable[[discord.Interaction, dict[str, str]], Awaitable[None]],
    ):
        super().__init__(command, f"Edit {weapon.name}", apply)
        self.add_field(MESSAGE_PROPERTY, "Hit message", weapon.hit_message)
        self.add_field(RANGED_PROPERTY, "Ranged (true or false)", str(not weapon.melee).lower())
        self.add_field(ICON_PROPERTY, "Icon", weapon.icon)
        self.add_field(IMAGE_PROPERTY, "Image URL", weapon.image_url)
