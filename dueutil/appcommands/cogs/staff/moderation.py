from dataclasses import dataclass

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import blacklist, dbconn, permissions, util
from dueutil.appcommands import checks
from dueutil.appcommands.cogs.staff import groups
from dueutil.appcommands.context import context
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.game import awards, emojis, players
from dueutil.permissions import Permission

BANS_PER_PAGE = 10
BANNED_RECORDS = {"permission": "banned"}
PERMISSION_LEVELS = [
    app_commands.Choice(name=permission.value[1], value=level)
    for level, permission in enumerate(permissions.permissions, start=1)
]


@dataclass(frozen=True)
class StaffAward:
    """The award a player holds for as long as they have a staff permission."""

    permission: Permission
    award_id: str
    text: str
    rank: str


STAFF_AWARDS = (
    StaffAward(Permission.BANANA_MOD, "Mod", "Become an mod!", "mod"),
    StaffAward(Permission.BANANA_ADMIN, "Admin", "Become an admin!", "admin"),
)


class ModerationCommands(commands.Cog):
    """The /staff moderation commands: bans, permissions, the blacklist and cooldowns."""

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "ban"})
    @app_commands.describe(player="The player to ban from BattleBanana.")
    async def ban(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Bans a player from BattleBanana.

        /staff moderation ban @player
        """

        ctx = await context(interaction)
        if permissions.get_special_permission(ctx.author) <= permissions.get_special_permission(player):
            raise util.BattleBananaException(
                ctx.channel, "You cannot ban someone with a higher or equal permission level to you!"
            )

        permissions.give_permission(player.to_member(ctx.guild), Permission.BANNED)
        await util.reply(ctx, emojis.MACBAN + " **" + player.name_clean + "** banned!")
        await util.duelogger.concern(f"**{player.name_clean}** has been banned! ({player.id})")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "unban"})
    @app_commands.describe(player="The player to unban.")
    async def unban(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Lifts the ban of a player.

        /staff moderation unban @player
        """

        ctx = await context(interaction)

        member = player.to_member(ctx.guild)
        if not permissions.has_special_permission(member, Permission.BANNED):
            await util.reply(ctx, f"**{player.name_clean}** is not banned...")

            return

        permissions.give_permission(member, Permission.PLAYER)
        await util.reply(ctx, f":unicorn: **{player.name_clean}** has been unbanned!")
        await util.duelogger.info(f"**{player.name_clean}** has been unbanned ({player.id})")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "bans"})
    @app_commands.describe(page="The page to start on.")
    async def bans(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        Lists the banned players.

        /staff moderation bans (page)
        """

        ctx = await context(interaction)
        ban_pages = Pages(_bans_page, page_count(_ban_count(), BANS_PER_PAGE))

        first_page_index = page - 1
        if first_page_index >= ban_pages.count:
            raise util.BattleBananaException(ctx.channel, "Page not found")

        await paginate(ctx, ban_pages, first_page_index)

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "setpermlevel"})
    @app_commands.describe(player="The player whose permission is set.", level="The permission to give.")
    @app_commands.choices(level=PERMISSION_LEVELS)
    async def setpermlevel(self, interaction: discord.Interaction, player: PlayerArg, level: int):
        """
        Sets the BattleBanana permission of a player.

        /staff moderation setpermlevel @player (level)
        """

        ctx = await context(interaction)
        if permissions.get_special_permission(ctx.author) <= permissions.get_special_permission(player):
            raise util.BattleBananaException(
                ctx.channel,
                "You cannot change the permissions for someone with a higher or equal permission level to you!",
            )

        member = player.to_member(ctx.guild)

        permission = permissions.permissions[level - 1]
        if not permissions.has_permission(ctx.author, permission):
            raise util.BattleBananaException(ctx.channel, "You do not have permission to set this permission")

        permissions.give_permission(member, permission)
        await util.reply(ctx, f"**{player.name_clean}** permission level set to ``{permission.value[1]}``.")
        await _update_staff_awards(ctx, player, permission)

        if permission == Permission.BANANA_OWNER:
            await util.duelogger.info(f"**{player.name_clean}** is now a BattleBanana Owner! ({player.id})")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "block"})
    @app_commands.describe(user="The user to blacklist.", reason="Why the user is blacklisted.")
    async def block(self, interaction: discord.Interaction, user: discord.User, reason: str):
        """
        Blocks a user from BattleBanana.

        /staff moderation block @user (reason)

        The user is ignored by the on_message event and refused by slash commands.
        """

        ctx = await context(interaction)

        if blacklist.find(user.id):
            raise util.BattleBananaException(ctx.channel, "This member is already blacklisted!")

        blacklist.add(user.id, reason)
        await util.reply(ctx, "The user has been blacklisted!")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "unblock"})
    @app_commands.describe(user="The user to take off the blacklist.")
    async def unblock(self, interaction: discord.Interaction, user: discord.User):
        """
        Takes a user off the blacklist.

        /staff moderation unblock @user
        """

        ctx = await context(interaction)

        if not blacklist.find(user.id):
            raise util.BattleBananaException(ctx.channel, "This member is not blacklisted!")

        blacklist.remove(user.id)
        await util.reply(ctx, "The user has been unblacklisted!")

    @checks.requires(Permission.BANANA_OWNER)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "cooldownreset"})
    @app_commands.describe(
        player="The player whose cooldowns are reset.",
        cooldown="The cooldown to reset. Leave it empty to reset all.",
    )
    async def cooldownreset(self, interaction: discord.Interaction, player: PlayerArg, cooldown: str | None = None):
        """
        Resets one cooldown of a player, or all of them.

        /staff moderation cooldownreset @player (cooldown)

        /staff moderation showcooldown gives the names of the cooldowns.
        """

        ctx = await context(interaction)

        if cooldown is None:
            player.command_rate_limits = {}
        elif cooldown in player.command_rate_limits:
            player.command_rate_limits.pop(cooldown)
        else:
            raise util.BattleBananaException(ctx.channel, "Invalid cooldown")

        player.save()
        await util.reply(ctx, "The target player's cooldowns have been reset!")

    @checks.requires(Permission.BANANA_OWNER)
    @groups.moderation.command(extras={checks.LEGACY_EXTRA: "showcooldown"})
    @app_commands.describe(player="The player whose cooldowns are shown.")
    async def showcooldown(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Shows the cooldowns a player has running or used.

        /staff moderation showcooldown @player
        """

        ctx = await context(interaction)
        await util.reply(ctx, str(list(player.command_rate_limits)))


def _ban_count() -> int:
    return dbconn.conn()["permissions"].count_documents(BANNED_RECORDS)


def _bans_page(page_index: int) -> Page:
    bans_embed = discord.Embed(title="Ban list", type="rich", color=gconf.DUE_COLOUR)
    banned = dbconn.conn()["permissions"].find(BANNED_RECORDS, {"_id": 1})
    banned_on_page = banned.skip(page_index * BANS_PER_PAGE).limit(BANS_PER_PAGE)
    ban_list = "".join(f"<@{record["_id"]}> ({record["_id"]})\n" for record in banned_on_page)

    bans_embed.add_field(name="There is what I collected about bad people:", value=ban_list or "Nobody is banned!")

    return Page(embed=bans_embed)


async def _update_staff_awards(ctx: commands.Context, player: players.Player, permission: Permission):
    for staff_award in STAFF_AWARDS:
        if permission == staff_award.permission:
            await _give_staff_award(ctx, player, staff_award)
        elif staff_award.award_id in player.awards:
            player.awards.remove(staff_award.award_id)


async def _give_staff_award(ctx: commands.Context, player: players.Player, staff_award: StaffAward):
    await awards.give_award(ctx.channel, player, staff_award.award_id, staff_award.text)
    await util.duelogger.info(f"**{player.name_clean}** is now a BattleBanana {staff_award.rank}! ({player.id})")
