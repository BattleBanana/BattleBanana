import discord
from discord import ui
from discord.enums import ButtonStyle
from discord.ext import commands

from dueutil import util
from dueutil.appcommands.context import must_exist
from dueutil.appcommands.interactions.buttons import CommandView, remove_buttons

DEFAULT_TIMEOUT = 10


class ConfirmInteraction(CommandView):
    """
    A view that asks the user to confirm an action.

    Args:
        command_interaction: The interaction of the command that asks.
    """

    def __init__(self, command_interaction: discord.Interaction):
        super().__init__(command_interaction, DEFAULT_TIMEOUT)
        self.confirmed = False

    @ui.button(label="Confirm", style=ButtonStyle.green)
    async def confirm(self, interaction: discord.Interaction, _: ui.Button):
        self.confirmed = True
        await interaction.response.send_message("Gotcha! Doing it chief.", ephemeral=True)
        self.stop()

    @ui.button(label="Cancel", style=ButtonStyle.red)
    async def cancel(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.send_message("Understood! I won't do it.", ephemeral=True)
        self.stop()


async def confirm(ctx: commands.Context, warning: str) -> bool:
    """The slash version of commands.require_cnf: resolves to whether the author confirmed."""
    view = ConfirmInteraction(must_exist(ctx.interaction, "interaction"))
    message = await util.reply(ctx, f"Are you sure?! {warning}", view=view)

    await view.wait()
    await remove_buttons(message)

    return view.confirmed
