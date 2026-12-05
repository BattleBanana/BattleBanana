import re

import discord
from discord import app_commands

from dueutil import commandtypes, dbconn
from dueutil.appcommands.autocomplete import MAX_CHOICES, MINIMUM_LENGTH
from dueutil.game import teams


class TeamTransformer(app_commands.Transformer):
    """A team name option resolved to a team."""

    async def transform(self, interaction: discord.Interaction, value: str) -> teams.Team:
        team = commandtypes.parse_team(value)
        if team is False:
            raise ValueError(f"{value} is not a team")

        return team

    async def autocomplete(
        self, interaction: discord.Interaction, current: int | float | str
    ) -> list[app_commands.Choice[int | float | str]]:
        typed = str(current).lower()
        if len(typed) < MINIMUM_LENGTH:
            return []

        team_ids_starting_with_typed = {"_id": {"$regex": "^" + re.escape(typed)}}
        matching_teams = (
            dbconn.get_collection_for_object(teams.Team)
            .find(team_ids_starting_with_typed, {"_id": 1})
            .limit(MAX_CHOICES)
        )

        return [app_commands.Choice(name=team["_id"], value=team["_id"]) for team in matching_teams]


TeamArg = app_commands.Transform[teams.Team, TeamTransformer]
