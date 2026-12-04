"""
MediaWiki site object: setup, configuration properties, caching, rate limiting, login, languages and
switching API URLs
"""

import time
import unittest
from datetime import timedelta
from unittest import mock

from mediawiki import MediaWiki, MediaWikiAPIURLError, MediaWikiLoginError, __version__
from mediawiki.configuraton import Configuration
from tests.utilities import AWOIAF, MINECRAFT, NOT_AN_API, USER_AGENT, WIKIPEDIA, WIKIPEDIA_FR, VCRTestCase, site


class TestSiteInfo(VCRTestCase):
    """information parsed from the site on creation"""

    def test_version(self):
        self.assertEqual(site().version, __version__)

    def test_api_url(self):
        self.assertEqual(site().api_url, WIKIPEDIA)

    def test_api_version(self):
        version = site().api_version
        major, minor = (int(x) for x in version.split(".")[:2])
        self.assertGreaterEqual((major, minor), (1, 40))

    def test_base_url(self):
        self.assertEqual(site().base_url, "https://en.wikipedia.org")

    def test_base_url_other_site(self):
        self.assertEqual(site(AWOIAF).base_url, "https://awoiaf.westeros.org")

    def test_extensions(self):
        extensions = site().extensions
        self.assertIn("TextExtracts", extensions)
        self.assertIn("CirrusSearch", extensions)
        self.assertEqual(extensions, sorted(set(extensions)))

    def test_default_user_agent(self):
        wiki = MediaWiki()
        expected = f"python-mediawiki/VERSION-{__version__}/(https://github.com/barrust/mediawiki)/BOT"
        self.assertEqual(wiki.user_agent, expected)
        self.assertEqual(wiki._session.headers["User-Agent"], expected)

    def test_init_user_agent(self):
        wiki = site(user_agent="test-user-agent")
        self.assertEqual(wiki.user_agent, "test-user-agent")
        self.assertEqual(wiki._session.headers["User-Agent"], "test-user-agent")

    def test_repr_config(self):
        expected = (
            "Configuration(api_url=https://en.wikipedia.org/w/api.php, cache_size=1000, category_prefix=Category, "
            "http_auth=None, lang=en, password=None, proxies=None, rate_limit=False, "
            "rate_limit_min_wait=0:00:00.050000, refresh_interval=None, timeout=15.0, use_cache=True, "
            f"user_agent={USER_AGENT}, username=None, verify_ssl=True)"
        )
        self.assertEqual(str(site()._config), expected)

    def test_not_an_api_url(self):
        with self.assertRaises(MediaWikiAPIURLError) as ctx:
            site(NOT_AN_API)
        self.assertEqual(ctx.exception.api_url, NOT_AN_API)
        self.assertEqual(str(ctx.exception), f"{NOT_AN_API} is not a valid MediaWiki API URL")


