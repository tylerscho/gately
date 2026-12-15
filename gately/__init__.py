"""gately: a local, offline delivery workflow for coding assistants."""

VERSION = "0.7.0"


class GatelyError(Exception):
    """A refusal or failure explained to the user; the CLI prints it and exits 1."""
