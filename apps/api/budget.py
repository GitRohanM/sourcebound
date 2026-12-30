"""Predict what a turn needs before it starts. No network, no database, no clock.

A plan only prevents work that cannot finish. The database still has to grant every call.
"""

from dataclasses import dataclass

# Room for the reply, on top of one token per input byte.
REPLY = 4096
# The largest recorded set of chosen quotes needed about 1,000 bytes.
QUOTES = 1500


@dataclass(frozen=True)
class Room:
    """What is left at one moment. Another request can still use it first."""

    calls: int
    tokens: int

    def fits(self, calls, tokens):
        return self.calls >= calls and self.tokens >= tokens


def embed_cost(text):
    return len(text.encode()) + 128


def prompt_cost(system, prompt, schema):
    return len((system + prompt + schema).encode()) + REPLY


def path(*, rewrite=False, cached=False):
    """Every call a supported answer needs. A refusal stops before writing."""
    return (
        *(("rewrite",) if rewrite else ()),
        # A rewritten question never matches a saved starter.
        *(() if cached and not rewrite else ("embed",)),
        "grade",
        "write",
    )