class TestSettings(VCRTestCase):
    """settable properties"""

    def test_user_agent_resets_session(self):
        wiki = site()
        session = wiki._session
        wiki.user_agent = "test-user-agent"
        self.assertEqual(wiki.user_agent, "test-user-agent")
        self.assertIsNot(wiki._session, session)
        self.assertEqual(wiki._session.headers["User-Agent"], "test-user-agent")

    def test_timeout(self):
        wiki = site()
        self.assertEqual(wiki.timeout, 15.0)
        wiki.timeout = 30
        self.assertEqual(wiki.timeout, 30.0)
        wiki.timeout = None
        self.assertIsNone(wiki.timeout)

    def test_timeout_init(self):
        self.assertIsNone(site(timeout=None).timeout)
        self.assertEqual(site(timeout=3).timeout, 3.0)

    def test_timeout_bad(self):
        with self.assertRaises(ValueError):
            site(timeout="foo")

    def test_verify_ssl(self):
        wiki = site()
        self.assertIs(wiki.verify_ssl, True)
        wiki.verify_ssl = False
        self.assertIs(wiki.verify_ssl, False)
        self.assertIs(wiki._session.verify, False)
        wiki.verify_ssl = "/path/to/certs.pem"
        self.assertEqual(wiki._session.verify, "/path/to/certs.pem")
        wiki.verify_ssl = None  # invalid -> default
        self.assertIs(wiki.verify_ssl, True)

    def test_verify_ssl_init(self):
        wiki = site(verify_ssl=False)
        self.assertIs(wiki.verify_ssl, False)
        self.assertIs(wiki._session.verify, False)

    def test_proxies_init(self):
        proxies = {"https": "http://proxy.example:3128"}
        with mock.patch.object(MediaWiki, "_get_site_info"):  # don't actually go through the proxy
            wiki = site(proxies=proxies)
        self.assertEqual(wiki.proxies, proxies)
        self.assertEqual(wiki._session.proxies, proxies)

    def test_proxies(self):
        wiki = site()
        self.assertIsNone(wiki.proxies)
        proxies = {"https": "http://proxy.example:3128"}
        wiki.proxies = proxies
        self.assertEqual(wiki.proxies, proxies)
        self.assertEqual(wiki._session.proxies, proxies)
        wiki.proxies = "not a dict"
        self.assertIsNone(wiki.proxies)

    def test_http_auth(self):
        wiki = site()
        self.assertIsNone(wiki.http_auth)
        self.assertIsNone(wiki._session.auth)
        auth = ("username", "password")
        wiki.http_auth = auth
        self.assertIs(wiki.http_auth, auth)
        self.assertIs(wiki._session.auth, auth)
        wiki.http_auth = None
        self.assertIsNone(wiki._session.auth)

    def test_http_auth_init(self):
        def auth(request):
            return request

        wiki = site(http_auth=auth)
        self.assertIs(wiki.http_auth, auth)
        self.assertIs(wiki._session.auth, auth)

    def test_category_prefix(self):
        wiki = site()
        self.assertEqual(wiki.category_prefix, "Category")
        wiki.category_prefix = "Kategorie:"
        self.assertEqual(wiki.category_prefix, "Kategorie")
        self.assertEqual(site(cat_prefix="Catégorie").category_prefix, "Catégorie")

    def test_rate_limit(self):
        wiki = site()
        self.assertFalse(wiki.rate_limit)
        wiki.search("chess")
        wiki.rate_limit = True
        self.assertTrue(wiki.rate_limit)
        self.assertIsNone(wiki._config._rate_limit_last_call)
        self.assertEqual(wiki.memoized, {})  # changing rate limiting clears the cache
        self.assertEqual(wiki.rate_limit_min_wait, timedelta(milliseconds=50))

    def test_rate_limit_min_wait(self):
        wiki = site(rate_limit=True)
        self.assertIsNotNone(wiki._config._rate_limit_last_call)  # site info was requested
        wiki.rate_limit_min_wait = timedelta(milliseconds=150)
        self.assertEqual(wiki.rate_limit_min_wait, timedelta(milliseconds=150))
        self.assertIsNone(wiki._config._rate_limit_last_call)
        self.assertTrue(wiki.rate_limit)

    def test_rate_limit_waits(self):
        wiki = site(rate_limit=True, rate_limit_wait=timedelta(milliseconds=200))
        start = time.monotonic()
        wiki.search("chess")
        wiki.opensearch("new york")
        wiki.prefixsearch("ar")
        self.assertGreaterEqual(time.monotonic() - start, 0.5)  # three requests after site info, 200ms apart

    def test_no_rate_limit_no_last_call(self):
        wiki = site()
        wiki.search("chess")
        self.assertIsNone(wiki._config._rate_limit_last_call)


