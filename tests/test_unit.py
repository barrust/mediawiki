"""
Offline unit tests: exceptions, utilities, HTML-to-text conversion, response handling and site info parsing
"""

import io
import sys
import time
import unittest
from unittest import mock

import requests

from mediawiki import (
    DisambiguationError,
    HTTPTimeoutError,
    MediaWiki,
    MediaWikiAPIURLError,
    MediaWikiCategoryTreeError,
    MediaWikiException,
    MediaWikiGeoCoordError,
    MediaWikiLoginError,
    PageError,
    RedirectError,
)
from mediawiki.configuration import DEFAULT_USER_AGENT, Configuration, validate_lang
from mediawiki.exceptions import MediaWikiForbidden
from mediawiki.mediawikipage import MediaWikiPage, _absolute_src, html_to_text
from mediawiki.utilities import is_relative_url, memoize, str_or_unicode


class TestExceptions(unittest.TestCase):
    def test_mediawiki_exception(self):
        err = MediaWikiException("Unknown Error")
        self.assertEqual(err.error, "Unknown Error")
        self.assertEqual(err.message, 'An unknown error occurred: "Unknown Error". Please report it on GitHub!')
        self.assertEqual(str(err), err.message)

    def test_page_error(self):
        self.assertEqual(PageError(title="x").message, '"x" does not match any pages. Try another query!')
        self.assertEqual(PageError(pageid=7).message, 'Page id "7" does not match any pages. Try another id!')
        err = PageError()
        self.assertEqual(err.title, "")
        self.assertEqual(err.message, '"" does not match any pages. Try another query!')

    def test_redirect_error(self):
        err = RedirectError("x")
        self.assertEqual(err.title, "x")
        self.assertIn("resulted in a redirect", str(err))

    def test_disambiguation_error(self):
        details = [{"title": "B", "description": "b"}]
        err = DisambiguationError("x", ["B", "A"], "https://example.org/x", details)
        self.assertEqual(err.options, ["A", "B"])
        self.assertEqual(err.unordered_options, ["B", "A"])
        self.assertEqual(err.url, "https://example.org/x")
        self.assertEqual(err.details, details)
        self.assertEqual(err.message, '\n"x" may refer to: \n  A\n  B')

    def test_http_timeout(self):
        err = HTTPTimeoutError("query")
        self.assertEqual(err.query, "query")
        self.assertEqual(
            err.message,
            'Searching for "query" resulted in a timeout. Try again in a few seconds, and consider setting '
            "rate_limit (the minimum seconds between requests).",
        )

    def test_api_url_error(self):
        err = MediaWikiAPIURLError("https://example.org")
        self.assertEqual(err.api_url, "https://example.org")
        self.assertEqual(err.message, "https://example.org is not a valid MediaWiki API URL")

    def test_geo_coord_error(self):
        err = MediaWikiGeoCoordError("bad")
        self.assertEqual(err.error, "bad")
        self.assertIn("bad", err.message)

    def test_category_tree_error(self):
        self.assertEqual(MediaWikiCategoryTreeError("Chess").category, "Chess")

    def test_login_error(self):
        err = MediaWikiLoginError("nope")
        self.assertEqual(err.error, "nope")
        self.assertEqual(str(err), "nope")

    def test_forbidden(self):
        self.assertEqual(str(MediaWikiForbidden("forbidden")), "forbidden")


class TestUtilities(unittest.TestCase):
    def test_relative_url(self):
        self.assertIs(is_relative_url("http://www.google.com"), False)
        self.assertIs(is_relative_url("ftp://somewhere.out.there"), False)
        self.assertIs(is_relative_url("//cdn.somewhere.out.there/over.js"), False)
        self.assertIs(is_relative_url("/wiki/Chess"), True)
        self.assertIsNone(is_relative_url("#Chess_board"))

    def test_str_or_unicode(self):
        self.assertEqual(str_or_unicode("Ærø"), "Ærø")

    def test_str_or_unicode_ascii_stdout(self):
        with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="ascii")):
            self.assertEqual(str_or_unicode("Ærø"), "\\xc6r\\xf8")

    def test_str_or_unicode_no_stdout(self):
        with mock.patch.object(sys, "stdout", None):
            self.assertEqual(str_or_unicode("Ærø"), "Ærø")


