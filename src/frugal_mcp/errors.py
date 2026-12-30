"""Exception types raised on purpose by this package.

Each error carries a plain-language message that is safe to show to the agent
and the user, and says what to do next. Messages never contain secrets.
"""


class FrugalMcpError(Exception):
    """Base class for every error this package raises on purpose."""


class ConfigError(FrugalMcpError):
    """The configuration is missing or invalid."""


class InputError(FrugalMcpError):
    """A tool was called with arguments that cannot work (bad path, bad regex)."""


class AssistError(FrugalMcpError):
    """The assist model could not answer.

    Attributes:
        retryable: Whether another model, or a later try, may succeed.
    """

    def __init__(self, message: str, *, retryable: bool) -> None:
        """Create the error.

        Args:
            message: Plain-language description of what went wrong.
            retryable: Whether another model, or a later try, may succeed.
        """
        super().__init__(message)
        self.retryable = retryable
