import discord
from discord import app_commands

from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.context import slash_command
from dueutil.game import players
from dueutil.permissions import Permission

PLAYER_NOT_FOUND = "Player not found!"


class PlayerTransformer(app_commands.Transformer):
    """A user option resolved to a BattleBanana player."""

    @property
    def type(self) -> discord.AppCommandOptionType:
        return discord.AppCommandOptionType.user

    async def transform(self, interaction: discord.Interaction, user: discord.User) -> players.Player:
        player = players.find_player(user.id)
        if player is None or _is_hidden_from(interaction, player):
            raise util.BattleBananaException(interaction.channel, PLAYER_NOT_FOUND)

        return player


def _is_hidden_from(interaction: discord.Interaction, player: players.Player) -> bool:
    required = checks.required_permission(slash_command(interaction))

    # Passing the caller mirrors commandtypes.parse_player.
    return not player.is_playing(interaction.user) and required < Permission.BANANA_MOD


PlayerArg = app_commands.Transform[players.Player, PlayerTransformer]