class TestMemoize(unittest.TestCase):
    """the cache keys on the call's arguments matched to the method's parameters"""

    class Site:
        def __init__(self):
            self.memoized = {}
            self.config = Configuration()
            self.calls = 0

        @memoize
        def search(self, query, results=10, suggestion=False):
            self.calls += 1
            return f"{query}/{results!r}/{suggestion}"

    def setUp(self):
        self.site = self.Site()

    def test_repeat_call_is_cached(self):
        self.assertEqual(self.site.search("x"), "x/10/False")
        self.assertEqual(self.site.search("x"), "x/10/False")
        self.assertEqual(self.site.calls, 1)

    def test_positional_and_keyword_share_an_entry(self):
        self.site.search("x", 5)
        self.site.search("x", results=5)
        self.site.search(query="x", results=5, suggestion=False)
        self.assertEqual(self.site.calls, 1)
        self.assertEqual(len(self.site.memoized["search"]), 1)

    def test_explicit_defaults_share_an_entry(self):
        self.site.search("x")
        self.site.search("x", 10, False)
        self.assertEqual(self.site.calls, 1)

    def test_key_records_the_values_used(self):
        self.site.search("x", 5)
        (key,) = self.site.memoized["search"]
        self.assertEqual(key, (("query", "x"), ("results", 5), ("suggestion", False)))

    def test_different_values_stay_separate(self):
        self.assertEqual(self.site.search("x", results="5"), "x/'5'/False")
        self.assertEqual(self.site.search("x", results=5), "x/5/False")
        self.assertEqual(self.site.calls, 2)

    def test_unhashable_argument_is_not_cached(self):
        self.assertEqual(self.site.search(["x"]), "['x']/10/False")
        self.assertEqual(self.site.search(["x"]), "['x']/10/False")
        self.assertEqual(self.site.calls, 2)
        self.assertNotIn("search", self.site.memoized)

    def test_invalid_call_raises_normally(self):
        with self.assertRaises(TypeError):
            self.site.search("x", nonsense=1)

    def test_cache_off(self):
        self.site.config.use_cache = False
        self.site.search("x")
        self.site.search("x")
        self.assertEqual(self.site.calls, 2)
        self.assertEqual(self.site.memoized, {})

    def _fill(self, *queries):
        for query in queries:
            self.site.search(query)

    def test_cache_size_drops_least_recently_used(self):
        self.site.config.cache_size = 2
        self._fill("a", "b")
        self.site.search("a")  # "a" is now more recently used than "b"
        self._fill("c")
        self.assertEqual([dict(key)["query"] for key in self.site.memoized["search"]], ["a", "c"])
        calls = self.site.calls
        self.site.search("a")
        self.assertEqual(self.site.calls, calls)  # still cached
        self.site.search("b")
        self.assertEqual(self.site.calls, calls + 1)  # was dropped

    def test_cache_size_is_per_method(self):
        class Site(self.Site):
            @memoize
            def other(self, query):
                return query

        site = Site()
        site.config.cache_size = 1
        site.search("a")
        site.other("a")
        self.assertEqual(len(site.memoized["search"]), 1)
        self.assertEqual(len(site.memoized["other"]), 1)

    def test_cache_size_none_is_unlimited(self):
        self.site.config.cache_size = None
        self._fill(*(str(i) for i in range(1500)))
        self.assertEqual(len(self.site.memoized["search"]), 1500)

    def test_default_cache_size(self):
        self._fill(*(str(i) for i in range(1005)))
        self.assertEqual(len(self.site.memoized["search"]), 1000)

    def test_failed_refresh_keeps_the_entry(self):
        """if refreshing an expired result raises, the old result stays cached"""

        class Site(self.Site):
            failing = False

            @memoize
            def lookup(self, query):
                if self.failing:
                    raise RuntimeError("down")
                return query

        site = Site()
        site.config.cache_ttl = 2
        with mock.patch("mediawiki.utilities.time.time", return_value=1000.0):
            site.lookup("x")
        site.failing = True
        with mock.patch("mediawiki.utilities.time.time", return_value=1003.0), self.assertRaises(RuntimeError):
            site.lookup("x")
        self.assertEqual(list(site.memoized["lookup"].values()), [(1000.0, "x")])

    def test_cache_ttl(self):
        self.site.config.cache_ttl = 2
        with mock.patch("mediawiki.utilities.time.time", return_value=1000.0):
            self.site.search("x")
        with mock.patch("mediawiki.utilities.time.time", return_value=1001.0):
            self.site.search("x")
        self.assertEqual(self.site.calls, 1)
        with mock.patch("mediawiki.utilities.time.time", return_value=1003.0):
            self.site.search("x")
        self.assertEqual(self.site.calls, 2)