class TestCache(VCRTestCase):
    """memoized results"""

    def test_empty(self):
        self.assertEqual(site().memoized, {})

    def test_results_cached(self):
        wiki = site()
        res = wiki.search("chess")
        self.assertIn("search", wiki.memoized)
        with mock.patch.object(MediaWiki, "wiki_request") as request:
            self.assertEqual(wiki.search("chess"), res)
        request.assert_not_called()

    def test_cache_key_includes_arguments(self):
        wiki = site()
        wiki.search("chess")
        wiki.search("chess", results=3)
        self.assertEqual(len(wiki.memoized["search"]), 2)

    def test_positional_and_keyword_share_an_entry(self):
        """search("chess", 3) and search("chess", results=3) are the same call and make one request"""
        wiki = site()
        with mock.patch.object(MediaWiki, "wiki_request", autospec=True, side_effect=MediaWiki.wiki_request) as request:
            first = wiki.search("chess", 3)
            second = wiki.search("chess", results=3)
        self.assertEqual(first, second)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(len(wiki.memoized["search"]), 1)

    def test_clear(self):
        wiki = site()
        wiki.search("chess")
        wiki.clear_memoized()
        self.assertEqual(wiki.memoized, {})

    def test_use_cache_off(self):
        wiki = site()
        self.assertTrue(wiki.use_cache)
        wiki.use_cache = False
        self.assertFalse(wiki.use_cache)
        wiki.search("chess")
        self.assertEqual(wiki.memoized, {})
        wiki.use_cache = True
        wiki.search("chess")
        self.assertNotEqual(wiki.memoized, {})

    def test_refresh_interval_values(self):
        wiki = site()
        self.assertIsNone(wiki.refresh_interval)
        wiki.refresh_interval = 5
        self.assertEqual(wiki.refresh_interval, 5)
        wiki.refresh_interval = -5
        self.assertIsNone(wiki.refresh_interval)
        wiki.refresh_interval = "something"
        self.assertIsNone(wiki.refresh_interval)

    def _cached_time(self, wiki):
        (entry,) = wiki.memoized["search"].values()
        return entry[0]

    def test_refresh_not_yet_due(self):
        wiki = site()
        wiki.refresh_interval = 2
        with mock.patch("mediawiki.utilities.time.time", return_value=1000.0):
            wiki.search("chess")
        with mock.patch("mediawiki.utilities.time.time", return_value=1001.0):
            wiki.search("chess")
        self.assertEqual(self._cached_time(wiki), 1000.0)

    def test_refresh_due(self):
        wiki = site()
        wiki.refresh_interval = 2
        with mock.patch("mediawiki.utilities.time.time", return_value=1000.0):
            wiki.search("chess")
        with mock.patch("mediawiki.utilities.time.time", return_value=1005.0):
            wiki.search("chess")
        self.assertEqual(self._cached_time(wiki), 1005.0)


class TestLanguage(VCRTestCase):
    """changing the language / Wikipedia sub-domain"""

    def test_lang_on_init(self):
        wiki = site(lang="FR")
        self.assertEqual(wiki.language, "fr")
        self.assertEqual(wiki.api_url, WIKIPEDIA_FR)

    def test_change_lang(self):
        wiki = site()
        wiki.search("chess")
        wiki.language = "FR"
        self.assertEqual(wiki.language, "fr")
        self.assertEqual(wiki.api_url, WIKIPEDIA_FR)
        self.assertEqual(wiki.memoized, {})
        self.assertEqual(wiki.page("Échecs", auto_suggest=False).url, "https://fr.wikipedia.org/wiki/%C3%89checs")

    def test_change_lang_same(self):
        wiki = site(WIKIPEDIA_FR, lang="fr")
        wiki.language = "FR"
        self.assertEqual(wiki.language, "fr")
        self.assertEqual(wiki.api_url, WIKIPEDIA_FR)

    def test_change_lang_url_without_lang(self):
        wiki = site(AWOIAF)
        wiki.language = "FR"
        self.assertEqual(wiki.language, "fr")
        self.assertEqual(wiki.api_url, AWOIAF)

    def test_supported_languages(self):
        langs = site().supported_languages
        self.assertEqual(langs["en"], "English")
        self.assertEqual(langs["fr"], "français")
        self.assertGreater(len(langs), 300)


