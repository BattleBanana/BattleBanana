from datetime import datetime

from discord import Interaction, Message

_records: dict[int, list[Message | Interaction]] = {}

_ratelimited_users = {}

# TODO: Make these configurable without code changes
RATELIMIT_SECONDS = 15
MESSAGE_WINDOW_SECONDS = 5
NUMBER_OF_MESSAGES = 5


def record_message(message: Message):
    """
    Record a message for banana guard monitoring.

    Returns True if the user has been ratelimited
    """
    return _record(message.author.id, message)


def record_interaction(interaction: Interaction):
    """
    Record an interaction for banana guard monitoring.

    Returns True if the user has been ratelimited
    """
    return _record(interaction.user.id, interaction)


def is_ratelimited(message: Message) -> bool:
    """
    Check if a user is currently ratelimited by banana guard.

    A user is ratelimited if they have triggered banana guard recently.
    """
    return _is_ratelimited(message.author.id, message.created_at)


def is_interaction_ratelimited(interaction: Interaction) -> bool:
    """
    Check if the user of an interaction is currently ratelimited by banana guard.
    """
    return _is_ratelimited(interaction.user.id, interaction.created_at)


def _record(user_id: int, event: Message | Interaction):
    if user_id not in _records:
        _records[user_id] = []

    _records[user_id] = [
        recorded
        for recorded in _records[user_id]
        if (event.created_at - recorded.created_at).total_seconds() <= MESSAGE_WINDOW_SECONDS
    ]
    _records[user_id].append(event)

    if len(_records[user_id]) >= NUMBER_OF_MESSAGES:
        _ratelimited_users[user_id] = event.created_at.timestamp() + RATELIMIT_SECONDS
        del _records[user_id]

        return True

    return False


def _is_ratelimited(user_id: int, checked_at: datetime) -> bool:
    if user_id in _ratelimited_users:
        if checked_at.timestamp() < _ratelimited_users[user_id]:
            return True
        else:
            del _ratelimited_users[user_id]

    return False
