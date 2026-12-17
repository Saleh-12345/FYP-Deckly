"""Shared demo sign-in for requests made directly to a local server."""

from fastapi import Request

from app import accounts


_LOOPBACK_IPS = {"127.0.0.1", "::1"}
_LOCAL_HOSTS = {*_LOOPBACK_IPS, "localhost"}


def local_guest(request: Request):
    """Offer the guest account only on a loopback connection to a local host."""
    if not request.client or request.client.host not in _LOOPBACK_IPS:
        return None
    if request.url.hostname not in _LOCAL_HOSTS:
        return None
    if any(name in request.headers for name in ("forwarded", "x-forwarded-for", "x-forwarded-host")):
        return None
    user = accounts.google_user("guest@deckly.invalid", "Shared local account")
    return {**user, "guest": True}