class TestZeroRateLimitWait(unittest.TestCase):
    """MediaWiki(rate_limit=0) means no wait between requests"""

    def test_zero_wait_is_kept_and_never_sleeps(self):
        with mock.patch.object(MediaWiki, "_get_site_info"):
            wiki = MediaWiki(rate_limit=0)
        self.assertEqual(wiki.config.rate_limit, 0.0)
        with (
            mock.patch.object(MediaWiki, "_get_response", return_value={"query": {}}),
            mock.patch("mediawiki.mediawiki.time.sleep") as sleep,
        ):
            for _ in range(3):
                wiki.wiki_request({"meta": "siteinfo"})
        sleep.assert_not_called()


class TestRateLimitWait(unittest.TestCase):
    """rate_limit is the minimum number of seconds between requests"""

    def test_waits_the_remaining_time(self):
        with mock.patch.object(MediaWiki, "_get_site_info"):
            wiki = MediaWiki(rate_limit=1)
        with (
            mock.patch.object(MediaWiki, "_get_response", return_value={"query": {}}),
            mock.patch("mediawiki.mediawiki.time.monotonic", side_effect=[100.0, 100.25, 101.0]),
            mock.patch("mediawiki.mediawiki.time.sleep") as sleep,
        ):
            wiki.wiki_request({"meta": "siteinfo"})  # first request: nothing to wait for
            wiki.wiki_request({"meta": "siteinfo"})  # 0.25 s later
        sleep.assert_called_once_with(0.75)

    def test_no_limit_never_sleeps(self):
        with mock.patch.object(MediaWiki, "_get_site_info"):
            wiki = MediaWiki()
        self.assertIsNone(wiki.config.rate_limit)
        with (
            mock.patch.object(MediaWiki, "_get_response", return_value={"query": {}}),
            mock.patch("mediawiki.mediawiki.time.sleep") as sleep,
        ):
            for _ in range(3):
                wiki.wiki_request({"meta": "siteinfo"})
        sleep.assert_not_called()
        self.assertIsNone(wiki._rate_limit_last_call)


class TestCacheSizeSetting(unittest.TestCase):
    """cache_size lives on the configuration and is applied as results are cached"""

    def _site(self, **kwargs):
        with mock.patch.object(MediaWiki, "_get_site_info"):
            return MediaWiki(**kwargs)

    def test_default_and_init(self):
        self.assertEqual(self._site().config.cache_size, 1000)
        self.assertIsNone(self._site(cache_size=None).config.cache_size)
        self.assertEqual(self._site(cache_size=5).config.cache_size, 5)
        with self.assertRaises(ValueError):
            self._site(cache_size=0)

    def test_lowering_trims_on_next_call(self):
        """each method's cache is trimmed, oldest first, the next time that method caches a result"""
        wiki = self._site()
        wiki.memoized["search"] = {(("query", str(i)),): (0.0, [str(i)]) for i in range(10)}
        wiki.config.cache_size = 4
        with mock.patch.object(MediaWiki, "wiki_request", return_value={"query": {"search": []}}):
            wiki.search("new")
        queries = [dict(key)["query"] for key in wiki.memoized["search"]]
        self.assertEqual(queries, ["7", "8", "9", "new"])

    def test_invalid_value_keeps_setting(self):
        wiki = self._site(cache_size=5)
        with self.assertRaises(ValueError):
            wiki.config.cache_size = -1
        self.assertEqual(wiki.config.cache_size, 5)


