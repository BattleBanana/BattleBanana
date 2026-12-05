from dataclasses import dataclass
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import util
from dueutil.appcommands import checks
from dueutil.appcommands.context import guild_channel, must_exist
from dueutil.appcommands.modals.feedback import FeedbackModal
from dueutil.permissions import Permission
from dueutil.trello import TrelloClient

FEEDBACK_COOLDOWN = 300
SUGGESTION_LABEL = "Suggestion"
EMPTY_FEEDBACK = "There is nothing to send!"

TRELLO_CLIENT = TrelloClient(api_key=gconf.trello_api_key, api_token=gconf.trello_api_token)


@dataclass(frozen=True)
class FeedbackKind:
    """A kind of feedback players send: its name in a sentence, and the Trello list its cards go to."""

    name: str
    trello_list: str


BUG_REPORT = FeedbackKind("bug report", "bugs")
SUGGESTION = FeedbackKind("suggestion", "suggestions")


class Feedback(commands.Cog):
    """The slash commands to tell the BattleBanana team about bugs and ideas."""

    @checks.requires(Permission.DISCORD_USER)
    @checks.cooldown(FEEDBACK_COOLDOWN, ":cold_sweat: Please don't submit anymore reports (for a few minutes)!")
    @app_commands.command(extras={checks.LEGACY_EXTRA: "bugreport"})
    @app_commands.guild_only()
    async def bugreport(self, interaction: discord.Interaction):
        """
        Leaves a bug report on the official BattleBanana server and trello.

        /bugreport

        Opens a form to type the report into.
        """

        await _open_form(interaction, "Bug report", BUG_REPORT)

    @checks.requires(Permission.DISCORD_USER)
    @checks.cooldown(FEEDBACK_COOLDOWN, ":hushed: Please no more suggestions (for a few minutes)!")
    @app_commands.command(extras={checks.LEGACY_EXTRA: "suggest"})
    @app_commands.guild_only()
    async def suggest(self, interaction: discord.Interaction):
        """
        Leaves a suggestion on the official BattleBanana server and trello.

        /suggest

        Opens a form to type the suggestion into.
        """

        await _open_form(interaction, "Suggestion", SUGGESTION)


async def _open_form(interaction: discord.Interaction, title: str, kind: FeedbackKind):
    """Opens the feedback form. The cooldown is only used once the form is submitted, so it is given back here."""
    await interaction.response.send_modal(FeedbackModal(interaction, title, partial(_send_feedback, kind)))
    checks.release_cooldown(interaction)


async def _send_feedback(kind: FeedbackKind, submission: discord.Interaction, feedback: str):
    if feedback.strip() == "":
        raise util.BattleBananaException(submission.channel, EMPTY_FEEDBACK)

    await submission.response.defer()
    author = submission.user
    guild = must_exist(submission.guild, "guild")
    channel = guild_channel(submission)

    trello_link = await TRELLO_CLIENT.add_card(
        board_url=gconf.trello_board,
        name=feedback,
        desc=f"Automated {kind.name} added by BattleBanana\nAuthor: {author} (id {author.id})",
        list_name=kind.trello_list,
        # The prefix twins give every card the suggestion label, bug reports included.
        labels=["automated", SUGGESTION_LABEL],
    )
    filed_feedback = f"{feedback}\n\n[Trello card]({trello_link})"

    receipt = _feedback_embed(author, kind, filed_feedback)
    receipt.add_field(name=guild.name, value=guild.id)
    receipt.add_field(name=channel.name, value=channel.id)
    receipt.set_footer(text="Sent at " + util.pretty_time())
    await submission.followup.send(f":mailbox_with_mail: Sent! You can view your {kind.name} here: <{trello_link}>")
    await submission.followup.send(embed=receipt)

    log_entry = _feedback_embed(author, kind, filed_feedback)
    log_entry.add_field(name=guild.name, value=guild.id)
    log_entry.add_field(name="author", value=author.id)
    log_entry.set_footer(text="Received at " + util.pretty_time())
    # The prefix twins log every kind of feedback to the feedback channel, bug reports included.
    await util.say(gconf.feedback_channel, embed=log_entry)


def _feedback_embed(author: discord.User | discord.Member, kind: FeedbackKind, filed_feedback: str) -> discord.Embed:
    feedback_embed = discord.Embed(color=gconf.DUE_COLOUR)
    feedback_embed.set_author(name=str(author), icon_url=author.display_avatar.url)
    feedback_embed.add_field(name=kind.name.title(), value=filed_feedback, inline=False)

    return feedback_embed


async def setup(bot: commands.Bot):
    await bot.add_cog(Feedback())
