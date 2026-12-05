"""
MediaWiki site object: setup, configuration properties, caching, rate limiting, login, languages and
switching API URLs
"""

import time
import unittest
from dataclasses import replace
from datetime import timedelta
from unittest import mock

import requests

import mediawiki
from mediawiki import Configuration, MediaWiki, MediaWikiAPIURLError, MediaWikiLoginError, __version__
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
        self.assertEqual(wiki.config.user_agent, expected)
        self.assertEqual(wiki._request_options()["headers"]["User-Agent"], expected)

    def test_init_user_agent(self):
        wiki = site(user_agent="test-user-agent")
        self.assertEqual(wiki.config.user_agent, "test-user-agent")
        self.assertEqual(wiki._request_options()["headers"]["User-Agent"], "test-user-agent")

    def test_repr_config(self):
        expected = (
            "Configuration(timeout=15.0, rate_limit=None, "
            f"category_prefix='Category', user_agent='{USER_AGENT}', proxies=None, verify_ssl=True, "
            "http_auth=None, use_cache=True, cache_ttl=None, cache_size=1000)"
        )
        self.assertEqual(repr(site().config), expected)

    def test_not_an_api_url(self):
        with self.assertRaises(MediaWikiAPIURLError) as ctx:
            site(NOT_AN_API)
        self.assertEqual(ctx.exception.api_url, NOT_AN_API)
        self.assertEqual(str(ctx.exception), f"{NOT_AN_API} is not a valid MediaWiki API URL")


