"""Shared demo sign-in for requests made directly to a local server."""

from fastapi import Request

from app import accounts


_LOOPBACK_IPS = {"127.0.0.1", "::1"}
_LOCAL_HOSTS = {*_LOOPBACK_IPS, "localhost"}
GUEST_EMAIL = "guest@deckly.invalid"


def is_direct_local(request: Request) -> bool:
    return bool(request.client and request.client.host in _LOOPBACK_IPS
                and request.url.hostname in _LOCAL_HOSTS
                and not any(name in request.headers for name in (
                    "forwarded", "x-forwarded-for", "x-forwarded-host")))


def local_guest(request: Request):
    """Offer the guest account only on a loopback connection to a local host."""
    if not is_direct_local(request):
        return None
    user = accounts.google_user(GUEST_EMAIL, "Shared local account")
    return {**user, "guest": True}
