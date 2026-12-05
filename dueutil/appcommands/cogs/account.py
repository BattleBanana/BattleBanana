import asyncio
import json

import discord
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import permissions, util
from dueutil.appcommands import checks
from dueutil.appcommands.context import author_player, context, guild_member, must_exist
from dueutil.appcommands.interactions.confirm import confirm
from dueutil.game import players, stats
from dueutil.permissions import Permission

TRANSFER_COOLDOWN = 604800
ATTRIBUTES_NOT_TRANSFERRED = (
    "inventory",
    "quests",
    "equipped",
    "received_wagers",
    "awards",
    "team",
    "donor",
    "quest_spawn_build_up",
)
WELCOME_COLOUR = 0xFEE761

RESET_WARNING = "This will **__permanently__** reset your user!"
DELETE_WARNING = "This will **__permanently__** delete your account!"
TRANSFER_WARNING = "Transferring your data will override your current data, assuming you have any, on TheelUtil!"
TOP_DOG_CANNOT_OPT_OUT = ":dog: You cannot opt out while you're top dog!\nPass on the title before you leave us!"
ALREADY_OPTED_OUT_EVERYWHERE = "You've already opted out everywhere!"
GLOBAL_OPTOUT_OVERRIDES = "However this is overridden by your global optout.\nTo optin everywhere to ``/account optin``"


