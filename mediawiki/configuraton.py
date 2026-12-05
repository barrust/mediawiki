"""Configuration module."""

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from mediawiki._version import VERSION

URL: str = "https://github.com/barrust/mediawiki"

HTTPAuthenticator = tuple[str, str] | Callable[[Any], Any]

# Sentinel so that an explicit `timeout=None` (no timeout) can be told apart from "not provided"
_UNSET: Any = object()

# entries kept per cached method; None means no limit
DEFAULT_CACHE_SIZE: int = 1000

# settings that are never shown in full by repr()
_SECRET_SETTINGS = ("password", "http_auth")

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


@dataclass
class Configuration:
    """Configuration class."""

    _lang: str = field(default="en", init=False, repr=False)
    _api_url: str = field(default="https://en.wikipedia.org/w/api.php", init=False, repr=False)
    _category_prefix: str = field(default="Category", init=False, repr=False)
    _timeout: float | None = field(default=15.0, init=False, repr=False)
    _user_agent: str = field(default=f"python-mediawiki/VERSION-{VERSION}/({URL})/BOT", init=False, repr=False)
    _proxies: dict | None = field(default=None, init=False, repr=False)
    _verify_ssl: bool | str = field(default=True, init=False, repr=False)
    _rate_limit: bool = field(default=False, init=False, repr=False)
    _rate_limit_min_wait: timedelta = field(default=timedelta(milliseconds=50), init=False, repr=False)
    _username: str | None = field(default=None, init=False, repr=False)
    _password: str | None = field(default=None, init=False, repr=False)
    _refresh_interval: int | None = field(default=None, init=False, repr=False)
    _use_cache: bool = field(default=True, init=False, repr=False)
    _cache_size: int | None = field(default=DEFAULT_CACHE_SIZE, init=False, repr=False)
    _http_auth: HTTPAuthenticator | None = field(default=None, init=False, repr=False)

    #  not in repr
    _reset_session: bool = field(default=True, init=False, repr=False)
    _clear_memoized: bool = field(default=False, init=False, repr=False)
    _rate_limit_last_call: datetime | None = field(default=None, init=False, repr=False)

    def __init__(
        self,
        lang: str | None = None,
        api_url: str | None = None,
        category_prefix: str | None = None,
        timeout: float | None = _UNSET,
        user_agent: str | None = None,
        proxies: dict | None = None,
        verify_ssl: bool | str | None = None,
        rate_limit: bool = False,
        rate_limit_wait: timedelta | None = None,
        username: str | None = None,
        password: str | None = None,
        refresh_interval: int | None = None,
        use_cache: bool = True,
        cache_size: int | None = _UNSET,
        http_auth: HTTPAuthenticator | None = None,
    ):
        if api_url:
            self._api_url = api_url

        if lang:
            self.lang = lang

        if category_prefix:
            self.category_prefix = category_prefix

        if user_agent:
            self._user_agent = user_agent

        if proxies:
            self.proxies = proxies

        if verify_ssl is not None:
            self.verify_ssl = verify_ssl

        if rate_limit:
            self.rate_limit = rate_limit

        if rate_limit_wait is not None:  # timedelta(0) means no wait
            self._rate_limit_min_wait = rate_limit_wait

        if username:
            self.username = username

        if password:
            self.password = password

        if refresh_interval:
            self.refresh_interval = refresh_interval

        self.use_cache = use_cache  # False must turn the cache off

        if cache_size is not _UNSET:
            self.cache_size = cache_size

        if timeout is not _UNSET:
            self.timeout = timeout

        if http_auth:
            self.http_auth = http_auth

    def __repr__(self):
        """Return the settings, without the internal state; credentials are masked."""
        keys = [
            x.replace("_", "", 1)
            for x in sorted(asdict(self).keys())
            if x not in ["_rate_limit_last_call", "_clear_memoized", "_reset_session"]
        ]
        full = [f"{x}={self._repr_value(x)}" for x in keys]
        return f"Configuration({', '.join(full)})"

    def _repr_value(self, key: str) -> Any:
        """Return a setting for display, masking credentials so they don't end up in logs."""
        value = self.__getattribute__(key)
        if key in _SECRET_SETTINGS and value is not None:
            return "***"
        return value

    @property
    def lang(self) -> str:
        """str: The API URL language, if possible this will update the API URL.

        Note:
            Use correct language titles with the updated API URL
        Note:
            Some API URLs do not encode language; unable to update if this is the case
        """
        return self._lang

    @lang.setter
    def lang(self, language: str):
        """Set the language to use; attempts to change the API URL."""
        language = validate_lang(language)
        if self._lang == language:
            return
        url = self._api_url
        tmp = url.replace(f"/{self._lang}.", f"/{language}.")

        self.api_url = tmp
        self._lang = language
        self._clear_memoized = True

    @property
    def api_url(self) -> str:
        """str: API URL of the MediaWiki site.

        Note:
            Not settable; See :py:func:`mediawiki.MediaWiki.set_api_url`
        """
        return self._api_url

    @api_url.setter
    def api_url(self, api_url: str):
        self._lang = self.lang.lower()
        self._api_url = api_url.format(lang=self._lang)

        # reset session
        self._reset_session = True

    @property
    def category_prefix(self) -> str:
        """str: The category prefix to use when using category based functions.

        Note:
            Use the correct category name for the language selected
        """
        return self._category_prefix

    @category_prefix.setter
    def category_prefix(self, category_prefix: str):
        """Set the category prefix correctly."""
        self._category_prefix = category_prefix[:-1] if category_prefix[-1:] == ":" else category_prefix

    @property
    def user_agent(self) -> str:
        """str: User agent string.

        Note:
            If using in as part of another project, this should be changed
        """
        return self._user_agent

    @user_agent.setter
    def user_agent(self, user_agent: str):
        """Set the new user agent string.

        Note:
            Will need to re-log into the MediaWiki if user agent string is changed
        """
        self._user_agent = user_agent

        # reset session
        self._reset_session = True

    @property
    def proxies(self) -> dict | None:
        """dict: Turn on, off, or set proxy use with the Requests library."""
        return self._proxies

    @proxies.setter
    def proxies(self, proxies: dict | None):
        """Turn on, off, or set proxy use through the Requests library."""
        self._proxies = proxies if isinstance(proxies, dict) else None

        # reset session
        self._reset_session = True

    @property
    def verify_ssl(self) -> bool | str:
        """bool | str: Verify SSL when using requests or path to cert file."""
        return self._verify_ssl

    @verify_ssl.setter
    def verify_ssl(self, verify_ssl: bool | str | None):
        """Set request verify SSL parameter; defaults to True if issue."""
        self._verify_ssl = verify_ssl if isinstance(verify_ssl, (bool, str)) else True

        # reset session
        self._reset_session = True

    @property
    def rate_limit(self) -> bool:
        """bool: Turn on or off Rate Limiting."""
        return self._rate_limit

    @rate_limit.setter
    def rate_limit(self, rate_limit: bool):
        """Turn on or off rate limiting."""
        self._rate_limit = bool(rate_limit)
        self._rate_limit_last_call = None
        self._clear_memoized = True

    @property
    def rate_limit_min_wait(self) -> timedelta:
        """timedelta: Time to wait between calls.

        Note:
            Only used if rate_limit is **True**
        """
        return self._rate_limit_min_wait

    @rate_limit_min_wait.setter
    def rate_limit_min_wait(self, min_wait: timedelta):
        """Set minimum wait to use for rate limiting."""
        self._rate_limit_min_wait = min_wait
        self._rate_limit_last_call = None

    @property
    def username(self) -> str | None:
        """str | None: Username to use to log into the mediawiki site."""
        return self._username

    @username.setter
    def username(self, username: str | None):
        """Set the username, if needed, to log into the mediawiki site."""
        self._username = username

    @property
    def password(self) -> str | None:
        """str | None: Password to use to log into the mediawiki site."""
        return self._password

    @password.setter
    def password(self, password: str | None):
        """Set the password, if needed, to log into the mediawiki site."""
        self._password = password

    @property
    def refresh_interval(self) -> int | None:
        """int | None: The interval at which the memoize cache is to be refresh."""
        return self._refresh_interval

    @refresh_interval.setter
    def refresh_interval(self, refresh_interval: int | None):
        """Set the new cache refresh interval."""
        self._refresh_interval = (
            refresh_interval if isinstance(refresh_interval, int) and refresh_interval > 0 else None
        )

    @property
    def use_cache(self) -> bool:
        """bool: Whether caching should be used; on (**True**) or off (**False**)."""
        return self._use_cache

    @use_cache.setter
    def use_cache(self, use_cache: bool):
        """Toggle using the cache or not."""
        self._use_cache = bool(use_cache)

    @property
    def cache_size(self) -> int | None:
        """int | None: Maximum number of cached results kept per method; None for no limit.

        Note:
            When the limit is reached, the least recently used result is dropped.
        """
        return self._cache_size

    @cache_size.setter
    def cache_size(self, cache_size: int | None):
        """Set the maximum number of cached results per method; None for no limit."""
        is_count = isinstance(cache_size, int) and not isinstance(cache_size, bool)
        if cache_size is not None and not (is_count and cache_size > 0):
            raise ValueError(f"cache_size must be a positive integer or None, not {cache_size!r}")
        self._cache_size = cache_size

    @property
    def timeout(self) -> float | None:
        """float: Response timeout for API requests.

        Note:
            Use **None** for no response timeout
        """
        return self._timeout

    @timeout.setter
    def timeout(self, timeout: float | None):
        """Set request timeout in seconds (or fractions of a second)."""
        self._timeout = None if timeout is None else float(timeout)

    @property
    def http_auth(self) -> HTTPAuthenticator | None:
        """tuple|callable: HTTP authenticator to use to access the mediawiki site."""
        return self._http_auth

    @http_auth.setter
    def http_auth(self, http_auth: HTTPAuthenticator | None):
        """Set the HTTP authenticator, if needed, to use to access the mediawiki site."""
        self._http_auth = http_auth