class TestSettings(VCRTestCase):
    """settings live on wiki.config; changes apply to the next request"""

    REMOVED = [
        "timeout",
        "rate_limit",
        "rate_limit_min_wait",
        "proxies",
        "use_cache",
        "cache_size",
        "verify_ssl",
        "category_prefix",
        "user_agent",
        "refresh_interval",
        "http_auth",
    ]

    def _sent_options(self, wiki):
        """the keyword arguments the next request is actually sent with"""
        with mock.patch.object(requests.Session, "get", autospec=True, side_effect=requests.Session.get) as get:
            wiki.search("chess")
        return get.call_args.kwargs

    def test_settings_as_arguments(self):
        wiki = site(timeout=3, verify_ssl=False, category_prefix="Catégorie", use_cache=False, cache_ttl=10)
        self.assertEqual(wiki.config.timeout, 3.0)
        self.assertIs(wiki.config.verify_ssl, False)
        self.assertEqual(wiki.config.category_prefix, "Catégorie")
        self.assertIs(wiki.config.use_cache, False)
        self.assertEqual(wiki.config.cache_ttl, 10.0)

    def test_config_object_is_copied(self):
        config = Configuration(timeout=3, cache_size=50)
        wiki = site(config=config, cache_size=5)  # keyword settings override the config object
        self.assertIsNot(wiki.config, config)
        self.assertEqual(wiki.config.timeout, 3.0)
        self.assertEqual(wiki.config.cache_size, 5)
        self.assertEqual(config.cache_size, 50)  # the caller's object is unchanged
        wiki.config.timeout = 9
        self.assertEqual(config.timeout, 3.0)

    def test_invalid_settings(self):
        with self.assertRaises(TypeError):
            site(timout=3)  # misspelled
        with self.assertRaises(TypeError):
            site(cat_prefix="Category")  # renamed to category_prefix
        with self.assertRaises(ValueError):
            site(timeout="foo")
        wiki = site()
        with self.assertRaises(ValueError):
            wiki.config.timeout = -1
        with self.assertRaises(AttributeError):
            wiki.config.timout = 5

    def test_changes_apply_to_next_request(self):
        wiki = site()
        sent = self._sent_options(wiki)
        self.assertEqual(sent["headers"]["User-Agent"], USER_AGENT)
        self.assertIs(sent["verify"], True)
        self.assertEqual(sent["timeout"], 15.0)
        self.assertIsNone(sent["auth"])
        self.assertIsNone(sent["proxies"])

        wiki.clear_memoized()
        wiki.config.user_agent = "changed-agent/1.0"
        wiki.config.verify_ssl = False
        wiki.config.timeout = 30
        wiki.config.http_auth = ("user", "pass")
        wiki.config.proxies = {}
        sent = self._sent_options(wiki)
        self.assertEqual(sent["headers"]["User-Agent"], "changed-agent/1.0")
        self.assertIs(sent["verify"], False)
        self.assertEqual(sent["timeout"], 30.0)
        self.assertEqual(sent["auth"], ("user", "pass"))
        self.assertEqual(sent["proxies"], {})

    def test_changes_keep_session_and_login(self):
        """changing settings no longer replaces the HTTP session, so cookies and the login survive"""
        wiki = site()
        session = wiki._session
        session.cookies.set("login-cookie", "1")
        wiki._is_logged_in = True
        wiki.config.user_agent = "changed-agent/1.0"
        wiki.config.verify_ssl = False
        wiki.config.proxies = {}
        wiki.config.http_auth = ("user", "pass")
        self.assertIs(wiki._session, session)
        self.assertIn("login-cookie", wiki._session.cookies)
        self.assertTrue(wiki.logged_in)

    def test_settings_not_stored_on_session(self):
        wiki = site(verify_ssl=False, http_auth=("user", "pass"))
        self.assertIsNone(wiki._session.auth)
        self.assertIs(wiki._session.verify, True)  # the requests default; the setting is sent per request

    def test_old_setting_properties_removed(self):
        wiki = site()
        for name in self.REMOVED:
            self.assertFalse(hasattr(wiki, name), name)
            with self.assertRaises(AttributeError, msg=name):
                setattr(wiki, name, None)

    def test_category_prefix(self):
        wiki = site()
        self.assertEqual(wiki.config.category_prefix, "Category")
        wiki.config.category_prefix = "Kategorie:"
        self.assertEqual(wiki.config.category_prefix, "Kategorie")

    def test_rate_limit_toggle_keeps_cache(self):
        wiki = site()
        wiki.search("chess")
        wiki.config.rate_limit = 0.5
        self.assertIn("search", wiki.memoized)  # rate limiting doesn't change results, so the cache stays

    def test_rate_limit_last_call(self):
        wiki = site(rate_limit=0.05)
        last_call = wiki._rate_limit_last_call
        self.assertIsNotNone(last_call)  # site info was requested
        wiki.config.rate_limit = 0.15
        self.assertIs(wiki._rate_limit_last_call, last_call)  # the wait applies from the actual last request

    def test_rate_limit_waits(self):
        wiki = site(rate_limit=0.2)
        start = time.monotonic()
        wiki.search("chess")
        wiki.opensearch("new york")
        wiki.prefixsearch("ar")
        self.assertGreaterEqual(time.monotonic() - start, 0.5)  # three requests after site info, 200ms apart

    def test_no_rate_limit_no_last_call(self):
        wiki = site()
        wiki.search("chess")
        self.assertIsNone(wiki._rate_limit_last_call)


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
        self.assertTrue(wiki.config.use_cache)
        wiki.config.use_cache = False
        wiki.search("chess")
        self.assertEqual(wiki.memoized, {})
        wiki.config.use_cache = True
        wiki.search("chess")
        self.assertNotEqual(wiki.memoized, {})

    def test_use_cache_off_at_creation(self):
        wiki = site(use_cache=False)
        wiki.search("chess")
        self.assertEqual(wiki.memoized, {})

    def test_cache_ttl_values(self):
        wiki = site()
        self.assertIsNone(wiki.config.cache_ttl)
        wiki.config.cache_ttl = 5
        self.assertEqual(wiki.config.cache_ttl, 5.0)
        wiki.config.cache_ttl = 0.5
        self.assertEqual(wiki.config.cache_ttl, 0.5)
        for bad in (-5, 0, "something", True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                wiki.config.cache_ttl = bad
        self.assertEqual(wiki.config.cache_ttl, 0.5)

    def _cached_time(self, wiki):
        (entry,) = wiki.memoized["search"].values()
        return entry[0]

    def test_refresh_not_yet_due(self):
        wiki = site(cache_ttl=2)
        with mock.patch("mediawiki.utilities.time.time", return_value=1000.0):
            wiki.search("chess")
        with mock.patch("mediawiki.utilities.time.time", return_value=1001.0):
            wiki.search("chess")
        self.assertEqual(self._cached_time(wiki), 1000.0)

    def test_refresh_due(self):
        wiki = site()
        wiki.config.cache_ttl = 2
        with mock.patch("mediawiki.utilities.time.time", return_value=1000.0):
            wiki.search("chess")
        with mock.patch("mediawiki.utilities.time.time", return_value=1005.0):
            wiki.search("chess")
        self.assertEqual(self._cached_time(wiki), 1005.0)

    def test_lowering_cache_size_trims_on_next_call(self):
        wiki = site()
        wiki.memoized["search"] = {(("query", str(i)),): (0.0, [str(i)]) for i in range(10)}
        wiki.config.cache_size = 3
        wiki.search("chess")
        keys = list(wiki.memoized["search"])
        self.assertEqual(len(keys), 3)
        self.assertEqual(dict(keys[-1])["query"], "chess")  # the newest entry is kept


class TestLanguage(VCRTestCase):
    """the site's language; changing it goes through set_api_url()"""

    def test_lang_on_init(self):
        wiki = site("https://{lang}.wikipedia.org/w/api.php", lang="FR")
        self.assertEqual(wiki.language, "fr")
        self.assertEqual(wiki.api_url, WIKIPEDIA_FR)

    def test_lang_only_fills_the_placeholder(self):
        """a URL without {lang} is used as given; the language doesn't rewrite it"""
        with mock.patch.object(MediaWiki, "_get_site_info"):
            wiki = MediaWiki("https://en.wikipedia.org/w/api.php", lang="fr")
        self.assertEqual(wiki.api_url, WIKIPEDIA)
        self.assertEqual(wiki.language, "fr")

    def test_language_is_read_only(self):
        wiki = site()
        with self.assertRaises(AttributeError):
            wiki.language = "fr"
        self.assertEqual(wiki.language, "en")

    def test_change_lang(self):
        wiki = site()
        wiki.search("chess")
        wiki.set_api_url(lang="FR")
        self.assertEqual(wiki.language, "fr")
        self.assertEqual(wiki.api_url, WIKIPEDIA_FR)
        self.assertEqual(wiki.memoized, {})  # results from the previous site are dropped
        self.assertEqual(wiki.page("Échecs", auto_suggest=False).url, "https://fr.wikipedia.org/wiki/%C3%89checs")

    def test_change_lang_url_without_lang(self):
        wiki = site(AWOIAF)
        wiki.set_api_url(AWOIAF, lang="FR")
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
        self.assertEqual(wiki._request_options()["headers"]["User-Agent"], USER_AGENT)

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
        self.assertNotIn("secret", repr(wiki.config))  # credentials aren't part of the configuration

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
        self.assertEqual(config.timeout, 15.0)
        self.assertIs(config.verify_ssl, True)
        self.assertTrue(config.use_cache)
        self.assertIsNone(config.rate_limit)
        self.assertIsNone(config.cache_ttl)
        self.assertEqual(config.category_prefix, "Category")
        self.assertEqual(config.cache_size, 1000)

    def test_exported(self):
        self.assertIs(mediawiki.Configuration, Configuration)

    def test_cache_size(self):
        self.assertIsNone(Configuration(cache_size=None).cache_size)
        self.assertEqual(Configuration(cache_size=5).cache_size, 5)
        for bad in (0, -1, "10", 1.5, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                Configuration(cache_size=bad)

    def test_explicit_falsy_values(self):
        self.assertIs(Configuration(verify_ssl=False).verify_ssl, False)
        self.assertIsNone(Configuration(timeout=None).timeout)
        self.assertIs(Configuration(use_cache=False).use_cache, False)
        self.assertEqual(Configuration(rate_limit=0).rate_limit, 0.0)

    def test_invalid_values_raise(self):
        bad_values = {
            "timeout": ["x", 0, -1, True],
            "rate_limit": [-1, "0.5", True, timedelta(seconds=1)],
            "category_prefix": ["", ":", None],
            "user_agent": ["", " ", None],
            "proxies": ["http://proxy", ["x"]],
            "verify_ssl": [None, "", 0],
            "http_auth": ["user:pass", ("only-one",), (1, 2)],
            "use_cache": [1, "no", None],
            "cache_ttl": [0, -5, "10", True, timedelta(minutes=1)],
        }
        for name, values in bad_values.items():
            for value in values:
                with self.assertRaises(ValueError, msg=f"{name}={value!r}"):
                    Configuration(**{name: value})
                config = Configuration()
                with self.assertRaises(ValueError, msg=f"{name}={value!r} (assignment)"):
                    setattr(config, name, value)

    def test_normalized_values(self):
        self.assertEqual(Configuration(rate_limit=1).rate_limit, 1.0)
        self.assertEqual(Configuration(cache_ttl=60).cache_ttl, 60.0)
        self.assertEqual(Configuration(category_prefix="Kategorie:").category_prefix, "Kategorie")
        self.assertEqual(Configuration(http_auth=["user", "pass"]).http_auth, ("user", "pass"))
        self.assertEqual(Configuration(timeout=3).timeout, 3.0)
        self.assertEqual(Configuration(verify_ssl="/path/to/ca.pem").verify_ssl, "/path/to/ca.pem")

    def test_unknown_setting(self):
        with self.assertRaises(TypeError):
            Configuration(timout=3)
        for old_name in ("rate_limit_wait", "refresh_interval"):  # renamed in 0.8
            with self.assertRaises(TypeError, msg=old_name):
                Configuration(**{old_name: 1})
        config = Configuration()
        with self.assertRaises(AttributeError):
            config.timout = 3

    def test_replace_copies(self):
        config = Configuration(timeout=3)
        copy = replace(config, cache_size=None)
        self.assertEqual(copy.timeout, 3.0)
        self.assertIsNone(copy.cache_size)
        self.assertEqual(config.cache_size, 1000)
        with self.assertRaises(ValueError):
            replace(config, timeout="x")

    def test_repr_masks_credentials(self):
        """credentials never appear in repr(), which ends up in logs"""
        text = repr(Configuration(http_auth=("admin", "basic-pw")))
        self.assertNotIn("basic-pw", text)
        self.assertIn("http_auth='***'", text)

    def test_repr_masks_callable_auth(self):
        def auth(request):
            return request

        self.assertIn("http_auth='***'", repr(Configuration(http_auth=auth)))

    def test_repr_shows_unset_credentials(self):
        self.assertIn("http_auth=None", repr(Configuration()))

    def test_equality(self):
        self.assertEqual(Configuration(timeout=3), Configuration(timeout=3.0))
        self.assertNotEqual(Configuration(timeout=3), Configuration(timeout=4))


if __name__ == "__main__":
    unittest.main()
