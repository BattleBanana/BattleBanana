from collections.abc import Callable
from functools import partial
from typing import Any

import discord
import jsonpickle
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import commandtypes, dbconn, util
from dueutil.appcommands import checks
from dueutil.appcommands.context import author_player, context, must_be_stored, must_exist, slash_command
from dueutil.appcommands.interactions.pagination import Page, Pages, page_count, paginate, start_page_index
from dueutil.appcommands.items import MORE_ON_THE_NEXT_PAGE
from dueutil.appcommands.modals.edit import answer, changes_report
from dueutil.appcommands.modals.team import (
    DESCRIPTION_PROPERTY,
    LEVEL_PROPERTY,
    MAX_DESCRIPTION_LENGTH,
    RECRUITING_PROPERTY,
    TeamEditModal,
)
from dueutil.appcommands.transformers.player import PlayerArg
from dueutil.appcommands.transformers.team import TeamArg
from dueutil.game import players, teams
from dueutil.game.helpers import misc
from dueutil.permissions import Permission

TEAM_NAME_LENGTHS = range(4, 33)
MIN_TEAM_LEVEL = 1
TEAMS_PER_PAGE = 5
PENDINGS_PER_PAGE = 10

DEFAULT_DESCRIPTION = "This is a new and awesome team!"
NOT_IN_TEAM = "You are not in a team!"
ALREADY_IN_TEAM = "You are already in a team!"
NOT_IN_YOUR_TEAM = "This player is not in your team!"
PENDING_NOT_FOUND = "Pending player not found!"
NO_TEAM_CHANGES = "You need to provide a valid property for the team!"


