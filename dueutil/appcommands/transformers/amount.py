import discord
from discord import app_commands

from dueutil import commandtypes


class AmountTransformer(app_commands.Transformer):
    async def transform(self, interaction: discord.Interaction, value: str) -> int:
        amount = commandtypes.parse_int(value)
        if amount is False:
            raise ValueError(f"{value} is not an amount")

        return amount


class CountTransformer(app_commands.Transformer):
    async def transform(self, interaction: discord.Interaction, value: str) -> int:
        count = commandtypes.parse_count(value)
        if not count:
            raise ValueError(f"{value} is not a count")

        return count


Amount = app_commands.Transform[int, AmountTransformer]
Count = app_commands.Transform[int, CountTransformer]