class TestSectionText(unittest.TestCase):
    """MediaWikiPage.section() splits the plain text content at heading lines only"""

    CONTENT = (
        "Intro where x == y holds.\n\n"
        "== Operators ==\nUse a == b to compare.\nAnd a != b otherwise.\n\n"
        "=== Details ===\nMore about ==.\n\n"
        "== Empty ==\n\n"
        "=== Child ===\nOnly the child has text.\n\n"
        "== Last ==\nThe end.\n\n"
        "== Last ==\nA second section with the same title.\n"
    )

    def setUp(self):
        self.page = MediaWikiPage.__new__(MediaWikiPage)
        self.page._content = self.CONTENT

    def test_intro(self):
        self.assertEqual(self.page.section(None), "Intro where x == y holds.")
        self.assertEqual(self.page.section(""), "Intro where x == y holds.")

    def test_equals_signs_in_text(self):
        self.assertEqual(self.page.section("Operators"), "Use a == b to compare.\nAnd a != b otherwise.")

    def test_sub_section(self):
        self.assertEqual(self.page.section("Details"), "More about ==.")

    def test_empty_section(self):
        self.assertIsNone(self.page.section("Empty"))
        self.assertEqual(self.page.section("Child"), "Only the child has text.")

    def test_last_and_duplicate_titles(self):
        self.assertEqual(self.page.section("Last"), "The end.")

    def test_missing(self):
        self.assertIsNone(self.page.section("Nope"))
        self.assertIsNone(self.page.section("Operators =="))

    def test_title_must_match_exactly(self):
        self.assertIsNone(self.page.section("Operator"))
        self.assertIsNone(self.page.section("operators"))

    def test_no_headings(self):
        self.page._content = "Just one paragraph with a == b."
        self.assertEqual(self.page.section(None), "Just one paragraph with a == b.")
        self.assertIsNone(self.page.section("Anything"))

    def test_not_headings(self):
        """lines of only "=", or with unbalanced "=", are text"""
        self.page._content = "Intro.\n====\n= a ==\n== Real ==\nText.\n"
        self.assertEqual(self.page.section(None), "Intro.\n====\n= a ==")
        self.assertEqual(self.page.section("Real"), "Text.")

    def test_long_lines_stay_fast(self):
        """heading detection is linear; a backtracking regex took tens of seconds on lines like these"""
        for line in ("=" * 100_000, "== " + " " * 100_000 + "x", "=" * 100_000 + " x"):
            self.page._content = f"Intro.\n{line}\n== Real ==\nText.\n"
            start = time.perf_counter()
            self.assertEqual(self.page.section("Real"), "Text.")
            self.assertLess(time.perf_counter() - start, 1.0)


class TestAbsoluteSrc(unittest.TestCase):
    def test_forms(self):
        base = "https://wiki.example.org"
        self.assertEqual(_absolute_src("//cdn.example.org/a.png", base), "https://cdn.example.org/a.png")
        self.assertEqual(_absolute_src("/images/a.png", base), "https://wiki.example.org/images/a.png")
        self.assertEqual(_absolute_src("https://cdn.example.org/a.png", base), "https://cdn.example.org/a.png")


class TestHtmlToText(unittest.TestCase):
    def test_headings_and_paragraphs(self):
        html = (
            '<div class="mw-parser-output"><p>Intro <b>text</b>.</p>'
            '<div class="mw-heading mw-heading2"><h2 id="One">One</h2><span class="mw-editsection">[edit]</span></div>'
            '<p>First.</p><h3><span class="mw-headline" id="Two">Two</span></h3><ul><li>a</li><li>b</li></ul></div>'
        )
        self.assertEqual(html_to_text(html), "Intro text.\n\n== One ==\nFirst.\n\n=== Two ===\na\nb")

    def test_strips_non_text(self):
        html = (
            '<div class="mw-parser-output"><table class="infobox"><tr><td>box</td></tr></table>'
            '<div class="hatnote">For other uses</div><aside>side</aside><div class="sidebar"><p>Related</p></div>'
            '<p>Body<sup class="reference">[1]</sup>.</p><style>.x{}</style><figure>pic</figure></div>'
        )
        self.assertEqual(html_to_text(html), "Body.")

    def test_keeps_wrapping_divs(self):
        html = '<div class="mw-parser-output"><div class="wrapper"><h2>Head</h2><p>Kept.</p></div></div>'
        self.assertEqual(html_to_text(html), "== Head ==\nKept.")

    def test_empty(self):
        self.assertEqual(html_to_text(""), "")
        self.assertEqual(html_to_text(None), "")


