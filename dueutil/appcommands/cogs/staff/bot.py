import asyncio
import os
import shlex
import subprocess
import textwrap
import time
import traceback
from collections.abc import Awaitable, Callable
from contextlib import redirect_stdout
from functools import partial
from io import StringIO
from typing import Any, Literal

import discord
import objgraph
from discord import app_commands
from discord.ext import commands

import generalconfig as gconf
from dueutil import appcommands, llm, loader, util
from dueutil.appcommands import checks, sync
from dueutil.appcommands.cogs.staff import groups
from dueutil.appcommands.context import author_player, context, must_exist, slash_command
from dueutil.appcommands.modals.code import CodeModal
from dueutil.botcommands import misc
from dueutil.game import players
from dueutil.game.helpers import imagehelper
from dueutil.permissions import Permission

SYNCS = {"global": sync.sync_global_commands, "test": sync.sync_test_commands}
GRAPHS = [
    app_commands.Choice(name="All money removed", value="1"),
    app_commands.Choice(name="Money removed by taxes", value="2"),
]
EVALUATED_FUNCTION = "func"
LLM_MODEL_NAME_LIMIT = 128
UPDATE_CHANGES_LIMIT = 1018
UPDATE_FAILED = "Something went wrong!"
UP_TO_DATE_ENDINGS = ("is up to date.", "up-to-date.")


