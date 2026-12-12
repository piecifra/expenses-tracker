"""Database URL parsing and credential-safe logging."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


def sqlite_url_for_path(path: str | Path) -> str:
    """Turn a filesystem path into a ``sqlite:///`` URL.

    Absolute paths get the usual four slashes (``sqlite:////tmp/x.db``);
    relative paths and ``:memory:`` get three.
    """
    text = str(path)
    if text == ":memory:":
        return "sqlite:///:memory:"
    if text.startswith("/"):
        return "sqlite:///" + text
    return "sqlite:///" + text


def is_sqlite_url(url: str) -> bool:
    return url.split(":", 1)[0].lower() == "sqlite" if ":" in url else False


def sqlite_path_from_url(url: str) -> str:
    """Extract the path from ``sqlite:///relative`` or ``sqlite:////absolute``."""
    if not is_sqlite_url(url):
        raise ValueError(f"Not a SQLite URL: {url!r}")
    rest = url.split(":", 1)[1]
    if not rest.startswith("///"):
        raise ValueError(f"Unsupported SQLite URL (expected sqlite:///path): {url!r}")
    path = rest[3:]
    path = path.split("?", 1)[0].split("#", 1)[0]
    if not path:
        raise ValueError(f"SQLite URL has no database path: {url!r}")
    return path


def redact_url(url: str) -> str:
    """Hide the password in a URL before it reaches logs or health output."""
    if not url or "://" not in url:
        return url
    try:
        parts = urlsplit(url)
        if parts.password is None:
            return url
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = ""
        if parts.username:
            netloc = parts.username + ":***@"
        netloc += host
        if parts.port:
            netloc += f":{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except ValueError:
        # Malformed URL: redact anything between the userinfo colon and '@'.
        head, sep, tail = url.partition("://")
        if not sep or "@" not in tail:
            return url
        userinfo, _, host = tail.rpartition("@")
        if ":" in userinfo:
            userinfo = userinfo.split(":", 1)[0] + ":***"
            return f"{head}://{userinfo}@{host}"
        return url


def redact_text(text: str, url: str) -> str:
    """Replace a URL (and its password) inside a larger message."""
    redacted = redact_url(url)
    if redacted == url:
        return text
    return text.replace(url, redacted)