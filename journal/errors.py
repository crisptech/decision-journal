"""Errors the user can fix. The CLI prints the message and exits with status 1."""


class JournalError(Exception):
    """A refusal or a missing record, with a message meant for the user."""