class TestResponseHandling(unittest.TestCase):
    """MediaWiki._parse_response turns HTTP responses into JSON or descriptive errors"""

    @staticmethod
    def _response(status, body, headers=None):
        resp = requests.Response()
        resp.status_code = status
        resp._content = body.encode("utf-8")
        resp.headers.update(headers or {})
        return resp

    def setUp(self):
        self.wiki = MediaWiki.__new__(MediaWiki)
        self.wiki.config = Configuration()
        self.wiki._api_url = "https://example.org/w/api.php"

    def test_json(self):
        resp = self._response(200, '{"query": {}}', {"content-type": "application/json"})
        self.assertEqual(self.wiki._parse_response(resp), {"query": {}})

    def test_bot_challenge(self):
        resp = self._response(403, "<html>Just a moment...</html>", {"cf-mitigated": "challenge"})
        with self.assertRaises(MediaWikiForbidden) as ctx:
            self.wiki._parse_response(resp)
        self.assertIn("bot-protection challenge", str(ctx.exception))

    def test_forbidden(self):
        with self.assertRaises(MediaWikiForbidden) as ctx:
            self.wiki._parse_response(self._response(403, "no"))
        self.assertIn("403 Forbidden", str(ctx.exception))

    def test_rate_limited_or_server_error(self):
        for status in (429, 500, 503):
            with self.assertRaises(HTTPTimeoutError) as ctx:
                self.wiki._parse_response(self._response(status, "busy"))
            self.assertIn(f"HTTP {status}", ctx.exception.query)

    def test_not_json(self):
        resp = self._response(200, "<html>not the api</html>", {"content-type": "text/html"})
        with self.assertRaises(MediaWikiException) as ctx:
            self.wiki._parse_response(resp)
        self.assertIn("non-JSON", str(ctx.exception))
        self.assertIn("text/html", str(ctx.exception))

    def test_get_and_post_use_session(self):
        session = mock.Mock()
        session.get.return_value = self._response(200, '{"a": 1}')
        session.post.return_value = self._response(200, '{"b": 2}')
        self.wiki._session = session
        self.assertEqual(self.wiki._get_response({"x": 1}), {"a": 1})
        self.assertEqual(self.wiki._post_response({"y": 2}), {"b": 2})
        options = {
            "headers": {"User-Agent": DEFAULT_USER_AGENT},
            "proxies": None,
            "verify": True,
            "auth": None,
            "timeout": 15.0,
        }
        session.get.assert_called_once_with("https://example.org/w/api.php", params={"x": 1}, **options)
        session.post.assert_called_once_with("https://example.org/w/api.php", data={"y": 2}, **options)


class TestStartupErrors(unittest.TestCase):
    """MediaWiki() reports an unreachable site as MediaWikiAPIURLError (network failures can't be recorded)"""

    URL = "https://no-such-wiki.example/w/api.php"

    def test_connection_error(self):
        error = requests.exceptions.ConnectionError("Name or service not known")
        with (
            mock.patch.object(requests.Session, "get", side_effect=error),
            self.assertRaises(MediaWikiAPIURLError) as ctx,
        ):
            MediaWiki(url=self.URL)
        self.assertEqual(ctx.exception.api_url, self.URL)
        self.assertIs(ctx.exception.__cause__, error)

    def test_timeout(self):
        with (
            mock.patch.object(requests.Session, "get", side_effect=requests.exceptions.ConnectTimeout("slow")),
            self.assertRaises(MediaWikiAPIURLError),
        ):
            MediaWiki(url=self.URL)

    def test_connection_error_during_login(self):
        with (
            mock.patch.object(requests.Session, "get", side_effect=requests.exceptions.ConnectionError("down")),
            self.assertRaises(MediaWikiAPIURLError),
        ):
            MediaWiki(url=self.URL, username="user", password="pass")

    def test_login_failure_still_raises_login_error(self):
        with (
            mock.patch.object(MediaWiki, "login", side_effect=MediaWikiLoginError("bad password")),
            self.assertRaises(MediaWikiLoginError),
        ):
            MediaWiki(url=self.URL, username="user", password="pass")


