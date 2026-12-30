"""Why a request to a provider failed. Reasons only, never the provider's own message."""

from enum import StrEnum

import httpx


class ProviderIssue(StrEnum):
    THROTTLED = "throttled"
    TIMEOUT = "timeout"
    TRANSPORT = "transport"
    TEMPORARY = "temporary"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


# Only statuses that say "try again later". A plain 500 doesn't, so it stays unknown.
TEMPORARY = frozenset({502, 503, 504})


def classify(exc: BaseException) -> ProviderIssue:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return ProviderIssue.TIMEOUT
    if isinstance(exc, httpx.RequestError):
        return ProviderIssue.TRANSPORT
    status = getattr(exc, "code", None)
    if status == 429:
        return ProviderIssue.THROTTLED
    if status in TEMPORARY:
        return ProviderIssue.TEMPORARY
    if isinstance(status, int) and 400 <= status < 500:
        return ProviderIssue.REJECTED
    return ProviderIssue.UNKNOWN