class BotCommands(commands.Cog):
    """The /staff bot commands: code evaluation, the bot's lifecycle and its diagnostics."""

    @checks.requires(Permission.BANANA_OWNER)
    @groups.bot.command(name="eval", extras={checks.LEGACY_EXTRA: "evaluate"})
    async def evaluate(self, interaction: discord.Interaction):
        """
        Evaluates code. For 1337 haxors only! Go away!

        /staff bot eval

        Opens a form to type the code into.
        """

        ctx = await context(interaction)
        await interaction.response.send_modal(CodeModal(slash_command(interaction), partial(_evaluate, ctx)))

    @checks.requires(Permission.BANANA_OWNER)
    @groups.bot.command(extras={checks.LEGACY_EXTRA: "oseval"})
    async def oseval(self, interaction: discord.Interaction):
        """
        Runs a shell command on the machine of the bot.

        /staff bot oseval

        Opens a form to type the command into.
        """

        await interaction.response.send_modal(CodeModal(slash_command(interaction), _run_shell_command))

    @checks.requires(Permission.BANANA_OWNER)
    @groups.bot.command(name="reload", extras={checks.LEGACY_EXTRA: "reloadbot"})
    async def reload(self, interaction: discord.Interaction):
        """
        Reloads the modules of BattleBanana.

        /staff bot reload

        The prefix commands and the slash commands are reloaded with them.
        """

        ctx = await context(interaction)
        await util.reply(ctx, ":ferris_wheel: Reloading BattleBanana modules!")
        await util.duelogger.concern("BattleBanana Reloading!")
        loader.reload_modules(packages=loader.COMMANDS)
        loader.reload_modules()
        await appcommands.reload_cogs(ctx.bot)
        await ctx.send(loader.get_loaded_modules())

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.bot.command(name="update", extras={checks.LEGACY_EXTRA: "updatebot"})
    async def update(self, interaction: discord.Interaction):
        """
        Updates BattleBanana to the latest version.

        /staff bot update
        """

        ctx = await context(interaction)
        await ctx.defer()
        update_process = await util.run_script("update_script.sh")
        update_result = _update_output(*await update_process.communicate())

        update_embed = discord.Embed(title=":gear: Updating BattleBanana!", type="rich", color=gconf.DUE_COLOUR)
        update_embed.description = "Pulling lastest version from **github**!"
        update_embed.add_field(name="Changes", value="```" + update_result[:UPDATE_CHANGES_LIMIT] + "```", inline=False)
        await util.reply(ctx, embed=update_embed)

        if _pulled_changes(update_result.strip()):
            await _show_idle_activity("BattleBanana update...")
            await util.duelogger.concern("BattleBanana updating!")
            await util.run_script("start.sh")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.bot.command(name="stop", extras={checks.LEGACY_EXTRA: "stopbot"})
    async def stop(self, interaction: discord.Interaction):
        """
        Shuts BattleBanana down.

        /staff bot stop
        """

        ctx = await context(interaction)
        await util.reply(ctx, ":wave: Stopping BattleBanana!")
        await util.duelogger.concern("BattleBanana shutting down!")
        await _show_idle_activity("BattleBanana stop...")
        os._exit(0)

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.bot.command(name="restart", extras={checks.LEGACY_EXTRA: "restartbot"})
    async def restart(self, interaction: discord.Interaction):
        """
        Restarts BattleBanana.

        /staff bot restart
        """

        ctx = await context(interaction)
        await util.reply(ctx, ":ferris_wheel: Restarting BattleBanana!")
        await util.duelogger.concern("BattleBanana restarting!!")
        await _show_idle_activity("BattleBanana restart...")
        await util.run_script("start.sh")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.bot.command(extras={checks.LEGACY_EXTRA: "meminfo"})
    async def meminfo(self, interaction: discord.Interaction):
        """
        Shows the most common object types in memory.

        /staff bot meminfo

        A second message shows the types that grew since the last use.
        """

        ctx = await context(interaction)
        await ctx.defer()
        await util.reply(ctx, f"```{_objgraph_report(objgraph.show_most_common_types)}```")
        await util.reply(ctx, f"```{_objgraph_report(objgraph.show_growth)}```")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.bot.command(extras={checks.LEGACY_EXTRA: "status"})
    @app_commands.describe(message="The status to show. Leave it empty for the default one.")
    async def status(self, interaction: discord.Interaction, message: str | None = None):
        """
        Sets the status of all the shards to the one specified.

        /staff bot status (message)

        If message is none the status will be reset to the default one.
        """

        ctx = await context(interaction)
        client: discord.AutoShardedClient = util.clients[0]

        if message is None:
            await _reset_shard_statuses(client)
        else:
            await client.change_presence(activity=discord.Activity(name=message, type=discord.ActivityType.watching))

        await util.reply(ctx, "All done!")

    @checks.requires(Permission.BANANA_ADMIN)
    @groups.bot.command(extras={checks.LEGACY_EXTRA: "llmmodel"})
    @app_commands.describe(model="The Ollama model to use. Leave it empty to see the current one.")
    async def llmmodel(self, interaction: discord.Interaction, model: str | None = None):
        """
        Change BattleBanana's Ollama chat model

        /staff bot llmmodel (model)
        """

        ctx = await context(interaction)

        if model is None:
            await util.reply(ctx, f"BattleBanana AI is using `{llm.model_name()}`.")

            return

        new_model = model.strip()
        if not _is_valid_llm_model_name(new_model):
            raise util.BattleBananaException(ctx.channel, "Invalid Ollama model name.")

        if new_model == llm.model_name():
            await util.reply(ctx, f"BattleBanana AI is already using `{new_model}`.")

            return

        old_model = llm.set_model(new_model)
        asyncio.ensure_future(llm.warmup())
        await util.reply(
            ctx,
            f":white_check_mark: BattleBanana AI model changed from `{old_model}` to `{new_model}`. "
            "Pull and warmup started in the background.",
        )

    @checks.requires(Permission.BANANA_OWNER)
    @groups.bot.command(extras={checks.LEGACY_EXTRA: "startsocketserver"})
    async def startsocketserver(self, interaction: discord.Interaction):
        """
        Starts the data transfer server.

        /staff bot startsocketserver

        Only in case the server doesn't boot up in run.py
        """

        ctx = await context(interaction)
        socket_server = await asyncio.start_server(players.handle_client, "", gconf.other_configs["connectionPort"])
        server_port = socket_server.sockets[0].getsockname()[1]
        await util.reply(ctx, f"Listening on port {server_port}!")

    @checks.requires(Permission.BANANA_OWNER)
    @checks.image_cooldown
    @groups.bot.command(extras={checks.LEGACY_EXTRA: "drawgraph"})
    @app_commands.describe(graph="Which money removals the graph counts.")
    @app_commands.choices(graph=GRAPHS)
    async def drawgraph(self, interaction: discord.Interaction, graph: str):
        """
        Draws the money generated and removed per command, month by month.

        /staff bot drawgraph (graph)

        Both graphs show all the money generated.
        The first one also shows all the money removed.
        The second one only shows the money removed by taxes (currently only sendcash).
        """

        ctx = await context(interaction)
        checks.persist_cooldown(interaction)
        await ctx.defer()
        await imagehelper.draw_graph(ctx, graph)

    @checks.requires(Permission.BANANA_OWNER)
    @groups.bot.command(name="sync", extras={checks.LEGACY_EXTRA: "sync"})
    @app_commands.describe(target="global: every server. test: copies the global commands to the support server.")
    async def sync_commands(self, interaction: discord.Interaction, target: Literal["global", "test"] = "global"):
        """
        Registers the slash commands with Discord.

        /staff bot sync (global or test)

        global syncs the commands of every server.
        test copies the global commands to the support server and syncs it.
        The copies are removed on the next restart, so run it again after one.
        """

        ctx = await context(interaction)
        await ctx.defer()
        synced_commands = await SYNCS[target](ctx.bot.tree)

        await util.reply(ctx, f":white_check_mark: Synced **{len(synced_commands)}** {target} commands!")


