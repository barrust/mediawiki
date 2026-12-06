"""Configuration module."""

import re
from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import Any

from mediawiki._version import VERSION

URL: str = "https://github.com/barrust/mediawiki"

HTTPAuthenticator = tuple[str, str] | Callable[[Any], Any]

# entries kept per cached method; None means no limit
DEFAULT_CACHE_SIZE: int = 1000
DEFAULT_USER_AGENT: str = f"python-mediawiki/VERSION-{VERSION}/({URL})/BOT"

# settings that are never shown in full by repr()
_SECRET_SETTINGS = ("http_auth",)

# language codes as used in Wikimedia subdomains, e.g. "en", "simple", "zh-min-nan", "be-x-old"
_LANG_CODE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def validate_lang(lang: str) -> str:
    """Return the language code in lower case, or raise ValueError if it isn't a plain language code.

    The code becomes part of the API URL's host name, so anything else (dots, slashes, `?`, `#`) could send requests,
    and any HTTP credentials, to a different host.

    Raises:
        ValueError: if `lang` is not a language code
    """
    code = str(lang).lower()
    if len(code) > 50 or not _LANG_CODE.fullmatch(code):
        raise ValueError(f"Invalid language code: {lang!r}")
    return code


def _invalid(name: str, expected: str, value: Any) -> ValueError:
    return ValueError(f"{name} must be {expected}, not {value!r}")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_seconds(name: str, *, allow_zero: bool = False) -> Callable[[Any], float | None]:
    """Validator for a duration in seconds (int or float); None means "not set"."""
    expected = "a number of seconds (0 or more) or None" if allow_zero else "a positive number of seconds or None"

    def check(value: Any) -> float | None:
        if value is None:
            return None
        if not _is_number(value) or value < 0 or (value == 0 and not allow_zero):
            raise _invalid(name, expected, value)
        return float(value)

    return check


def _check_bool(name: str) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        if not isinstance(value, bool):
            raise _invalid(name, "True or False", value)
        return value

    return check


def _check_category_prefix(value: Any) -> str:
    prefix = value[:-1] if isinstance(value, str) and value.endswith(":") else value
    if not isinstance(prefix, str) or not prefix:
        raise _invalid("category_prefix", "a non-empty string such as 'Category'", value)
    return prefix


def _check_user_agent(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _invalid("user_agent", "a non-empty string", value)
    return value


def _check_proxies(value: Any) -> dict | None:
    if value is not None and not isinstance(value, dict):
        raise _invalid("proxies", "a dict such as {'https': 'http://proxy:3128'} or None", value)
    return value


def _check_verify_ssl(value: Any) -> bool | str:
    if isinstance(value, bool) or (isinstance(value, str) and value):
        return value
    raise _invalid("verify_ssl", "True, False or the path to a CA bundle", value)


def _check_http_auth(value: Any) -> HTTPAuthenticator | None:
    if value is None or callable(value):
        return value
    if isinstance(value, (tuple, list)) and len(value) == 2 and all(isinstance(part, str) for part in value):
        return (value[0], value[1])
    raise _invalid("http_auth", "a (username, password) tuple, a requests auth object or None", value)


def _check_positive_int_or_none(name: str) -> Callable[[Any], int | None]:
    def check(value: Any) -> int | None:
        if value is not None and not (isinstance(value, int) and not isinstance(value, bool) and value > 0):
            raise _invalid(name, "a positive integer or None", value)
        return value

    return check


_VALIDATORS: dict[str, Callable[[Any], Any]] = {
    "timeout": _check_seconds("timeout"),
    "rate_limit": _check_seconds("rate_limit", allow_zero=True),
    "category_prefix": _check_category_prefix,
    "user_agent": _check_user_agent,
    "proxies": _check_proxies,
    "verify_ssl": _check_verify_ssl,
    "http_auth": _check_http_auth,
    "use_cache": _check_bool("use_cache"),
    "cache_ttl": _check_seconds("cache_ttl"),
    "cache_size": _check_positive_int_or_none("cache_size"),
}


@dataclass(slots=True)
class Configuration:
    """Settings that control how a :py:class:`mediawiki.MediaWiki` object talks to its site.

    Values are checked when the configuration is created and whenever a setting is changed; changes made through
    `MediaWiki.config` apply to the next request.

    Args:
        timeout (float|None): Seconds to wait for a response; None for no timeout
        rate_limit (float|None): Minimum seconds between requests; None (or 0) for no limit
        category_prefix (str): The site's category namespace name, e.g. "Category" or "Kategorie"
        user_agent (str): User-Agent header; set one that identifies your application and how to contact you, as
            the MediaWiki API asks (https://www.mediawiki.org/wiki/API:Etiquette)
        proxies (dict|None): Proxies passed to the requests library
        verify_ssl (bool|str): Verify TLS certificates, or the path to a CA bundle
        http_auth (tuple|collections.abc.Callable|None): HTTP authentication passed to the requests library
        use_cache (bool): Cache the results of search, summary and similar methods
        cache_ttl (float|None): Seconds a cached result stays valid before it's fetched again; None to keep it
        cache_size (int|None): Most cached results kept per method (least recently used dropped first); None for
            no limit

    Raises:
        ValueError: if a setting has an invalid value
        TypeError: if a setting name passed to the constructor isn't one of these (AttributeError when assigning)
    """

    timeout: float | None = 15.0
    rate_limit: float | None = None
    category_prefix: str = "Category"
    user_agent: str = DEFAULT_USER_AGENT
    proxies: dict | None = None
    verify_ssl: bool | str = True
    http_auth: HTTPAuthenticator | None = None
    use_cache: bool = True
    cache_ttl: float | None = None
    cache_size: int | None = DEFAULT_CACHE_SIZE

    def __setattr__(self, name: str, value: Any) -> None:
        """Check every value, whether set when the configuration is created or changed later."""
        check = _VALIDATORS.get(name)
        object.__setattr__(self, name, check(value) if check else value)

    def __repr__(self) -> str:
        """Return the settings; credentials are masked so they don't end up in logs."""
        parts = []
        for setting in fields(self):
            value = getattr(self, setting.name)
            if setting.name in _SECRET_SETTINGS and value is not None:
                value = "***"
            parts.append(f"{setting.name}={value!r}")
        return f"Configuration({', '.join(parts)})"
