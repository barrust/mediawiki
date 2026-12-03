"""
Non-Wikimedia sites: wikis without CirrusSearch or TextExtracts, older MediaWiki versions, different markup
"""

import unittest
from unittest import mock

from mediawiki import MediaWiki, PageError
from tests.utilities import ARCH, COPPERMIND, GENTOO, WIKIPEDIA, VCRTestCase, site


class TestExactTitleFirst(VCRTestCase):
    """auto_suggest must not replace an existing title with the top full-text search hit"""

    def test_arch_exact_title(self):
        wiki = site(ARCH)
        self.assertNotEqual(wiki.search("Pacman", results=1), ["Pacman"])  # search ranks a different page first
        self.assertEqual(wiki.page("Pacman").title, "Pacman")

    def test_gentoo_exact_title(self):
        self.assertEqual(site(GENTOO).page("Portage").title, "Portage")

    def test_case_is_still_fixed(self):
        """a lower-case title still resolves (MediaWiki normalization / redirects)"""
        self.assertEqual(site(WIKIPEDIA).page("rubber duck").title, "Rubber duck")

    def test_missing_title_falls_back_to_suggestion(self):
        wiki = site(WIKIPEDIA)
        self.assertEqual(wiki.page("Rubber ducky toy bath").title, wiki.suggest("Rubber ducky toy bath"))

    def test_missing_page_error(self):
        with self.assertRaises(PageError):
            site(ARCH).page("Zzqqxxj nonexistent page title")

    def test_geosearch_title_exact(self):
        """the page given is used as-is (gspage excludes the page itself from the results)"""
        wiki = site(WIKIPEDIA)
        self.assertEqual(wiki._resolve_title("lake bled"), "Lake Bled")
        self.assertIn("Bled Castle", wiki.geosearch(title="lake bled", radius=1000))

    def test_resolve_missing_title_uses_suggest(self):
        wiki = site(ARCH)
        with mock.patch.object(MediaWiki, "suggest", return_value="Pacman") as suggest:
            self.assertEqual(wiki._resolve_title("Zzqqxxj nonexistent page title"), "Pacman")
        suggest.assert_called_once()

    def test_prefixsearch_results_none(self):
        self.assertIn("Pacman", site(ARCH).prefixsearch("Pacman", results=None))


class TestWithoutTextExtracts(VCRTestCase):
    """content / summary / sections fall back to the parsed HTML when TextExtracts is missing"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.wiki = site(ARCH)
        cls.page = cls.wiki.page("Pacman", auto_suggest=False)

    def test_no_text_extracts(self):
        self.assertNotIn("TextExtracts", self.wiki.extensions)

    def test_content(self):
        content = self.page.content
        self.assertTrue(content.startswith("The pacman package manager"))
        self.assertNotIn("[edit]", content)
        self.assertNotIn("Related articles", content)  # sidebar box is dropped
        self.assertTrue(self.page.revision_id)

    def test_summary(self):
        summary = self.page.summary
        self.assertTrue(summary.startswith("The pacman package manager"))
        self.assertNotIn("==", summary)
        self.assertTrue(self.page.content.startswith(summary))

    def test_summarize(self):
        self.assertEqual(self.page.summarize(chars=50), self.page.summary[:50])
        one = self.page.summarize(sentences=1)
        self.assertEqual(one, "The pacman package manager is one of the major distinguishing features of Arch Linux.")
        self.assertEqual(self.page.summarize(), self.page.summary)

    def test_sections(self):
        self.assertIn("Configuration", self.page.sections)
        self.assertIn("Configuration", self.page.table_of_contents)
        self.assertTrue(self.page.section("Configuration"))

    def test_site_summary(self):
        self.assertEqual(self.wiki.summary("Pacman", auto_suggest=False, sentences=1), self.page.summarize(sentences=1))

    def test_gentoo(self):
        page = site(GENTOO).page("Portage")
        self.assertTrue(page.summary.startswith("Portage is the official package manager"))
        self.assertIn("Installation", page.sections)


class TestOlderMediaWiki(VCRTestCase):
    """Coppermind runs MediaWiki 1.35 (legacy heading markup, absolute image URLs)"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.wiki = site(COPPERMIND)

    def test_version(self):
        self.assertEqual(self.wiki.api_version.split(".")[:2], ["1", "35"])

    def test_logos_absolute_src(self):
        """absolute image URLs must not get a second scheme prefixed"""
        logos = self.wiki.page("Syl", auto_suggest=False).logos
        self.assertTrue(logos)
        self.assertTrue(all(logo.startswith("https://") and "https:https:" not in logo for logo in logos))

    def test_section_links_legacy_markup(self):
        page = self.wiki.page("Syl", auto_suggest=False)
        self.assertTrue(page.parse_section_links(page.sections[0]))


class TestRequests(VCRTestCase):
    """request shape / efficiency"""

    def test_langlinks_single_request(self):
        wiki = site()
        page = wiki.page("Rubber duck", auto_suggest=False)
        # MediaWiki uses __slots__, so wrap the method on the class
        with mock.patch.object(MediaWiki, "_get_response", autospec=True, side_effect=MediaWiki._get_response) as get:
            langlinks = page.langlinks
        self.assertGreater(len(langlinks), 10)  # more than the API's default limit of 10 per request
        self.assertEqual(get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
