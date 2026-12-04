"""
Site-level queries: random, allpages, search, suggest, geosearch, opensearch, prefixsearch, summary,
categorymembers and raw wiki_request
"""

import unittest
from decimal import Decimal
from unittest import mock

from mediawiki import HTTPTimeoutError, MediaWiki, MediaWikiException, MediaWikiGeoCoordError
from tests.utilities import AWOIAF, WIKIPEDIA, VCRTestCase, site


class TestRandom(VCRTestCase):
    def test_single(self):
        title = site().random()
        self.assertIsInstance(title, str)
        self.assertTrue(title)

    def test_multiple(self):
        for pages in (2, 10):
            titles = site().random(pages=pages)
            self.assertIsInstance(titles, list)
            self.assertEqual(len(titles), pages)

    def test_invalid(self):
        wiki = site()
        for pages in (None, 0, -1):
            with self.assertRaises(ValueError) as ctx:
                wiki.random(pages=pages)
            self.assertEqual(str(ctx.exception), "Number of pages must be greater than 0")


class TestAllPages(VCRTestCase):
    def test_allpages(self):
        res = site().allpages("Chess")
        self.assertEqual(len(res), 10)
        self.assertEqual(res[0], "Chess")
        self.assertTrue(all(title.startswith("Chess") for title in res))

    def test_allpages_results(self):
        self.assertEqual(site().allpages("Chess", results=1), ["Chess"])

    def test_allpages_capped(self):
        self.assertEqual(len(site().allpages("A", results=600)), 500)


class TestSearch(VCRTestCase):
    def test_search(self):
        res = site().search("chess")
        self.assertEqual(len(res), 10)
        self.assertIn("Chess", res)

    def test_search_results(self):
        self.assertEqual(len(site().search("chess", results=3)), 3)

    def test_search_capped(self):
        self.assertEqual(len(site().search("chess", results=505)), 500)

    def test_search_none_results(self):
        self.assertEqual(len(site().search("chess", results=None)), 500)

    def test_suggestion_found(self):
        res, suggestion = site().search("albert einstien", suggestion=True)
        self.assertIn("Albert Einstein", res)
        self.assertEqual(suggestion, "albert einstein")

    def test_suggestion_not_found(self):
        res, suggestion = site().search("Python (programming language)", suggestion=True)
        self.assertIn("Python (programming language)", res)
        self.assertIsNone(suggestion)

    def test_empty_query(self):
        wiki = site()
        for query in (None, "", "   "):
            with self.assertRaises(ValueError) as ctx:
                wiki.search(query)
            self.assertEqual(str(ctx.exception), "Query must be specified")

    def test_api_error(self):
        wiki = site()
        response = {"error": {"code": "internal_api_error", "info": "Pool queue is full"}}
        with (
            mock.patch.object(MediaWiki, "wiki_request", return_value=response),
            self.assertRaises(HTTPTimeoutError) as ctx,
        ):
            wiki.search("anything")
        self.assertEqual(ctx.exception.query, "anything")


class TestSuggest(VCRTestCase):
    def test_capitalization(self):
        self.assertEqual(site().suggest("rubber duck"), "Rubber duck")

    def test_misspelling(self):
        self.assertEqual(site().suggest("albert einstien"), "Albert Einstein")

    def test_best_match(self):
        self.assertEqual(site().suggest("yonkers"), "Yonkers, New York")

    def test_no_results(self):
        self.assertIsNone(site().suggest("gobbilygookqwxz"))

    def test_uses_suggestion_when_no_hits(self):
        wiki = site()
        with mock.patch.object(MediaWiki, "search", return_value=([], "did you mean")):
            self.assertEqual(wiki.suggest("anything"), "did you mean")


