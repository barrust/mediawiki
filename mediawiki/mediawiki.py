"""MediaWiki class module."""

# MIT License
# Author: Tyler Barrus (barrust@gmail.com)

import re
import time
from dataclasses import replace
from decimal import Decimal, DecimalException
from json import JSONDecodeError
from typing import Any

import requests
import requests.exceptions as rex

from mediawiki.configuration import VERSION, Configuration, validate_lang
from mediawiki.exceptions import (
    HTTPTimeoutError,
    MediaWikiAPIURLError,
    MediaWikiBaseException,
    MediaWikiCategoryTreeError,
    MediaWikiException,
    MediaWikiForbidden,
    MediaWikiGeoCoordError,
    MediaWikiLoginError,
    PageError,
)
from mediawiki.mediawikipage import MediaWikiPage
from mediawiki.utilities import memoize


class MediaWiki:
    """MediaWiki API Wrapper Instance.

    Args:
        url (str): API URL of the MediaWiki site; defaults to Wikipedia. `{lang}` in the URL is replaced by `lang`;
            a URL without it is used as given
        lang (str): Language code of the site, e.g. "en" or "zh-min-nan"
        config (Configuration|None): Settings for this site; copied, so the object passed in isn't changed
        username (str|None): The username to log in with; see :py:func:`login`
        password (str|None): The password to log in with
        **settings: :py:class:`mediawiki.Configuration` settings, applied on top of `config`: `timeout`,
            `rate_limit`, `category_prefix`, `user_agent`, `proxies`, `verify_ssl`, `http_auth`, `use_cache`,
            `cache_ttl` and `cache_size`

    Attributes:
        config (Configuration): The settings used for every request. Change them here, e.g.
            `wiki.config.timeout = 30`; changes apply to the next request.

    Raises:
        :py:func:`mediawiki.exceptions.MediaWikiAPIURLError`: if the site can't be reached or isn't a MediaWiki API
        :py:func:`mediawiki.exceptions.MediaWikiLoginError`: if logging in fails
        ValueError: if `lang` or a setting is invalid
        TypeError: if a setting name isn't a :py:class:`mediawiki.Configuration` setting

    Note:
        The MediaWiki API asks every client to send a User-Agent that identifies the application and how to contact
        its owner, rather than the library's generic default; Wikimedia sites may block clients that don't identify
        themselves. Set it with `user_agent`, e.g.
        `MediaWiki(user_agent="my-app/1.0 (https://example.org; me@example.org)")`. See
        https://www.mediawiki.org/wiki/API:Etiquette and https://meta.wikimedia.org/wiki/User-Agent_policy

    Note:
        To switch to another site or language, use :py:func:`set_api_url`.
    """

    __slots__ = [
        "_version",
        "config",
        "_api_url",
        "_lang",
        "_session",
        "_extensions",
        "_api_version",
        "_api_version_str",
        "_base_url",
        "__supported_languages",
        "__available_languages",
        "_is_logged_in",
        "_rate_limit_last_call",
        "_cache",
    ]

    def __init__(
        self,
        url: str = "https://{lang}.wikipedia.org/w/api.php",
        lang: str = "en",
        *,
        config: Configuration | None = None,
        username: str | None = None,
        password: str | None = None,
        **settings: Any,
    ):
        """Set up the session and read the site information; log in if credentials are given."""
        self._version = VERSION
        self.config: Configuration = replace(config, **settings) if config is not None else Configuration(**settings)
        self._lang = validate_lang(lang)  # it becomes part of the URL's host name
        self._api_url = url.format(lang=self._lang)

        # requests library parameters
        self._session: requests.Session = requests.Session()

        # reset libary parameters
        self._extensions = None
        self._api_version = None
        self._api_version_str = None
        self._base_url = None
        self.__supported_languages: dict[str, str] | None = None
        self.__available_languages: dict[str, bool] | None = None
        self._rate_limit_last_call: float | None = None  # time.monotonic() of the last request

        # for memoized results
        self._cache: dict = {}

        self._reset_session()

        # for login information
        self._is_logged_in = False
        try:
            if username is not None and password is not None:
                self.login(username, password)
            self._get_site_info()
        except MediaWikiLoginError:
            raise
        except (rex.RequestException, MediaWikiException) as exc:
            # unreachable host, network failure or not a MediaWiki API; the original error is kept as the cause
            raise MediaWikiAPIURLError(self._api_url) from exc

    # non-settable properties
    @property
    def version(self) -> str:
        """str: The version of the pymediawiki library.

        Note:
            Not settable
        """
        return self._version

    @property
    def api_version(self) -> str | None:
        """str: API Version of the MediaWiki site.

        Note:
            Not settable
        """
        return self._api_version_str

    @property
    def base_url(self) -> str:
        """str: The site's server address, as reported by the site.

        For Wikipedia in English this is https://en.wikipedia.org

        Note:
            Not settable
        """
        return self._base_url if self._base_url else ""

    @property
    def extensions(self) -> list[str]:
        """list: Extensions installed on the MediaWiki site.

        Note:
            Not settable
        """
        return self._extensions if self._extensions else []

    @property
    def language(self) -> str:
        """str: The language code given for the site.

        Note:
            Not settable; see :py:func:`mediawiki.MediaWiki.set_api_url`
        Note:
            It only fills `{lang}` in the API URL; for a URL without `{lang}` it isn't read from the site
        """
        return self._lang

    @property
    def api_url(self) -> str:
        """str: API URL of the MediaWiki site.

        Note:
            Not settable; see :py:func:`mediawiki.MediaWiki.set_api_url`
        """
        return self._api_url

    @property
    def memoized(self) -> dict[Any, Any]:
        """dict: The cached results of memoized methods, keyed by method name.

        Note:
            Not settable; see :py:func:`mediawiki.MediaWiki.clear_memoized` and the `use_cache`, `cache_ttl` and
            `cache_size` settings
        """
        return self._cache

    def login(self, username: str, password: str, strict: bool = True) -> bool:
        """Login as specified user.

        Args:
            username (str): The username to log in with
            password (str): The password for the user
            strict (bool): `True` to throw an error on failure
        Returns:
            bool: `True` if successfully logged in; `False` otherwise
        Raises:
            :py:func:`mediawiki.exceptions.MediaWikiLoginError`: if unable to login

        Note:
            Per the MediaWiki API, one should use a bot password; see https://www.mediawiki.org/wiki/API:Login
            for more information
        """
        # get login token
        params = {
            "action": "query",
            "meta": "tokens",
            "type": "login",
            "format": "json",
        }
        token_res = self._get_response(params)
        token = token_res.get("query", {}).get("tokens", {}).get("logintoken")
        self._is_logged_in = False
        if token is None:
            if strict:
                raise MediaWikiLoginError("MediaWiki login failure: unable to retrieve a login token")
            return False

        params = {
            "action": "login",
            "lgname": username,
            "lgpassword": password,
            "lgtoken": token,
            "format": "json",
        }

        res = self._post_response(params)
        login = res.get("login", {})
        if login.get("result") == "Success":
            self._is_logged_in = True
            return True
        reason = login.get("reason") or res.get("error", {}).get("info") or login.get("result", "unknown reason")
        if strict:
            raise MediaWikiLoginError(f"MediaWiki login failure: {reason}")
        return False

    # non-properties
    def set_api_url(
        self,
        api_url: str = "https://{lang}.wikipedia.org/w/api.php",
        lang: str = "en",
        username: str | None = None,
        password: str | None = None,
    ):
        """Set the API URL and language.

        Args:
            api_url (str): API URL to use; `{lang}` in the URL is replaced by `lang`
            lang (str): Language code of the site
            username (str|None): The username, if needed, to log into the MediaWiki site
            password (str|None): The password, if needed, to log into the MediaWiki site
        Raises:
            :py:func:`mediawiki.exceptions.MediaWikiAPIURLError`: if the url is not a valid MediaWiki site
            :py:func:`mediawiki.exceptions.MediaWikiLoginError`: if logging in fails
            ValueError: if `lang` is not a language code (such as `en` or `zh-min-nan`)

        Note:
            The settings in :py:attr:`config` are kept; the cache and any login are cleared
        """
        new_lang = validate_lang(lang)  # before changing anything; it becomes part of the URL's host name
        old_api_url, old_lang = self._api_url, self._lang
        self._lang = new_lang
        self._api_url = api_url.format(lang=new_lang)
        # new site: drop cookies / login state from the previous site
        self._reset_session()
        try:
            if username is not None and password is not None:
                self.login(username, password)
            self._get_site_info()
            self.__supported_languages = None  # reset this
            self.__available_languages = None  # reset this
        except (rex.RequestException, MediaWikiBaseException) as exc:
            # reset api url and lang in the event that the exception was caught
            self._api_url, self._lang = old_api_url, old_lang
            self._reset_session()
            if isinstance(exc, MediaWikiLoginError):
                raise
            raise MediaWikiAPIURLError(api_url) from exc
        self.clear_memoized()  # cached results belong to the previous site

    def _reset_session(self):
        """Start a new HTTP session: drops cookies, so the site's login is gone too.

        Settings such as the user agent, proxies and TLS verification aren't stored on the session; they are read
        from `config` for every request (see `_request_options`).
        """
        if self._session:
            self._session.close()
        self._session = requests.Session()
        self._is_logged_in = False

    def clear_memoized(self):
        """Clear memoized (cached) values."""
        self._cache.clear()

    # non-setup functions
    @property
    def supported_languages(self) -> dict[str, str]:
        """dict: Language codes the site's MediaWiki software supports, mapped to the languages' names.

        Note:
            Not settable
        Note:
            These are the software's languages, not the site's editions; see
            :py:attr:`mediawiki.MediaWiki.available_languages`
        """
        if self.__supported_languages is None:
            res = self.wiki_request({"meta": "siteinfo", "siprop": "languages"})
            tmp = res["query"]["languages"]
            supported = {lang["code"]: lang["*"] for lang in tmp}
            self.__supported_languages = supported
        return self.__supported_languages

    @property
    def available_languages(self) -> dict[str, bool]:
        """dict: Whether each supported language has an edition of this wiki, keyed by language code.

        Note:
            Not settable
        Note:
            Based on the language editions listed in the site's interwiki map, so it works for any MediaWiki site
            and takes a single request. Some editions live under a different subdomain than their language code
            (e.g. `nb` on `no.wikipedia.org`).
        """
        if self.__available_languages is None:
            res = self.wiki_request({"meta": "siteinfo", "siprop": "general|interwikimap"})
            self._check_error_response(res, "interwikimap")
            query = res.get("query", {})
            editions = {iw["prefix"] for iw in query.get("interwikimap", []) if "language" in iw}
            if query.get("general", {}).get("lang"):
                editions.add(query["general"]["lang"])  # the site's own content language
            self.__available_languages = {lang: lang in editions for lang in self.supported_languages}
        return self.__available_languages

    @property
    def logged_in(self) -> bool:
        """bool: Whether the session is logged in to the site.

        Note:
            Not settable; see :py:func:`mediawiki.MediaWiki.login`
        """
        return self._is_logged_in

    def random(self, pages: int = 1) -> str | list[str]:
        """Request a random page title or list of random titles.

        Args:
            pages (int): Number of random pages to return
        Returns:
            str or list: A random page title if `pages` is 1; a list of page titles otherwise
        Raises:
            ValueError: if `pages` is less than 1
        """
        if pages is None or pages < 1:
            raise ValueError("Number of pages must be greater than 0")

        query_params = {"list": "random", "rnnamespace": 0, "rnlimit": pages}

        request = self.wiki_request(query_params)
        titles = [page["title"] for page in request["query"]["random"]]

        return titles[0] if len(titles) == 1 else titles

    @memoize
    def allpages(self, query: str = "", results: int = 10) -> list[str]:
        """List page titles in alphabetical order.

        Args:
            query (str): The title to start listing from; an empty string starts at the beginning
            results (int): The number of pages to return
        Returns:
            list: Page titles, starting with `query` or the first title after it
        Note:
            At most 500 titles are returned
        """
        max_pull = 500
        limit = min(results, max_pull) if results is not None else max_pull
        query_params = {"list": "allpages", "aplimit": limit, "apfrom": query}

        request = self.wiki_request(query_params)

        self._check_error_response(request, query)

        return [page["title"] for page in request["query"]["allpages"]]

    @memoize
    def search(
        self, query: str, results: int = 10, suggestion: bool = False
    ) -> list[str] | tuple[list[str], str | None]:
        """Search the site for pages matching the query.

        Args:
            query (str): Text to search for
            results (int): Number of pages to return; **None** for the maximum
            suggestion (bool): Also return the site's "did you mean" suggestion
        Returns:
            list or tuple: The matching page titles; if `suggestion` is **True**, a tuple of (titles, suggestion),
            where the suggestion is **None** when the site has none
        Raises:
            ValueError: if `query` is empty
        Note:
            At most 500 titles are returned
        """
        self._check_query(query, "Query must be specified")

        max_pull = 500

        search_params = {
            "list": "search",
            "srprop": "",
            "srlimit": min(results, max_pull) if results is not None else max_pull,
            "srsearch": query,
            "sroffset": 0,  # this is what will be used to pull more than the max
        }
        if suggestion:
            search_params["srinfo"] = "suggestion"

        raw_results = self.wiki_request(search_params)

        self._check_error_response(raw_results, query)

        search_results = [d["title"] for d in raw_results["query"]["search"]]

        if suggestion:
            sug = raw_results["query"]["searchinfo"]["suggestion"] if raw_results["query"].get("searchinfo") else None
            return search_results, sug
        return search_results

    @memoize
    def suggest(self, query: str) -> str | None:
        """Suggest a page title for the query.

        Args:
            query (str): Page title or text to search for
        Returns:
            str or None: The top search result, else the site's "did you mean" suggestion, else **None**
        """
        res, suggest = self.search(query, results=1, suggestion=True)
        if res:
            return res[0]
        return suggest or None  # no hits; fall back to the "did you mean" suggestion, if any

    @memoize
    def geosearch(
        self,
        latitude: Decimal | float | None = None,
        longitude: Decimal | float | None = None,
        radius: int = 1000,
        title: str | None = None,
        auto_suggest: bool = True,
        results: int = 10,
    ) -> list[str]:
        """Search for pages that relate to the provided geocoords or near the page.

        Args:
            latitude (decimal.Decimal|float|None): Latitude; must be convertible to a Decimal
            longitude (decimal.Decimal|float|None): Longitude; must be convertible to a Decimal
            radius (int): Radius around the page or coordinates to search, in meters
            title (str|None): Page title to use as the center; this has precedence over latitude and longitude
            auto_suggest (bool): Auto-suggest the page title
            results (int): Number of pages within the radius to return; **None** for the maximum
        Returns:
            list: A listing of page titles
        Raises:
            ValueError: If either the passed latitude or longitude are not coercible to a Decimal
        Note:
            Requires the GeoData extension; at most 500 titles are returned
        Note:
            If the page doesn't match the provided title, try setting auto_suggest to `False`
        """

        def test_lat_long(val):
            """Handle testing lat and long."""
            if not isinstance(val, Decimal):
                error = (
                    "Latitude and Longitude must be specified either as "
                    "a Decimal or in formats that can be coerced into "
                    "a Decimal."
                )
                try:
                    return Decimal(val)
                except (DecimalException, TypeError) as exc:
                    raise ValueError(error) from exc
            return val

        # end local function
        max_pull = 500

        limit = min(results, max_pull) if results is not None else max_pull
        params = {"list": "geosearch", "gsradius": radius, "gslimit": limit}
        if title is not None:
            if auto_suggest:
                title = self._resolve_title(title)
            params["gspage"] = title
        else:
            lat = test_lat_long(latitude)
            lon = test_lat_long(longitude)
            params["gscoord"] = f"{lat}|{lon}"

        raw_results = self.wiki_request(params)

        self._check_error_response(raw_results, title if title else "Page Title Not Provided")

        return [d["title"] for d in raw_results["query"]["geosearch"]]

    @memoize
    def opensearch(self, query: str, results: int = 10, redirect: bool = True) -> list[tuple[str, str, str]]:
        """Execute a MediaWiki opensearch request, similar to search box suggestions.

        The request conforms to the OpenSearch specification.

        Args:
            query (str): Title to search for
            results (int): Number of results to return; **None** for the maximum
            redirect (bool): If **False** return the redirect itself, otherwise resolve redirects
        Returns:
            list: Results as (title, summary, URL) tuples; most sites leave the summary empty
        Raises:
            ValueError: if `query` is empty
        Note:
            At most 500 results are returned
        """
        self._check_query(query, "Query must be specified")
        max_pull = 500

        query_params = {
            "action": "opensearch",
            "search": query,
            "limit": (min(results, max_pull) if results is not None else max_pull),
            "redirects": ("resolve" if redirect else "return"),
            "warningsaserror": True,
            "namespace": "",
        }

        out = self.wiki_request(query_params)

        self._check_error_response(out, query)

        return [(item, out[2][i], out[3][i]) for i, item in enumerate(out[1])]

    @memoize
    def prefixsearch(self, prefix: str, results: int = 10) -> list[str]:
        """Perform a prefix search using the provided prefix string.

        Args:
            prefix (str): Prefix string to use for search
            results (int): Number of pages with the prefix to return; **None** for the maximum
        Returns:
            list: List of page titles
        Raises:
            ValueError: if `prefix` is empty
        Note:
            **Per the documentation:** "The purpose of this module is similar to action=opensearch: to take user
            input and provide the best-matching titles. Depending on the search engine backend, this might include
            typo correction, redirect avoidance, or other heuristics."
        Note:
            At most 500 titles are returned
        """
        self._check_query(prefix, "Prefix must be specified")

        query_params = {
            "list": "prefixsearch",
            "pssearch": prefix,
            "pslimit": ("max" if (results is None or results > 500) else results),
            "psnamespace": 0,
            "psoffset": 0,  # parameterize to skip to later in the list?
        }

        raw_results = self.wiki_request(query_params)

        self._check_error_response(raw_results, prefix)

        return [rec["title"] for rec in raw_results["query"]["prefixsearch"]]

    @memoize
    def summary(self, title: str, sentences: int = 0, chars: int = 0, auto_suggest: bool = True, redirect: bool = True):
        """Get the summary for the title in question.

        Args:
            title (str): Page title to summarize
            sentences (int): Number of sentences to return in summary
            chars (int): Number of characters to return in summary
            auto_suggest (bool): Run auto-suggest on title before summarizing
            redirect (bool): Use page redirect on title before summarizing
        Returns:
            str: The summarized results of the page
        Raises:
            :py:func:`mediawiki.exceptions.PageError`: if the page does not exist
            :py:func:`mediawiki.exceptions.DisambiguationError`: if the title is a disambiguation page
        Note:
            Precedence for parameters: sentences then chars; if both are 0 then the entire first section is returned
        Note:
            If the page doesn't match the provided title, try setting auto_suggest to `False`
        """
        page_info = self.page(title, auto_suggest=auto_suggest, redirect=redirect)
        return page_info.summarize(sentences, chars)

    @memoize
    def categorymembers(
        self, category: str, results: int = 10, subcategories: bool = True
    ) -> list[str] | tuple[list[str], list[str]]:
        """Get the members of a category: pages and subcategories.

        Args:
            category (str): Category name, without the category prefix (see the `category_prefix` setting)
            results (int): Number of members to return
            subcategories (bool): Include subcategories (**True**) or not (**False**)

        Returns:
            list or tuple: A tuple of ([pages], [subcategories]) if `subcategories` is **True**; otherwise the list
            of pages
        Raises:
            ValueError: if `category` is empty
        Note:
            Set results to **None** to get all results
        """
        self._check_query(category, "Category must be specified")

        max_pull = 500
        search_params = {
            "list": "categorymembers",
            "cmprop": "ids|title|type",
            "cmtype": ("page|subcat|file" if subcategories else "page|file"),
            "cmlimit": (min(results, max_pull) if results is not None else max_pull),
            "cmtitle": f"{self.config.category_prefix}:{category}",
        }
        pages = []
        subcats = []
        returned_results = 0
        finished = False
        last_cont: dict = {}
        while not finished:
            params = search_params.copy()
            params.update(last_cont)
            raw_res = self.wiki_request(params)

            self._check_error_response(raw_res, category)

            current_pull = len(raw_res["query"]["categorymembers"])
            for rec in raw_res["query"]["categorymembers"]:
                if rec["type"] in ("page", "file"):
                    pages.append(rec["title"])
                elif rec["type"] == "subcat":
                    tmp = rec["title"]
                    if tmp.startswith(self.config.category_prefix):
                        tmp = tmp[len(self.config.category_prefix) + 1 :]
                    subcats.append(tmp)

            # MediaWiki < 1.26 used "query-continue"; newer versions use "continue"
            cont = raw_res.get("query-continue", False)
            cont = cont["categorymembers"] if cont and "categorymembers" in cont else raw_res.get("continue", False)

            if cont is False or last_cont == cont:
                break

            returned_results += current_pull
            if results is None or (results - returned_results > 0):
                last_cont = cont
            else:
                finished = True

            if results is not None and results - returned_results < max_pull:
                search_params["cmlimit"] = results - returned_results
        # end while loop

        return (pages, subcats) if subcategories else pages

    def categorytree(self, category: str | list[str], depth: int | None = 5) -> dict[str, Any]:
        """Generate the Category Tree for the given categories.

        Args:
            category (str or list): Category name, or a list of names, without the category prefix
            depth (int|None): Depth to traverse the tree
        Returns:
            dict: Category tree structure
        Raises:
            ValueError: if `category` is empty or `depth` is less than 1
        Note:
            Set depth to **None** to get the whole tree
        Note:
            Return Data Structure: Subcategory contains the same recursive structure

            >>> {
                    'category': {
                        'depth': Number,
                        'links': list,
                        'parent-categories': list,
                        'sub-categories': dict
                    }
                }

        .. versionadded:: 0.3.10
        """
        # make it simple to use both a list or a single category term
        cats = [category] if not isinstance(category, list) else category

        self.__category_parameter_verification(cats, depth, category)

        results: dict = {}
        categories: dict = {}
        links: dict = {}

        for cat in [x for x in cats if x]:
            self.__cat_tree_rec(cat, depth, results, 0, categories, links)
        return results

    def page(self, title=None, pageid=None, auto_suggest=True, redirect=True, preload=False):
        """Get MediaWiki page based on the provided title or pageid.

        Args:
            title (str): Page title
            pageid (int): MediaWiki page identifier
            auto_suggest (bool): **True:** Allow page title auto-suggest
            redirect (bool): **True:** Follow page redirects
            preload (bool): **True:** Load most page properties
        Returns:
            MediaWikiPage: The page
        Raises:
            ValueError: when title is blank or None and no pageid is provided
            :py:func:`mediawiki.exceptions.PageError`: if page does not exist
            :py:func:`mediawiki.exceptions.DisambiguationError`: if the page is a disambiguation page
            :py:func:`mediawiki.exceptions.RedirectError`: if the page redirects and `redirect` is **False**
        Note:
            Title takes precedence over pageid if both are provided
        Note:
            With auto_suggest, the exact title is tried first; search suggestions are only used when no page
            with that title exists
        """
        if (title is None or title.strip() == "") and pageid is None:
            raise ValueError("Either a title or a pageid must be specified")
        if title:
            if auto_suggest:
                # Many wikis don't run CirrusSearch, so the top search hit is often not the exact title.
                # Only fall back to a suggestion when the title as given doesn't exist.
                try:
                    return MediaWikiPage(self, title, redirect=redirect, preload=preload)
                except PageError:
                    pass
                temp_title = self.suggest(title)
                if temp_title is None or temp_title == title:  # page doesn't exist
                    raise PageError(title=title)
                title = temp_title
            return MediaWikiPage(self, title, redirect=redirect, preload=preload)
        return MediaWikiPage(self, pageid=pageid, redirect=redirect, preload=preload)

    def wiki_request(self, params: dict[str, Any]) -> dict[Any, Any]:
        """Make a request to the MediaWiki API using the given parameters.

        Args:
            params (dict): Request parameters; `format` is set to `json`, and `action` defaults to `query`
        Returns:
            dict: The parsed JSON response
        Raises:
            :py:func:`mediawiki.exceptions.HTTPTimeoutError`: if the site is overloaded (HTTP 429 or 5xx)
            :py:func:`mediawiki.exceptions.MediaWikiForbidden`: if the site refuses the request (HTTP 403 or a
                bot-protection challenge)
            :py:func:`mediawiki.exceptions.MediaWikiException`: if the response isn't JSON
            requests.exceptions.RequestException: for network errors, including the `timeout` setting expiring
        Note:
            Useful when wanting to query the MediaWiki site for some value that is not part of the wrapper API.
            The request uses the settings in :py:attr:`config`, including the rate limit
        """
        params["format"] = "json"
        if "action" not in params:
            params["action"] = "query"

        min_interval = self.config.rate_limit  # seconds between requests; None or 0 means no limit
        last_call = self._rate_limit_last_call
        if min_interval and last_call is not None:
            remaining = min_interval - (time.monotonic() - last_call)
            if remaining > 0:
                time.sleep(remaining)

        req = self._get_response(params)

        if min_interval:
            self._rate_limit_last_call = time.monotonic()

        return req

    # Protected functions
    def _get_site_info(self):
        """Parse out the Wikimedia site information including API Version and Extensions."""
        response = self.wiki_request({"meta": "siteinfo", "siprop": "extensions|general"})

        # parse what we need out here!
        query = response.get("query", None)
        if query is None or query.get("general", None) is None:
            raise MediaWikiException("Missing query in response")

        gen = query.get("general", None)

        # generator looks like "MediaWiki 1.43.0", "MediaWiki 1.44.0-wmf.5" or "MediaWiki 1.39.4+dfsg"
        match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", gen.get("generator", ""))
        if match is None:
            raise MediaWikiException(f"Unable to parse MediaWiki version from {gen.get('generator')!r}")
        self._api_version = tuple(int(x) for x in match.groups() if x is not None)
        self._api_version_str = ".".join([str(x) for x in self._api_version])

        # parse the base url out
        tmp = gen.get("server", "")
        if tmp == "":
            raise MediaWikiException("Unable to parse base url")
        if tmp.startswith("http://") or tmp.startswith("https://"):
            self._base_url = tmp
        elif gen["base"].startswith("https:"):
            self._base_url = f"https:{tmp}"
        else:
            self._base_url = f"http:{tmp}"

        self._extensions = sorted({ext["name"] for ext in query.get("extensions", []) if "name" in ext})

    # end _get_site_info

    def _resolve_title(self, title: str) -> str | None:
        """Return the canonical title (following redirects) if it exists, otherwise the search suggestion."""
        res = self.wiki_request({"titles": title, "redirects": ""})
        pages = res.get("query", {}).get("pages", {})
        for page in pages.values():
            if "missing" not in page and "invalid" not in page:
                return page["title"]
        return self.suggest(title)

    @staticmethod
    def _check_error_response(response, query: str):
        """Check for default error messages and throw correct exception."""
        if "error" in response:
            http_error = ["HTTP request timed out.", "Pool queue is full"]
            geo_error = [
                "Page coordinates unknown.",
                "One of the parameters gscoord, gspage, gsbbox is required",
                "Invalid coordinate provided",
            ]
            err = response["error"]["info"]
            if err in http_error:
                raise HTTPTimeoutError(query)
            if err in geo_error:
                raise MediaWikiGeoCoordError(err)
            raise MediaWikiException(err)

    @staticmethod
    def _check_query(value, message: str):
        """Check if the query is 'valid'."""
        if value is None or value.strip() == "":
            raise ValueError(message)

    @staticmethod
    def __category_parameter_verification(cats, depth, category):
        # parameter verification
        if len(cats) == 1 and (cats[0] is None or cats[0] == ""):
            msg = (
                "CategoryTree: Parameter 'category' must either "
                "be a list of one or more categories or a string; "
                f"provided: '{category}'"
            )
            raise ValueError(msg)

        if depth is not None and depth < 1:
            msg = "CategoryTree: Parameter 'depth' must be either None (for the full tree) or be greater than 0"
            raise ValueError(msg)

    def __cat_tree_rec(
        self,
        cat: str,
        depth: int | None,
        tree: dict[str, Any],
        level: int,
        categories: dict[str, Any],
        links: dict[str, Any],
    ):
        """Recursive function to build out the tree."""
        tree[cat] = {}
        tree[cat]["depth"] = level
        tree[cat]["sub-categories"] = {}
        tree[cat]["links"] = []
        tree[cat]["parent-categories"] = []
        parent_cats = []

        if cat not in categories:
            tries = 0
            while True:
                if tries > 10:
                    raise MediaWikiCategoryTreeError(cat)
                try:
                    # category titles are exact; a search suggestion would point at the wrong page
                    pag = self.page(f"{self.config.category_prefix}:{cat}", auto_suggest=False)
                    categories[cat] = pag
                    parent_cats = categories[cat].categories
                    links[cat] = self.categorymembers(cat, results=None, subcategories=True)
                    break
                except PageError as exc:
                    raise PageError(f"{self.config.category_prefix}:{cat}") from exc
                except (rex.RequestException, HTTPTimeoutError):
                    # transient network / server trouble: back off and retry
                    tries = tries + 1
                    time.sleep(1)
        else:
            parent_cats = categories[cat].categories

        tree[cat]["parent-categories"].extend(parent_cats)
        tree[cat]["links"].extend(links[cat][0])

        if depth and level >= depth:
            for ctg in links[cat][1]:
                tree[cat]["sub-categories"][ctg] = None
        else:
            for ctg in links[cat][1]:
                self.__cat_tree_rec(
                    ctg,
                    depth,
                    tree[cat]["sub-categories"],
                    level + 1,
                    categories,
                    links,
                )

    def _request_options(self) -> dict[str, Any]:
        """Return the per-request settings from `config`, so a change applies to the next request."""
        return {
            "headers": {"User-Agent": self.config.user_agent},
            "proxies": self.config.proxies,
            "verify": self.config.verify_ssl,
            "auth": self.config.http_auth,
            "timeout": self.config.timeout,
        }

    def _get_response(self, params: dict[str, Any]) -> dict[str, Any]:
        """Wrap the call to the requests package."""
        r = self._session.get(self._api_url, params=params, **self._request_options())
        return self._parse_response(r)

    def _post_response(self, params: dict[str, Any]) -> dict[str, Any]:
        """Wrap a post call to the requests package."""
        r = self._session.post(self._api_url, data=params, **self._request_options())
        return self._parse_response(r)

    def _parse_response(self, r: requests.Response) -> dict[str, Any]:
        """Turn a requests response into the decoded JSON, raising a descriptive error otherwise."""
        if r.headers.get("cf-mitigated") == "challenge":
            raise MediaWikiForbidden(
                f"{self.api_url} returned a bot-protection challenge (HTTP {r.status_code}); the site is blocking "
                "automated requests. Set a descriptive user_agent and, if it persists, contact the site's "
                "administrators about API access."
            )
        if r.status_code == 403:
            raise MediaWikiForbidden(f"{self.api_url} returned a 403 Forbidden; you may need to login!")
        if r.status_code == 429 or r.status_code >= 500:
            raise HTTPTimeoutError(f"{self.api_url} (HTTP {r.status_code})")
        try:
            return r.json()
        except (JSONDecodeError, ValueError) as exc:
            ctype = r.headers.get("content-type", "unknown")
            raise MediaWikiException(
                f"{self.api_url} returned a non-JSON response (HTTP {r.status_code}, content-type {ctype}); "
                "check that the URL points at the site's api.php"
            ) from exc


# end MediaWiki class