class TestAvailableLanguages(VCRTestCase):
    """available_languages: which supported languages have an edition of the wiki, from its interwiki map"""

    def test_wikipedia(self):
        wiki = site()
        available = wiki.available_languages
        self.assertEqual(set(available), set(wiki.supported_languages))
        self.assertTrue(available["en"])  # the site itself
        self.assertTrue(available["fr"])
        self.assertTrue(available["nb"])  # the edition lives at no.wikipedia.org
        self.assertFalse(available["en-gb"])  # an interface language without its own edition
        self.assertGreater(sum(available.values()), 300)

    def test_few_requests_no_other_sites(self):
        """one request for the editions (plus one for the supported languages), and no site objects per language"""
        wiki = site()
        with (
            mock.patch.object(MediaWiki, "wiki_request", autospec=True, side_effect=MediaWiki.wiki_request) as request,
            mock.patch.object(MediaWiki, "_get_site_info") as site_info,
        ):
            first = wiki.available_languages
            second = wiki.available_languages
        self.assertIs(first, second)  # cached
        self.assertLessEqual(request.call_count, 2)
        site_info.assert_not_called()

    def test_other_site(self):
        """works for any MediaWiki site, not just Wikipedia"""
        wiki = site(MINECRAFT)
        available = wiki.available_languages
        self.assertTrue(available["en"])
        self.assertTrue(available["de"])
        self.assertFalse(available["en-gb"])
        self.assertEqual(wiki.api_url, MINECRAFT)


class TestSetApiUrl(VCRTestCase):
    """switching sites"""

    def test_switch_site(self):
        wiki = site()
        wiki.search("chess")
        wiki.set_api_url(AWOIAF)
        self.assertEqual(wiki.api_url, AWOIAF)
        self.assertEqual(wiki.base_url, "https://awoiaf.westeros.org")
        self.assertIn("Tweeki", wiki.extensions)
        self.assertEqual(wiki.memoized, {})

    def test_switch_lang_only(self):
        wiki = site()
        wiki.set_api_url(lang="FR")
        self.assertEqual(wiki.api_url, WIKIPEDIA_FR)
        self.assertEqual(wiki.language, "fr")

    def test_switch_resets_session(self):
        wiki = site()
        session = wiki._session
        wiki._session.cookies.set("leak", "1")
        wiki.set_api_url(AWOIAF)
        self.assertIsNot(wiki._session, session)
        self.assertNotIn("leak", wiki._session.cookies)
        self.assertEqual(wiki._session.headers["User-Agent"], USER_AGENT)

    def test_switch_to_bad_url_restores(self):
        wiki = site()
        with self.assertRaises(MediaWikiAPIURLError) as ctx:
            wiki.set_api_url(NOT_AN_API)
        self.assertEqual(str(ctx.exception), f"{NOT_AN_API} is not a valid MediaWiki API URL")
        self.assertEqual(wiki.api_url, WIKIPEDIA)
        self.assertEqual(wiki.language, "en")
        self.assertEqual(wiki.search("chess", results=1), ["Chess"])