async def _evaluate(ctx: commands.Context, submission: discord.Interaction, code: str):
    body = _without_code_block(code)
    listing = _numbered_listing(body)
    env: dict[str, Any] = {
        **vars(misc),
        "bot": util.clients[0],
        "ctx": ctx,
        "interaction": submission,
        "channel": ctx.channel,
        "author": ctx.author,
        "guild": ctx.guild,
        "player": author_player(ctx),
    }

    await submission.response.send_message("Evaluating")
    started_at = time.time()
    try:
        exec(f"async def {EVALUATED_FUNCTION}():\n{textwrap.indent(body, "  ")}", env)  # pylint: disable=exec-used
    except Exception as error:
        await _show_evaluation(submission, f"{listing}\n{error.__class__.__name__}: {error}")

        return

    outcome = await _run_capturing_output(env[EVALUATED_FUNCTION], started_at)
    await _show_evaluation(submission, f"{listing}\n{outcome}")


def _without_code_block(content: str) -> str:
    if content.startswith("```") and content.endswith("```"):
        return "\n".join(content.split("\n")[1:-1])

    return content


def _numbered_listing(body: str) -> str:
    return "".join(
        f"{number}{"..." if line.startswith(" ") else ">>>"} {line}\n"
        for number, line in enumerate(body.split("\n"), start=1)
    )


async def _run_capturing_output(function: Callable[[], Awaitable[Any]], started_at: float) -> str:
    stdout = StringIO()
    try:
        with redirect_stdout(stdout):
            result = await function()
    except Exception:
        return f"{stdout.getvalue()}{traceback.format_exc()}\n{_elapsed_since(started_at)}"

    return f"{_result_text(stdout.getvalue(), result)}{_elapsed_since(started_at)}"


def _result_text(printed: str, result: Any) -> str:
    if result is not None:
        return f"{printed}{result}\n"

    if printed:
        return f"{printed}\n"

    return ""


def _elapsed_since(started_at: float) -> str:
    return f"#{(round((time.time() - started_at) * 1000000)) / 1000} ms"


async def _show_evaluation(submission: discord.Interaction, report: str):
    await submission.edit_original_response(content=f"```py\n{report}\n```")


async def _run_shell_command(submission: discord.Interaction, command: str):
    await submission.response.defer(thinking=True)
    completed = subprocess.run(shlex.split(command), capture_output=True, text=True, check=False)
    output = completed.stdout if completed.returncode == 0 else completed.stderr

    await submission.followup.send(f"```\n{output}```")


def _update_output(stdout: bytes, stderr: bytes) -> str:
    if not (stdout or stderr):
        return UPDATE_FAILED

    output = (stdout or stderr).decode("utf-8")
    if len(output.strip()) == 0:
        return "No output."

    return output


def _pulled_changes(update_result: str) -> bool:
    return not (update_result.endswith(UP_TO_DATE_ENDINGS) or update_result == UPDATE_FAILED)


async def _show_idle_activity(name: str):
    await util.clients[0].change_presence(
        activity=discord.Activity(name=name, type=discord.ActivityType.watching), status=discord.Status.idle
    )


def _objgraph_report(show: Callable[..., None]) -> str:
    report = StringIO()
    show(file=report)

    return report.getvalue()


async def _reset_shard_statuses(client: discord.AutoShardedClient):
    count = must_exist(client.shard_count, "shard count")
    for shard_id in range(0, count):
        game = discord.Activity(name=f"battlebanana.xyz | shard {shard_id}/{count}", type=discord.ActivityType.watching)
        await client.change_presence(activity=game, shard_id=shard_id)


def _is_valid_llm_model_name(model: str) -> bool:
    return 0 < len(model) <= LLM_MODEL_NAME_LIMIT and all(
        character.isprintable() and not character.isspace() for character in model
    )
