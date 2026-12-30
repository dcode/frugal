"""What every tool returns internally: the text for the agent and what it replaced."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Report:
    """The result of a tool.

    Attributes:
        text: What the agent reads.
        baseline: Estimated tokens of the plain alternative, such as printing the whole file.
            Used only for the savings report, so that the claim to save tokens can be checked.
        assist_tokens: Estimated tokens the assist models read to produce the text.
    """

    text: str
    baseline: int
    assist_tokens: int = 0