class Account(commands.Cog):
    """The slash commands that manage your BattleBanana account."""

    account = app_commands.Group(name="account", description="Manage your BattleBanana account.", guild_only=True)

    @checks.requires(Permission.DISCORD_USER)
    @account.command(extras={checks.LEGACY_EXTRA: "createaccount"})
    async def create(self, interaction: discord.Interaction):
        """
        Create your account to start your BattleBanana adventure

        /account create
        """

        ctx = await context(interaction)
        try:
            player = players.create_player(guild_member(ctx))
        except players.PlayerAlreadyExists:
            await ctx.send("You are already registered", ephemeral=True)

            return

        player.save()
        stats.increment_stat(stats.Stat.NEW_PLAYERS_JOINED)

        await util.reply(ctx, "Your account has been created!", embed=_welcome_embed())

    @checks.requires(Permission.PLAYER)
    @account.command(extras={checks.LEGACY_EXTRA: "resetme"})
    async def reset(self, interaction: discord.Interaction):
        """
        Resets all your stats & any customization.

        /account reset

        This cannot be reversed!
        """

        ctx = await context(interaction)
        if not await confirm(ctx, RESET_WARNING):
            return

        player = author_player(ctx)
        player.reset(ctx.author)
        await util.reply(ctx, "Your user has been reset.")

    @checks.requires(Permission.PLAYER)
    @account.command(extras={checks.LEGACY_EXTRA: "deleteme"})
    async def delete(self, interaction: discord.Interaction):
        """
        Deletes all your stats & any customization.

        /account delete

        This cannot be reversed!
        """

        ctx = await context(interaction)
        if not await confirm(ctx, DELETE_WARNING):
            return

        players.delete_player(author_player(ctx))

        await util.reply(ctx, "Your account has been deleted.")

    @checks.requires(Permission.DISCORD_USER)
    @account.command(extras={checks.LEGACY_EXTRA: "optout"})
    async def optout(self, interaction: discord.Interaction):
        """
        Optout of BattleBanana.

        /account optout

        When you opt out:
            You don't get quests or exp.
            Other players can't use you in commands.
            You lose access to all "game" commands.

        Guild admins (that opt out) still have access to admin commands.

        (This applies to all servers with BattleBanana)
        """

        ctx = await context(interaction)
        player = _registered_player(ctx)

        if not player.is_playing():
            await ctx.send(
                ALREADY_OPTED_OUT_EVERYWHERE + "\nYou can join the fun again with ``/account optin``.", ephemeral=True
            )

            return

        if player.is_top_dog():
            await ctx.send(TOP_DOG_CANNOT_OPT_OUT, ephemeral=True)

            return

        current_permission = permissions.get_special_permission(ctx.author)
        if current_permission >= Permission.BANANA_MOD:
            raise util.BattleBananaException(
                ctx.channel, "You cannot optout everywhere and stay a BattleBanana mod or admin!"
            )

        permissions.give_permission(ctx.author, Permission.DISCORD_USER)
        await util.reply(
            ctx,
            ":ok_hand: You've opted out of BattleBanana everywhere.\n"
            + "You won't get exp, quests, and other players can't use you in commands.",
        )

    @checks.requires(Permission.DISCORD_USER)
    @account.command(extras={checks.LEGACY_EXTRA: "optin"})
    async def optin(self, interaction: discord.Interaction):
        """
        Optin to BattleBanana.

        /account optin

        (This applies to all servers with BattleBanana)
        """

        ctx = await context(interaction)
        player = _registered_player(ctx)

        is_opted_out_here = not player.is_playing(ctx.author, local=True)

        if not player.is_playing():
            permissions.give_permission(ctx.author, Permission.PLAYER)
            local_optout_note = " (does not override your guild level optout)" if is_opted_out_here else ""
            await util.reply(ctx, "You've opted in everywhere" + local_optout_note + "!\nGlad to have you back.")

            return

        if is_opted_out_here:
            await ctx.send(
                "You've only opted out on this guild!\nTo optin here do ``/account optinhere``", ephemeral=True
            )

            return

        await ctx.send("You've already opted in everywhere!", ephemeral=True)

    @checks.requires(Permission.DISCORD_USER)
    @account.command(extras={checks.LEGACY_EXTRA: "optouthere"})
    async def optouthere(self, interaction: discord.Interaction):
        """
        Optout of BattleBanana on the guild you run the command.

        /account optouthere

        This has the same effect as /account optout but is local.
        """

        ctx = await context(interaction)
        player = _registered_player(ctx)

        if not player.is_playing():
            await ctx.send(ALREADY_OPTED_OUT_EVERYWHERE, ephemeral=True)

            return

        if not player.is_playing(ctx.author, local=True):
            await ctx.send(
                "You've already opted out on this sever!\nJoin the fun over here do ``/account optinhere``",
                ephemeral=True,
            )

            return

        optout_role = util.get_role_by_name(must_exist(ctx.guild, "guild"), gconf.OPTOUT_ROLE)
        if optout_role is None:
            await ctx.send(
                "There is no optout role on this guild!\nAsk an admin to run ``/server setuproles``",
                ephemeral=True,
            )

            return

        if player.is_top_dog():
            await ctx.send(TOP_DOG_CANNOT_OPT_OUT, ephemeral=True)

            return

        await guild_member(ctx).add_roles(optout_role)
        await util.reply(
            ctx,
            ":ok_hand: You've opted out of BattleBanana on this guild!\n"
            + "You won't get exp, quests or be able to use commands here.",
        )

    @checks.requires(Permission.DISCORD_USER)
    @account.command(extras={checks.LEGACY_EXTRA: "optinhere"})
    async def optinhere(self, interaction: discord.Interaction):
        """
        Optin to BattleBanana on a guild.

        /account optinhere
        """

        ctx = await context(interaction)
        player = _registered_player(ctx)

        is_opted_out_everywhere = not player.is_playing()

        optout_role = util.get_role_by_name(must_exist(ctx.guild, "guild"), gconf.OPTOUT_ROLE)
        if optout_role is not None and not player.is_playing(ctx.author, local=True):
            await guild_member(ctx).remove_roles(optout_role)
            global_optout_note = GLOBAL_OPTOUT_OVERRIDES if is_opted_out_everywhere else ""
            await util.reply(ctx, "You've opted in on this guild!\n" + global_optout_note)

            return

        if is_opted_out_everywhere:
            await ctx.send(
                "You've opted out of BattleBanana everywhere!\nTo use BattleBanana do ``/account optin``",
                ephemeral=True,
            )

            return

        await ctx.send("You've not opted out on this guild.", ephemeral=True)

    @checks.requires(Permission.PLAYER)
    @checks.cooldown(TRANSFER_COOLDOWN, "You can transfer your data again **[COOLDOWN]**!", save=True)
    @account.command(extras={checks.LEGACY_EXTRA: "transferdata"})
    async def transferdata(self, interaction: discord.Interaction):
        """
        Sends your stats to TheelUtil, replacing your data there.

        /account transferdata

        You can use this command once every 7 days!
        """

        ctx = await context(interaction)
        if not await confirm(ctx, TRANSFER_WARNING):
            checks.release_cooldown(interaction)

            return

        writer = await _send_transferable_data(interaction.extras[checks.PLAYER_EXTRA])
        checks.persist_cooldown(interaction)
        await util.reply(ctx, "Your data has been sent! It should appear on the other bot within a few seconds!")
        writer.close()
        await writer.wait_closed()

    @checks.requires(Permission.PLAYER)
    @account.command(extras={checks.LEGACY_EXTRA: "hidemyweapon"})
    async def hideweapon(self, interaction: discord.Interaction):
        """
        Hides your weapon, or shows it again.

        /account hideweapon
        """

        ctx = await context(interaction)
        player = author_player(ctx)

        player.weapon_hidden = not player.weapon_hidden
        player.save()

        await util.reply(
            ctx, "Your weapon is now hidden!" if player.weapon_hidden else "Your weapon is not hidden anymore!"
        )

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "battlename"})
    @app_commands.guild_only()
    @app_commands.describe(name="Your new name. Leave it empty to use your Discord name.")
    async def battlename(self, interaction: discord.Interaction, name: str | None = None):
        """
        Sets your name in BattleBanana.

        /battlename (name)

        To reset your name to your discord name run the
        command with no arguments
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        player.name = ctx.author.name if name is None else _valid_battle_name(ctx, name)
        player.save()
        await util.reply(ctx, f"Your battle name has been set to **{player.name_clean}**!")

    @checks.requires(Permission.PLAYER)
    @app_commands.command(extras={checks.LEGACY_EXTRA: "mylimit"})
    @app_commands.guild_only()
    async def limit(self, interaction: discord.Interaction):
        """
        Shows the weapon price you're limited to.

        /limit
        """

        ctx = await context(interaction)
        player = author_player(ctx)
        await util.reply(
            ctx,
            "You're currently limited to weapons with a value up to"
            + f"**{util.format_number(player.item_value_limit, money=True, full_precision=True)}**!",
        )


def _registered_player(ctx: commands.Context) -> players.Player:
    player = players.find_player(ctx.author.id)
    if player is None:
        raise checks.Refusal(checks.ACCOUNT_REQUIRED)

    return player


def _welcome_embed() -> discord.Embed:
    embed = discord.Embed(title="Welcome to BattleBanana!", color=WELCOME_COLOUR)
    embed.add_field(
        name="How to play?",
        value="We have an extensive guide on how to play BattleBanana.\n"
        "You can find it at <https://battlebanana.xyz/howto>",
    )
    embed.add_field(
        name="How to get started?", value="You can find a list of all commands at <https://battlebanana.xyz/commands>"
    )
    embed.add_field(
        name="Need more help?",
        value=(
            "You can join our support server at <https://battlebanana.xyz/support>"
            + "and we'll be more than happy to help you out!"
        ),
    )
    embed.set_footer(text="BattleBanana - Created by @DeveloperAnonymous")

    return embed


async def _send_transferable_data(player: players.Player) -> asyncio.StreamWriter:
    _, writer = await asyncio.open_connection(
        gconf.other_configs["connectionIP"], gconf.other_configs["connectionPort"]
    )
    writer.write(json.dumps(_transferable_data(player)).encode())
    await writer.drain()

    return writer


def _transferable_data(player: players.Player) -> dict:
    return {attribute: value for attribute, value in player if attribute not in ATTRIBUTES_NOT_TRANSFERRED}


def _valid_battle_name(ctx: commands.Context, name: str) -> str:
    name_length_range = players.Player.NAME_LENGTH_RANGE
    if len(name) not in name_length_range:
        raise util.BattleBananaException(
            ctx.channel,
            f"Battle name must be between **{min(name_length_range)}-{max(name_length_range)}** characters long!",
        )

    return util.filter_string(name)


async def setup(bot: commands.Bot):
    await bot.add_cog(Account())
