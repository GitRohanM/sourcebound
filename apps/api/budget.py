"""Predict what a turn needs before it starts. No network, no database, no clock.

A plan only prevents work that cannot finish. The database still has to admit the turn and
charge every call.
"""

from dataclasses import dataclass

# Room for the reply, on top of one token per input byte.
REPLY = 4096
# The largest recorded set of chosen quotes needed about 1,000 bytes.
QUOTES = 1500
# The most one turn may set aside, per planned call. Three calls match one invitation's day.
SHARE = 12_500
# Outlasts the 75-second turn, so only an abandoned hold ever expires.
HOLD_SECONDS = 90
# One optional extra grade. Its reply and the answer each get a bounded share of the turn.
# These are cautious limits, not measured ones.
RETRY_DELAY = 1.0
REGRADE_SECONDS = 20
WRITE_SECONDS = 20


@dataclass(frozen=True)
class Room:
    """The capacity set aside for this turn. No other turn can use it."""

    calls: int
    tokens: int

    def fits(self, calls, tokens):
        return self.calls >= calls and self.tokens >= tokens


def embed_cost(text):
    return len(text.encode()) + 128


def prompt_cost(system, prompt, schema):
    return len((system + prompt + schema).encode()) + REPLY


def envelope(calls, tokens):
    """Hold enough for long passages, without letting one turn take the shared pool."""
    return max(max(calls, 3) * SHARE, tokens)


def path(*, rewrite=False, cached=False):
    """Every call a supported answer needs. A refusal stops before writing."""
    return (
        *(("rewrite",) if rewrite else ()),
        # A rewritten question never matches a saved starter.
        *(() if cached and not rewrite else ("embed",)),
        "grade",
        "write",
    )