class TestGeoSearch(VCRTestCase):
    WASHINGTON_MONUMENT = (Decimal("38.88944444"), Decimal("-77.03527778"))

    def test_decimals(self):
        res = site().geosearch(*self.WASHINGTON_MONUMENT)
        self.assertEqual(len(res), 10)
        self.assertIn("Washington Monument", res)

    def test_mixed_types(self):
        wiki = site()
        lat, lon = self.WASHINGTON_MONUMENT
        self.assertEqual(wiki.geosearch(latitude=float(lat), longitude=str(lon)), wiki.geosearch(lat, lon))

    def test_radius_results(self):
        res = site().geosearch(*self.WASHINGTON_MONUMENT, radius=10000, results=22)
        self.assertEqual(len(res), 22)

    def test_by_title(self):
        res = site().geosearch(title="washington monument", radius=10000)
        self.assertEqual(len(res), 10)
        self.assertNotIn("Washington Monument", res)  # the page itself is excluded

    def test_by_title_no_suggest(self):
        res = site().geosearch(title="Washington Monument", auto_suggest=False, radius=10000)
        self.assertEqual(len(res), 10)

    def test_title_takes_precedence(self):
        wiki = site()
        res = wiki.geosearch(title="Washington Monument", latitude=Decimal("-9999"), longitude=0, radius=10000)
        self.assertEqual(res, wiki.geosearch(title="Washington Monument", radius=10000))

    def test_invalid_coordinates(self):
        with self.assertRaises(MediaWikiGeoCoordError) as ctx:
            site().geosearch(latitude=Decimal("-9999999999.999"), longitude=Decimal("0.0"))
        self.assertEqual(
            ctx.exception.message,
            "GeoData search resulted in the following error: Invalid coordinate provided - "
            "Please use valid coordinates or a proper page title.",
        )

    def test_not_coercible(self):
        with self.assertRaises(ValueError) as ctx:
            site().geosearch(latitude=None, longitude=Decimal("0.0"))
        self.assertEqual(
            str(ctx.exception),
            "Latitude and Longitude must be specified either as a Decimal or in formats that can be coerced into "
            "a Decimal.",
        )


class TestOpenSearch(VCRTestCase):
    def test_opensearch(self):
        res = site().opensearch("new york")
        self.assertEqual(len(res), 10)
        title, summary, url = res[0]
        self.assertEqual(title, "New York")
        self.assertIsInstance(summary, str)
        self.assertEqual(url, "https://en.wikipedia.org/wiki/New_York")

    def test_results(self):
        self.assertEqual(len(site().opensearch("new york", results=5)), 5)

    def test_redirect(self):
        """without resolving redirects, the redirect titles themselves come back"""
        wiki = site()
        resolved = {title for title, _, _ in wiki.opensearch("nyc")}
        unresolved = {title for title, _, _ in wiki.opensearch("nyc", redirect=False)}
        self.assertIn("New York City", resolved)
        self.assertNotIn("New York City", unresolved)

    def test_empty_query(self):
        with self.assertRaises(ValueError):
            site().opensearch("")


class TestPrefixSearch(VCRTestCase):
    def test_prefixsearch(self):
        res = site().prefixsearch("ba")
        self.assertEqual(len(res), 10)
        # CirrusSearch matches the prefix against any word in the title
        self.assertTrue(all(any(word.lower().startswith("ba") for word in title.split()) for title in res))

    def test_results(self):
        wiki = site()
        self.assertEqual(len(wiki.prefixsearch("ba", results=5)), 5)
        self.assertEqual(len(wiki.prefixsearch("ba", results=30)), 30)

    def test_max(self):
        wiki = site()
        self.assertGreater(len(wiki.prefixsearch("ba", results=None)), 30)
        self.assertGreater(len(wiki.prefixsearch("ba", results=501)), 30)

    def test_empty_prefix(self):
        with self.assertRaises(ValueError) as ctx:
            site().prefixsearch(" ")
        self.assertEqual(str(ctx.exception), "Prefix must be specified")


