"""Demo login (spec §8) and who may call what.

Users come from DEMO_USERS in .env ("dana:pass1,yossi:pass2"). Logging in sets a
cookie holding the user name, an expiry time and an HMAC signature made with
SESSION_SECRET. Only the server knows the secret, so a browser can't forge or edit
the cookie: changing one character breaks the signature.

- The cookie is HttpOnly (JavaScript can't read it) and SameSite=Lax (other sites
  can't make the browser send it with their POST/PATCH requests).
- Missing settings refuse logins (503): a forgotten setting must not mean "open".
- POST /cases also accepts the station token, so the simulator can open tickets.
"""

import base64
import hashlib
import hmac
import json
from datetime import datetime

from fastapi import Request

from shared.errors import AppError, UnauthorizedError

COOKIE = "drivetrace_session"
SESSION_SECONDS = 12 * 3600
STATION_USER = "simulator"


class AuthNotConfiguredError(AppError):
    status_code = 503
    code = "AUTH_NOT_CONFIGURED"


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_session(user: str, now: datetime, secret: str) -> str:
    data = json.dumps({"u": user, "exp": int(now.timestamp()) + SESSION_SECONDS})
    payload = base64.urlsafe_b64encode(data.encode()).decode()
    return f"{payload}.{_sign(secret, payload)}"


def read_session(value: str, now: datetime, secret: str) -> str | None:
    """The user name, or None if the cookie is forged, edited or expired."""
    payload, _, signature = value.rpartition(".")
    if not payload or not hmac.compare_digest(signature, _sign(secret, payload)):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(payload))
    except ValueError:
        return None
    if data.get("exp", 0) < now.timestamp():
        return None
    return data.get("u")


def check_password(users: dict[str, str], username: str, password: str) -> bool:
    expected = users.get(username)
    # Compare even for an unknown user, so timing doesn't tell which names exist.
    return hmac.compare_digest((expected or "\0").encode(), password.encode()) and bool(expected)


def now_of(request: Request) -> datetime:
    return datetime.fromisoformat(request.app.state.clock())


def current_user(request: Request) -> str:
    """FastAPI dependency: the logged-in user, or 401."""
    secret = request.app.state.settings.session_secret
    if not secret:
        raise AuthNotConfiguredError("SESSION_SECRET is not configured on the server")
    cookie = request.cookies.get(COOKIE)
    user = read_session(cookie, now_of(request), secret) if cookie else None
    if user is None:
        raise UnauthorizedError("please log in")
    return user


def user_or_station(request: Request) -> str:
    """FastAPI dependency for POST /cases: a logged-in user or the station token."""
    token = request.app.state.settings.station_token
    scheme, _, given = request.headers.get("Authorization", "").partition(" ")
    if token and scheme.lower() == "bearer" and hmac.compare_digest(given.encode(), token.encode()):
        return STATION_USER
    return current_user(request)