class TestLanguageCodes(unittest.TestCase):
    """the language code becomes part of the API host name, so only real language codes are accepted"""

    VALID = ["en", "FR", "simple", "zh-min-nan", "be-x-old", "roa-tara", "nds-nl"]
    INVALID = ["evil.example/x?", "attacker.example#", "en.evil", "a/b", "en wiki", "-en", "en-", "en--x", "", "x" * 51]

    def test_valid(self):
        for lang in self.VALID:
            self.assertEqual(validate_lang(lang), lang.lower())

    def test_invalid(self):
        for lang in self.INVALID:
            with self.assertRaises(ValueError, msg=lang):
                validate_lang(lang)

    def test_mediawiki_init_sends_no_request(self):
        with mock.patch.object(requests.Session, "get") as get, self.assertRaises(ValueError):
            MediaWiki(lang="evil.example/x?")
        get.assert_not_called()

    def _site(self):
        with mock.patch.object(MediaWiki, "_get_site_info"):
            return MediaWiki()

    def test_language_is_read_only(self):
        wiki = self._site()
        with self.assertRaises(AttributeError):
            wiki.language = "attacker.example#"
        self.assertEqual(wiki.language, "en")
        self.assertEqual(wiki.api_url, "https://en.wikipedia.org/w/api.php")

    def test_set_api_url(self):
        wiki = self._site()
        with mock.patch.object(requests.Session, "get") as get, self.assertRaises(ValueError):
            wiki.set_api_url(lang="evil.example/x?")
        get.assert_not_called()
        self.assertEqual(wiki.language, "en")
        self.assertEqual(wiki.api_url, "https://en.wikipedia.org/w/api.php")


class TestSiteInfoParsing(unittest.TestCase):
    """MediaWiki._get_site_info against unusual site info responses"""

    def _site_info(self, general, extensions=None):
        wiki = MediaWiki.__new__(MediaWiki)
        wiki.config = Configuration()
        response = {"query": {"general": general}}
        if extensions is not None:
            response["query"]["extensions"] = extensions
        with mock.patch.object(MediaWiki, "wiki_request", return_value=response):
            wiki._get_site_info()
        return wiki

    def test_versions(self):
        for generator, expected in [
            ("MediaWiki 1.43.0", "1.43.0"),
            ("MediaWiki 1.44.0-wmf.5", "1.44.0"),
            ("MediaWiki 1.39.4+dfsg-1", "1.39.4"),
            ("MediaWiki 1.27", "1.27"),
        ]:
            wiki = self._site_info({"generator": generator, "server": "https://x.org", "base": "https://x.org/"})
            self.assertEqual(wiki.api_version, expected, generator)

    def test_bad_version(self):
        with self.assertRaises(MediaWikiException):
            self._site_info({"generator": "Something else", "server": "https://x.org"})

    def test_protocol_relative_server(self):
        https = self._site_info({"generator": "MediaWiki 1.43", "server": "//x.org", "base": "https://x.org/wiki/M"})
        self.assertEqual(https.base_url, "https://x.org")
        http = self._site_info({"generator": "MediaWiki 1.43", "server": "//x.org", "base": "http://x.org/wiki/M"})
        self.assertEqual(http.base_url, "http://x.org")

    def test_missing_server(self):
        with self.assertRaises(MediaWikiException):
            self._site_info({"generator": "MediaWiki 1.43", "server": ""})

    def test_extensions(self):
        wiki = self._site_info(
            {"generator": "MediaWiki 1.43", "server": "https://x.org"},
            [{"name": "B"}, {"name": "A"}, {"name": "B"}, {"type": "no name"}],
        )
        self.assertEqual(wiki.extensions, ["A", "B"])
        self.assertEqual(self._site_info({"generator": "MediaWiki 1.43", "server": "https://x.org"}).extensions, [])

    def test_missing_query(self):
        wiki = MediaWiki.__new__(MediaWiki)
        wiki.config = Configuration()
        with (
            mock.patch.object(MediaWiki, "wiki_request", return_value={}),
            self.assertRaises(MediaWikiException),
        ):
            wiki._get_site_info()

    def test_empty_defaults(self):
        wiki = MediaWiki.__new__(MediaWiki)
        wiki._base_url = None
        wiki._extensions = None
        self.assertEqual(wiki.base_url, "")
        self.assertEqual(wiki.extensions, [])


if __name__ == "__main__":
    unittest.main()
