"""
The image addresses server admins give to their weapons and quests.
"""

from discord.ext import commands

from dueutil.game import quests, weapons
from dueutil.game.helpers import imagehelper

INVALID_IMAGE_WARNING = (
    ":warning: The image url provided does not seem to be correct!\n"
    + "The url must point directly to an image file such as <https://battlebanana.xyz/img/slime.png>."
)


async def give_checked_image(ctx: commands.Context, created: weapons.Weapon | quests.Quest, image_url: str | None):
    """
    Gives a new weapon or quest its image, or warns its creator that the address is unusable.

    The address is checked over the network, so call this after the command has replied.
    """
    if image_url is None:
        return

    if not await imagehelper.is_url_image(image_url):
        await ctx.send(INVALID_IMAGE_WARNING, ephemeral=True)

        return

    created.image_url = image_url
    created.save()
