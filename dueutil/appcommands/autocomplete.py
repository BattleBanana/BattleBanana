"""
The names slash commands suggest while their user types an option.
"""

from collections.abc import Iterable

from discord import app_commands

MINIMUM_LENGTH = 3
MAX_CHOICES = 25


def name_choices(names: Iterable[str], current: str) -> list[app_commands.Choice[str]]:
    if len(current) < MINIMUM_LENGTH:
        return []

    typed = current.lower()
    matching_names = dict.fromkeys(name for name in names if typed in name.lower())

    return [app_commands.Choice(name=name, value=name) for name in list(matching_names)[:MAX_CHOICES]]