class Team(commands.Cog):
    """The slash commands about teams: yours, and the ones you can join."""

    team = app_commands.Group(name="team", description="Your team and the teams you can join.", guild_only=True)

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "createteam"})
    @app_commands.describe(
        name="The name of the team.",
        description="What your team is about.",
        recruiting="Whether players can join without an invite.",
        minimum_level="The lowest level a player needs to join.",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        name: str,
        description: str = DEFAULT_DESCRIPTION,
        recruiting: bool = True,
        minimum_level: app_commands.Range[int, MIN_TEAM_LEVEL] = MIN_TEAM_LEVEL,
    ):
        """
        Creates a team that you own.

        /team create name (description) (recruiting) (minimum level)
        """

        ctx = await context(interaction)

        owner = author_player(ctx)
        if _team_of(owner) is not None:
            raise util.BattleBananaException(ctx.channel, ALREADY_IN_TEAM)

        if len(name) not in TEAM_NAME_LENGTHS:
            raise util.BattleBananaException(ctx.channel, "Team Name must be between 4 and 32 characters")

        if len(description) > MAX_DESCRIPTION_LENGTH:
            raise util.BattleBananaException(
                ctx.channel, f"Description must not exceed {MAX_DESCRIPTION_LENGTH} characters!"
            )

        if name != util.filter_string(name):
            raise util.BattleBananaException(ctx.channel, "Invalid team name!")

        if teams.find_team(name.lower()):
            raise util.BattleBananaException(ctx.channel, "That team already exists!")

        teams.Team(owner, name, description, minimum_level, recruiting)

        await util.reply(ctx, f"Successfully created **{name}**!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "deleteteam"})
    async def delete(self, interaction: discord.Interaction):
        """
        Deletes your team.

        /team delete
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        own_team = _required_team(ctx.channel, player)
        if player.id != own_team.owner:
            raise util.BattleBananaException(ctx.channel, "You need to be the owner to delete the team!")

        name = own_team.name
        own_team.delete()

        await util.reply(ctx, f"**{name}** successfully deleted!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "teaminvite"})
    @app_commands.describe(player="The player to invite.")
    async def invite(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Invites a player to your team.

        /team invite @player

        NOTE: You cannot invite a player that is already in a team!
        """

        ctx = await context(interaction)

        inviter = author_player(ctx)
        if inviter == player:
            raise util.BattleBananaException(ctx.channel, "You cannot invite yourself!")

        own_team = _required_team(ctx.channel, inviter)

        if _team_of(player) is not None:
            raise util.BattleBananaException(ctx.channel, "This player is already in a team!")

        if not own_team.is_admin(inviter):
            raise util.BattleBananaException(ctx.channel, "You do not have permissions to send invites!")

        if inviter.team in player.team_invites:
            raise util.BattleBananaException(ctx.channel, "This player has already been invited to join your team!")

        player.team_invites.append(inviter.team)
        player.save()
        await util.reply(ctx, f":thumbsup: Invite has been sent to **{player.name}**!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "showinvites"})
    async def invites(self, interaction: discord.Interaction):
        """
        Shows all your team invites.

        /team invites
        """

        ctx = await context(interaction)
        player = author_player(ctx)

        invites_embed = discord.Embed(
            title="Displaying your team invites!",
            description="You were invited to join these teams!",
            type="rich",
            colour=gconf.DUE_COLOUR,
        )
        _forget_invites_of_deleted_teams(player)

        for team_id in player.team_invites:
            _add_invite_field(invites_embed, must_be_stored(teams.find_team(team_id), "inviting team"))

        if len(player.team_invites) == 0:
            invites_embed.add_field(name="No invites!", value="You do not have invites!")

        player.save()
        await util.reply(ctx, embed=invites_embed)

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "acceptinvite"})
    @app_commands.describe(team="The team that invited you.")
    async def accept(self, interaction: discord.Interaction, team: TeamArg):
        """
        Accepts a team invite.

        /team accept (team)
        """

        ctx = await context(interaction)

        player = author_player(ctx)
        if _team_of(player) is not None:
            raise util.BattleBananaException(ctx.channel, ALREADY_IN_TEAM)

        if team.id not in player.team_invites:
            raise util.BattleBananaException(ctx.channel, "Invite not found!")

        team.add_member(ctx, player)

        await util.reply(ctx, f"Successfully joined **{team}**!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "declineinvite"})
    @app_commands.describe(team="The team that invited you.")
    async def decline(self, interaction: discord.Interaction, team: TeamArg):
        """
        Declines a team invite cuz you're too good for it :sunglasses:

        /team decline (team)
        """

        ctx = await context(interaction)

        player = author_player(ctx)
        if team.id not in player.team_invites:
            raise util.BattleBananaException(ctx.channel, "Team not found!")

        player.team_invites.remove(team.id)
        player.save()
        await util.reply(ctx, f"Successfully deleted **{team.name}** invite!")

    @checks.requires(Permission.PLAYER)
    @checks.also_replaces("myteam")
    @team.command(extras={checks.LEGACY_EXTRA: "showteaminfo"})
    @app_commands.describe(team="The team to show. Leave it empty to show your own team.")
    async def info(self, interaction: discord.Interaction, team: TeamArg | None = None):
        """
        Shows the information of your team, or of another team!

        /team info (team)
        """

        ctx = await context(interaction)
        shown_team = team
        if shown_team is None:
            shown_team = _required_team(ctx.channel, author_player(ctx))

        await util.reply(ctx, embed=shown_team.get_info_embed())

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "promoteuser"})
    @app_commands.describe(player="The member to make an admin.")
    async def promote(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Promotes a member of your team to admin.

        /team promote @player

        An admin can invite and kick players from the team.

        NOTE: Only the owner can promote members!
        """

        ctx = await context(interaction)

        owner = author_player(ctx)
        if owner == player:
            raise util.BattleBananaException(ctx.channel, "You are not allowed to promote yourself!")

        own_team = _required_team(ctx.channel, owner)

        if player.team != owner.team:
            raise util.BattleBananaException(ctx.channel, NOT_IN_YOUR_TEAM)

        if owner.id != own_team.owner:
            raise util.BattleBananaException(ctx.channel, "You are not allowed to promote users! (You must be owner!)")

        own_team.add_admin(ctx, player)
        await util.reply(ctx, f"Successfully promoted **{player.get_name_possession_clean()}** as an **admin**!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "demoteuser"})
    @app_commands.describe(player="The admin to make a normal member.")
    async def demote(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Demotes an admin of your team to a normal member.

        /team demote @player

        NOTE: Only the owner can demote members!
        """

        ctx = await context(interaction)

        owner = author_player(ctx)
        if owner == player:
            raise util.BattleBananaException(ctx.channel, "There is no reason to demote yourself!")

        own_team = _required_team(ctx.channel, owner)

        if player.team != owner.team:
            raise util.BattleBananaException(ctx.channel, NOT_IN_YOUR_TEAM)

        if owner.id != own_team.owner:
            raise util.BattleBananaException(
                ctx.channel, "You are not allowed to demote members! (You must be the owner!)"
            )

        if player.id not in own_team.admins:
            raise util.BattleBananaException(ctx.channel, "This player is already a member!")

        own_team.remove_admin(ctx, player)
        await util.reply(ctx, f"**{player.name}** has been demoted to **Member**")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "teamkick"})
    @app_commands.describe(player="The member to kick.")
    async def kick(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Kicks a member from your team.

        /team kick @player

        You don't like him? Get rid of him!

        NOTE: Team owner & admin are able to kick users from their team!
            Admins cannot kick other admins or the owner.
            Only the owner can kick an admin.
        """

        ctx = await context(interaction)

        kicker = author_player(ctx)
        if kicker == player:
            raise util.BattleBananaException(ctx.channel, "There is no reason to kick yourself!")

        own_team = _required_team(ctx.channel, kicker)

        if _team_of(player) is None or player.team != kicker.team:
            raise util.BattleBananaException(ctx.channel, NOT_IN_YOUR_TEAM)

        if not own_team.is_admin(kicker):
            raise util.BattleBananaException(ctx.channel, "You must be an admin to use this command!")

        if own_team.is_admin(player) and kicker.id != own_team.owner:
            raise util.BattleBananaException(ctx.channel, "You must be the owner to kick this player from the team!")

        own_team.kick(ctx, player)
        await util.reply(ctx, f"Successfully kicked **{player.name}** from your team, adios amigos!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "leaveteam"})
    async def leave(self, interaction: discord.Interaction):
        """
        Leaves your team.

        /team leave

        NOTE: You can't leave a team if you are the owner!
        """

        ctx = await context(interaction)
        player = author_player(ctx)

        own_team = _team_of(player)
        if own_team is None:
            raise util.BattleBananaException(
                ctx.channel, "You are not in any team.. You can't leave the void.. *My void!* :smiling_imp:"
            )

        if own_team.owner == player.id:
            raise util.BattleBananaException(
                ctx.channel, "You cannot leave this team! If you want to disband it, use `/team delete`"
            )

        own_team.kick(ctx, player)
        await util.reply(ctx, "You successfully left your team!")

    @checks.requires(Permission.PLAYER)
    @team.command(name="list", extras={checks.LEGACY_EXTRA: "showteams"})
    @app_commands.describe(page="The page to start on.")
    async def list_teams(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        Lists all teams!

        /team list (page)
        """

        ctx = await context(interaction)
        team_records = list(dbconn.get_collection_for_object(teams.Team).find())
        team_pages = Pages(partial(_teams_page, team_records), page_count(len(team_records), TEAMS_PER_PAGE))

        await paginate(ctx, team_pages, start_page_index(ctx, team_pages, page))

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "jointeam"})
    @app_commands.describe(team="The team to join.")
    async def join(self, interaction: discord.Interaction, team: TeamArg):
        """
        Joins a team, or its pending list.

        /team join (team)
        """

        ctx = await context(interaction)

        player = author_player(ctx)
        if _team_of(player) is not None:
            raise util.BattleBananaException(ctx.channel, ALREADY_IN_TEAM)

        if player.level < team.level:
            raise util.BattleBananaException(
                ctx.channel, f"You must be level {team.level} or higher to join this team!"
            )

        if team.open or team.id in player.team_invites:
            team.add_member(ctx, player)
            await util.reply(ctx, f"You successfully joined **{team.name}**!")
        else:
            team.add_pending(ctx, player)
            await util.reply(ctx, f"You have been added to **{team.get_name_possession()}** pending list!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "editteam"})
    async def edit(self, interaction: discord.Interaction):
        """
        Changes the settings of your team.

        /team edit

        Opens a form with the minimum level, the recruiting and the description of your team.
        Change what you want and send it.
        """

        own_team = _administered_team(interaction)

        await interaction.response.send_modal(TeamEditModal(slash_command(interaction), own_team, _apply_team_edits))

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "showpendings"})
    @app_commands.describe(page="The page to start on.")
    async def pendings(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        """
        Lists the players pending to your team!

        /team pendings (page)
        """

        ctx = await context(interaction)
        own_team = _required_team(ctx.channel, author_player(ctx))
        pending_pages = Pages(partial(_pendings_page, own_team), page_count(len(own_team.pendings), PENDINGS_PER_PAGE))

        await paginate(ctx, pending_pages, start_page_index(ctx, pending_pages, page))

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "acceptpending"})
    @app_commands.describe(player="The pending player to accept.")
    async def approve(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Accepts a player pending to your team.

        /team approve @player
        """

        ctx = await context(interaction)
        own_team = _required_team(ctx.channel, author_player(ctx))

        if _team_of(player) is not None:
            raise util.BattleBananaException(ctx.channel, "This player found his favorite team already!")

        if not own_team.is_pending(player):
            raise util.BattleBananaException(ctx.channel, PENDING_NOT_FOUND)

        own_team.add_member(ctx, player)
        await util.reply(ctx, f"Accepted **{player.name}** in your team!")

    @checks.requires(Permission.PLAYER)
    @team.command(extras={checks.LEGACY_EXTRA: "declinepending"})
    @app_commands.describe(player="The pending player to turn down.")
    async def reject(self, interaction: discord.Interaction, player: PlayerArg):
        """
        Declines a player pending to your team.

        /team reject @player
        """

        ctx = await context(interaction)

        own_team = _required_team(ctx.channel, author_player(ctx))
        if not own_team.is_pending(player):
            raise util.BattleBananaException(ctx.channel, PENDING_NOT_FOUND)

        own_team.remove_pending(ctx, player)

        await util.reply(ctx, f"Removed **{player.name}** from pendings!")


def _team_of(player: players.Player) -> teams.Team | None:
    """Gives the team of a player. A player whose team was deleted is saved without it."""
    if player.team is None:
        return None

    team = teams.find_team(player.team)
    if team is None:
        player.team = None
        player.save()

    return team


def _required_team(channel: object, player: players.Player) -> teams.Team:
    team = _team_of(player)
    if team is None:
        raise util.BattleBananaException(channel, NOT_IN_TEAM)

    return team


def _administered_team(interaction: discord.Interaction) -> teams.Team:
    player = must_exist(players.find_player(interaction.user.id), "player")
    team = _required_team(interaction.channel, player)
    if not team.is_admin(player):
        raise util.BattleBananaException(interaction.channel, "You need to be an admin to change settings!")

    return team


def _forget_invites_of_deleted_teams(player: players.Player):
    player.team_invites = [team_id for team_id in player.team_invites if teams.find_team(team_id) is not None]


def _add_invite_field(invites_embed: discord.Embed, team: teams.Team):
    owner = must_be_stored(players.find_player(team.owner), "team owner")

    invites_embed.add_field(
        name=team.name,
        value=(
            f"**Owner:** {owner.name} ({owner.id})\n"
            + f"**Average level:** {team.average_level}\n"
            + f"**Members:** {len(team.members)}\n"
            + f"**Required Level:** {team.level}\n"
            + f"**Recruiting:** {"Yes" if team.open else "No"}"
        ),
        inline=False,
    )


def _teams_page(team_records: list[dict[str, Any]], page_index: int) -> Page:
    teams_embed = discord.Embed(
        title="There is the teams lists", description="Display all existant teams", type="rich", colour=gconf.DUE_COLOUR
    )

    first_index = page_index * TEAMS_PER_PAGE
    next_page_index = min(first_index + TEAMS_PER_PAGE, len(team_records))
    for index in range(first_index, next_page_index):
        # The prefix twin lists the teams one place late, starting with the last one; both keep the same order.
        _add_listed_team_field(teams_embed, _cached_team(team_records[index - 1]))

    has_next_page = next_page_index < len(team_records)
    teams_embed.set_footer(text=MORE_ON_THE_NEXT_PAGE if has_next_page else "That's all the teams!")

    return Page(embed=teams_embed)


def _cached_team(team_record: dict[str, Any]) -> teams.Team:
    team: teams.Team = jsonpickle.decode(team_record["data"])
    if team.id not in teams.teams:
        teams.teams[team.id] = team

    return team


def _add_listed_team_field(teams_embed: discord.Embed, team: teams.Team):
    owner = must_be_stored(players.find_player(team.owner), "team owner")

    teams_embed.add_field(
        name=team.name,
        value=(
            f"Owner: **{owner.name}** ({owner.id})\n"
            + f"Description: **{team.description}**\n"
            + f"Members: **{len(team.members)}**\n"
            + f"Average Level: **{team.average_level}**\n"
            + f"Required Level: **{team.level}**\n"
            + f"Recruiting: **{"Yes" if team.open else "No"}**"
        ),
        inline=False,
    )


def _pendings_page(team: teams.Team, page_index: int) -> Page:
    pendings_embed = discord.Embed(
        title=f"**{team.name}** pendings list",
        description="Displaying players pending to your team",
        type="rich",
        colour=gconf.DUE_COLOUR,
    )

    first_index = page_index * PENDINGS_PER_PAGE
    next_page_index = min(first_index + PENDINGS_PER_PAGE, len(team.pendings))
    for index in range(first_index, next_page_index):
        pending_player = must_be_stored(players.find_player(team.pendings[index]), "pending player")
        pendings_embed.add_field(name=str(index), value=f"{pending_player.name} ({pending_player.id})", inline=False)

    if len(pendings_embed.fields) == 0:
        pendings_embed.add_field(name="The list is empty!", value="Nobody is pending to your team!")

    has_next_page = next_page_index < len(team.pendings)
    pendings_embed.set_footer(text=MORE_ON_THE_NEXT_PAGE if has_next_page else "That's all the pendings!")

    return Page(embed=pendings_embed)


async def _apply_team_edits(submission: discord.Interaction, changes: dict[str, str]):
    team = _administered_team(submission)

    if len(changes) == 0:
        await submission.response.send_message(NO_TEAM_CHANGES, ephemeral=True)

        return

    results = {
        changed_property: TEAM_EDITS[changed_property](team, value) for changed_property, value in changes.items()
    }
    team.save()

    await answer(submission, "**Settings changed:**\n" + changes_report(results))


def _set_level(team: teams.Team, text: str) -> object:
    level = commandtypes.parse_int(text)
    if level is False:
        return "Must be a number!"

    if level < MIN_TEAM_LEVEL:
        return "Must be at least 1!"

    team.level = level

    return level


def _set_recruiting(team: teams.Team, answer_text: str) -> object:
    team.open = answer_text.lower() in misc.POSITIVE_BOOLS

    return str(team.open).lower()


def _set_description(team: teams.Team, description: str) -> object:
    team.description = description

    return description


TEAM_EDITS: dict[str, Callable[[teams.Team, str], object]] = {
    LEVEL_PROPERTY: _set_level,
    RECRUITING_PROPERTY: _set_recruiting,
    DESCRIPTION_PROPERTY: _set_description,
}


async def setup(bot: commands.Bot):
    await bot.add_cog(Team())
