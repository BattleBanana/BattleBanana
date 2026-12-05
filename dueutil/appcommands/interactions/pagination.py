import math
import time
from collections.abc import Callable
from dataclasses import dataclass

import discord
from discord import ui
from discord.enums import ButtonStyle
from discord.ext import commands

from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.context import must_exist
from dueutil.appcommands.interactions.buttons import CommandView, remove_buttons, timeout_within_token

PAGINATION_TIMEOUT = 120
PAGE_NOT_FOUND = "Page not found!"


@dataclass(frozen=True)
class Page:
    """What one page of a list shows."""

    content: str | None = None
    embed: discord.Embed | None = None
    file: discord.File | None = None

    @property
    def attachments(self) -> list[discord.File]:
        if self.file is None:
            return []

        return [self.file]


@dataclass(frozen=True)
class Pages:
    """
    A list split into pages. render takes the index of a page, starting at 0.

    seconds_between_turns makes the buttons wait between two pages that are slow to render.
    """

    render: Callable[[int], Page]
    count: int
    seconds_between_turns: float = 0


class PaginationInteraction(CommandView):
    """
    A view with the buttons to browse the pages of a list.

    Args:
        command_interaction: The interaction of the command that lists the pages.
        pages: The pages to browse.
        page_index: The index of the page shown first.
    """

    def __init__(self, command_interaction: discord.Interaction, pages: Pages, page_index: int):
        super().__init__(command_interaction, PAGINATION_TIMEOUT)
        self._pages = pages
        self._page_index = page_index
        self._last_turn_at = -math.inf
        self._disable_buttons_at_the_ends()

    @ui.button(label="Previous", style=ButtonStyle.grey)
    async def previous_page(self, interaction: discord.Interaction, _: ui.Button):
        await self._turn_to(interaction, self._page_index - 1)

    @ui.button(label="Next", style=ButtonStyle.grey)
    async def next_page(self, interaction: discord.Interaction, _: ui.Button):
        await self._turn_to(interaction, self._page_index + 1)

    async def _turn_to(self, interaction: discord.Interaction, page_index: int):
        self.timeout = timeout_within_token(self._command_interaction, PAGINATION_TIMEOUT)

        if time.monotonic() - self._last_turn_at < self._pages.seconds_between_turns:
            await interaction.response.send_message(checks.IMAGE_COOLDOWN_ERROR, ephemeral=True)

            return

        self._last_turn_at = time.monotonic()
        await self._show(interaction, page_index)

    async def _show(self, interaction: discord.Interaction, page_index: int):
        page = self._pages.render(page_index)
        self._page_index = page_index
        self._disable_buttons_at_the_ends()

        await interaction.response.edit_message(
            content=page.content, embed=page.embed, attachments=page.attachments, view=self
        )

    def _disable_buttons_at_the_ends(self):
        self.previous_page.disabled = self._page_index == 0
        self.next_page.disabled = self._page_index == self._pages.count - 1


def page_count(item_count: int, page_size: int) -> int:
    return max(1, math.ceil(item_count / page_size))


def start_page_index(ctx: commands.Context, pages: Pages, page_number: int) -> int:
    """Gives the index of the page a list starts on, and refuses a page number the list does not have."""
    if page_number > pages.count:
        raise util.BattleBananaException(ctx.channel, PAGE_NOT_FOUND)

    return page_number - 1


async def paginate(ctx: commands.Context, pages: Pages, first_page_index: int):
    """Replies with a page and, when the list has more, with the buttons to browse them."""
    page = pages.render(first_page_index)

    if pages.count == 1:
        await util.reply(ctx, page.content, embed=page.embed, file=page.file)

        return

    view = PaginationInteraction(must_exist(ctx.interaction, "interaction"), pages, first_page_index)
    message = await util.reply(ctx, page.content, embed=page.embed, file=page.file, view=view)

    await view.wait()
    await remove_buttons(message)