class TestLogin(VCRTestCase):
    """logging in; a successful login needs real credentials, so the final POST is faked for those tests"""

    SUCCESS = {"login": {"result": "Success", "lguserid": 1, "lgusername": "Example"}}

    def test_login_success(self):
        wiki = site()
        self.assertFalse(wiki.logged_in)
        with mock.patch.object(MediaWiki, "_post_response", return_value=self.SUCCESS) as post:
            self.assertTrue(wiki.login("Example@bot", "secret"))
        self.assertTrue(wiki.logged_in)
        params = post.call_args[0][0]
        self.assertEqual(params["action"], "login")
        self.assertEqual(params["lgname"], "Example@bot")
        self.assertTrue(params["lgtoken"])

    def test_login_on_init(self):
        with mock.patch.object(MediaWiki, "_post_response", return_value=self.SUCCESS):
            wiki = site(username="Example@bot", password="secret")
        self.assertTrue(wiki.logged_in)
        self.assertEqual(wiki._config.username, "Example@bot")

    def test_login_failure(self):
        wiki = site()
        with self.assertRaises(MediaWikiLoginError) as ctx:
            wiki.login("pymediawiki-test-no-such-user@bot", "not-a-password")
        self.assertFalse(wiki.logged_in)
        self.assertTrue(ctx.exception.error.startswith("MediaWiki login failure: "))

    def test_login_failure_not_strict(self):
        wiki = site()
        self.assertFalse(wiki.login("pymediawiki-test-no-such-user@bot", "not-a-password", strict=False))
        self.assertFalse(wiki.logged_in)

    def test_login_no_token(self):
        wiki = site()
        with mock.patch.object(MediaWiki, "_get_response", return_value={}):
            with self.assertRaises(MediaWikiLoginError) as ctx:
                wiki.login("user", "pass")
            self.assertIn("login token", str(ctx.exception))
            self.assertFalse(wiki.login("user", "pass", strict=False))

    def test_set_api_url_with_login(self):
        wiki = site()
        with mock.patch.object(MediaWiki, "_post_response", return_value=self.SUCCESS):
            wiki.set_api_url(WIKIPEDIA_FR, lang="fr", username="Example@bot", password="secret")
        self.assertTrue(wiki.logged_in)

    def test_set_api_url_login_failure(self):
        wiki = site()
        with self.assertRaises(MediaWikiLoginError):
            wiki.set_api_url(
                WIKIPEDIA_FR, lang="fr", username="pymediawiki-test-no-such-user@bot", password="not-a-password"
            )
        self.assertEqual(wiki.api_url, WIKIPEDIA)  # restored


class TestConfiguration(unittest.TestCase):
    """the Configuration data class on its own"""

    def test_defaults(self):
        config = Configuration()
        self.assertEqual(config.lang, "en")
        self.assertEqual(config.api_url, WIKIPEDIA)
        self.assertEqual(config.timeout, 15.0)
        self.assertIs(config.verify_ssl, True)
        self.assertTrue(config.use_cache)
        self.assertFalse(config.rate_limit)

    def test_cache_size(self):
        self.assertEqual(Configuration().cache_size, 1000)
        self.assertIsNone(Configuration(cache_size=None).cache_size)
        self.assertEqual(Configuration(cache_size=5).cache_size, 5)
        for bad in (0, -1, "10", 1.5, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                Configuration(cache_size=bad)

    def test_explicit_falsy_values(self):
        self.assertIs(Configuration(verify_ssl=False).verify_ssl, False)
        self.assertIsNone(Configuration(timeout=None).timeout)
        self.assertIs(Configuration(use_cache=False).use_cache, False)
        self.assertEqual(Configuration(rate_limit_wait=timedelta(0)).rate_limit_min_wait, timedelta(0))

    def test_repr_masks_credentials(self):
        """credentials never appear in repr(), which ends up in logs"""
        config = Configuration(username="bot@app", password="s3cret-pass", http_auth=("admin", "basic-pw"))
        text = repr(config)
        self.assertNotIn("s3cret-pass", text)
        self.assertNotIn("basic-pw", text)
        self.assertIn("password=***", text)
        self.assertIn("http_auth=***", text)
        self.assertIn("username=bot@app", text)

    def test_repr_masks_callable_auth(self):
        def auth(request):
            return request

        self.assertIn("http_auth=***", repr(Configuration(http_auth=auth)))

    def test_repr_shows_unset_credentials(self):
        text = repr(Configuration())
        self.assertIn("password=None", text)
        self.assertIn("http_auth=None", text)

    def test_lang_updates_url(self):
        config = Configuration()
        config.lang = "DE"
        self.assertEqual(config.lang, "de")
        self.assertEqual(config.api_url, "https://de.wikipedia.org/w/api.php")
        self.assertTrue(config._clear_memoized)
        self.assertTrue(config._reset_session)


if __name__ == "__main__":
    unittest.main()