class TestSummary(VCRTestCase):
    def test_first_section(self):
        summary = site().summary("chess")
        self.assertTrue(summary.startswith("Chess is a board game"))
        self.assertNotIn("==", summary)

    def test_chars(self):
        summary = site().summary("chess", chars=50)
        self.assertTrue(summary.startswith("Chess is a board game"))
        self.assertLessEqual(len(summary), 54)  # 50 + ellipsis

    def test_sentences(self):
        wiki = site()
        one = wiki.summary("chess", sentences=1)
        three = wiki.summary("chess", sentences=3)
        self.assertTrue(three.startswith(one))
        self.assertGreater(len(three), len(one))

    def test_no_auto_suggest(self):
        self.assertEqual(site().summary("Chess", auto_suggest=False), site().summary("chess"))


class TestCategoryMembers(VCRTestCase):
    def test_with_subcategories(self):
        pages, subcats = site().categorymembers("Abstract strategy games", results=None)
        self.assertTrue(pages)
        self.assertTrue(subcats)
        self.assertFalse(any(cat.startswith("Category:") for cat in subcats))

    def test_with_subcategories_limited(self):
        pages, subcats = site().categorymembers("Abstract strategy games", results=15)
        self.assertEqual(len(pages) + len(subcats), 15)

    def test_without_subcategories(self):
        pages = site().categorymembers("Abstract strategy games", results=15, subcategories=False)
        self.assertIsInstance(pages, list)
        self.assertEqual(len(pages), 15)

    def test_limited(self):
        self.assertEqual(len(site().categorymembers("Abstract strategy games", results=5, subcategories=False)), 5)

    def test_all_with_continuation(self):
        """more members than one request returns (500)"""
        pages, subcats = site().categorymembers("Chess International Masters", results=None)
        self.assertGreater(len(pages), 500)
        self.assertEqual(subcats, [])
        self.assertEqual(len(pages), len(set(pages)))

    def test_results_over_max(self):
        pages = site().categorymembers("Chess International Masters", results=520, subcategories=False)
        self.assertEqual(len(pages), 520)

    def test_other_site(self):
        pages, _ = site(AWOIAF).categorymembers("House Stark", results=10)
        self.assertTrue(pages)

    def test_empty_category(self):
        with self.assertRaises(ValueError) as ctx:
            site().categorymembers("")
        self.assertEqual(str(ctx.exception), "Category must be specified")

    def test_legacy_query_continue(self):
        """MediaWiki < 1.26 continues with "query-continue" instead of "continue" """
        wiki = site()
        responses = [
            {
                "query": {
                    "categorymembers": [{"title": "A", "type": "page"}, {"title": "Category:B", "type": "subcat"}]
                },
                "query-continue": {"categorymembers": {"cmcontinue": "page|C"}},
            },
            {"query": {"categorymembers": [{"title": "C", "type": "file"}]}},
        ]
        with mock.patch.object(MediaWiki, "wiki_request", side_effect=responses) as request:
            self.assertEqual(wiki.categorymembers("Legacy", results=None), (["A", "C"], ["B"]))
        self.assertEqual(request.call_args_list[1][0][0]["cmcontinue"], "page|C")


class TestWikiRequest(VCRTestCase):
    def test_defaults(self):
        res = site().wiki_request({"meta": "siteinfo", "siprop": "general"})
        self.assertEqual(res["query"]["general"]["sitename"], "Wikipedia")

    def test_other_action(self):
        res = site().wiki_request({"action": "parse", "page": "Chess", "prop": "sections"})
        self.assertIn("parse", res)
        self.assertTrue(res["parse"]["sections"])

    def test_api_error_passed_through(self):
        res = site().wiki_request({"list": "nonexistent-module"})
        self.assertIn("warnings", res)

    def test_check_error_response(self):
        for info, exc in [
            ("HTTP request timed out.", HTTPTimeoutError),
            ("Pool queue is full", HTTPTimeoutError),
            ("Page coordinates unknown.", MediaWikiGeoCoordError),
            ("Something else", MediaWikiException),
        ]:
            with self.assertRaises(exc):
                MediaWiki._check_error_response({"error": {"info": info}}, "query")
        MediaWiki._check_error_response({"query": {}}, "query")  # no error: no exception

    def test_url(self):
        self.assertEqual(site().api_url, WIKIPEDIA)


if __name__ == "__main__":
    unittest.main()
