from collections.abc import Awaitable, Callable

import discord
from discord import app_commands

from dueutil.appcommands.modals.edit import EditModal
from dueutil.game import quests

ATTACK_PROPERTY = "attack"
STRENGTH_PROPERTY = "strg"
ACCURACY_PROPERTY = "accy"
HP_PROPERTY = "hp"
SPAWN_PROPERTY = "spawn"

PERCENT = 100
SPAWN_CHANCE_DECIMALS = 2


class QuestEditModal(EditModal):
    """
    The form of /quest edit, pre-filled with the base stats and spawn chance of the quest.

    Args:
        command: The slash command that opens the form.
        quest: The quest to edit.
        apply: Called with the interaction of the submitted form and the properties its user changed.
    """

    def __init__(
        self,
        command: app_commands.Command,
        quest: quests.Quest,
        apply: Callable[[discord.Interaction, dict[str, str]], Awaitable[None]],
    ):
        super().__init__(command, f"Edit {quest.name}", apply)
        self.add_field(ATTACK_PROPERTY, "Base attack", str(quest.base_attack))
        self.add_field(STRENGTH_PROPERTY, "Base strength", str(quest.base_strg))
        self.add_field(ACCURACY_PROPERTY, "Base accuracy", str(quest.base_accy))
        self.add_field(HP_PROPERTY, "Base HP", str(quest.base_hp))
        self.add_field(
            SPAWN_PROPERTY, "Spawn chance (%)", str(round(quest.spawn_chance * PERCENT, SPAWN_CHANCE_DECIMALS))
        )
