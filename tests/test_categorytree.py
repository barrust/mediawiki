"""
Category trees (uses small Wikipedia category trees to keep the cassettes small)
"""

import unittest
from unittest import mock

import requests

from mediawiki import MediaWiki, MediaWikiCategoryTreeError, PageError
from tests.utilities import VCRTestCase, find_depth, site

VARIANTS = "Chess variants"  # full tree: about a dozen categories, depth 3
BLED = "Bled"  # full tree: a handful of categories, depth 2


class TestCategoryTree(VCRTestCase):
    def test_structure(self):
        tree = site().categorytree(VARIANTS, depth=1)
        node = tree[VARIANTS]
        self.assertEqual(set(node), {"depth", "links", "parent-categories", "sub-categories"})
        self.assertEqual(node["depth"], 0)
        self.assertTrue(node["links"])
        self.assertIn("Chess", node["parent-categories"])
        self.assertTrue(node["sub-categories"])

    def test_depth_limited(self):
        """leaf categories at the depth limit are listed but not expanded"""
        tree = site().categorytree(VARIANTS, depth=1)
        subcats = tree[VARIANTS]["sub-categories"]
        for child in subcats.values():
            self.assertEqual(child["depth"], 1)
            self.assertTrue(all(grandchild is None for grandchild in child["sub-categories"].values()))
        self.assertEqual(find_depth(tree[VARIANTS]), 1)

    def test_depth_2(self):
        self.assertEqual(find_depth(site().categorytree(VARIANTS, depth=2)[VARIANTS]), 2)

    def test_full_depth(self):
        wiki = site()
        self.assertEqual(find_depth(wiki.categorytree(VARIANTS, depth=None)[VARIANTS]), 3)
        self.assertEqual(find_depth(wiki.categorytree(BLED, depth=None)[BLED]), 2)

    def test_list_of_categories(self):
        wiki = site()
        tree = wiki.categorytree([VARIANTS, BLED], depth=None)
        self.assertEqual(set(tree), {VARIANTS, BLED})
        self.assertEqual(tree[BLED], wiki.categorytree(BLED, depth=None)[BLED])

    def test_list_skips_empty(self):
        wiki = site()
        self.assertEqual(set(wiki.categorytree([BLED, None, ""], depth=None)), {BLED})

    def test_bad_category(self):
        with self.assertRaises(PageError) as ctx:
            site().categorytree("Chess Ebola Bled")
        self.assertEqual(str(ctx.exception), '"Category:Chess Ebola Bled" does not match any pages. Try another query!')

    def test_invalid_category(self):
        wiki = site()
        for category in (None, "", [None], [""]):
            with self.assertRaises(ValueError) as ctx:
                wiki.categorytree(category)
            self.assertEqual(
                str(ctx.exception),
                "CategoryTree: Parameter 'category' must either be a list of one or more categories or a string; "
                f"provided: '{category}'",
            )

    def test_invalid_depth(self):
        with self.assertRaises(ValueError) as ctx:
            site().categorytree(BLED, depth=0)
        self.assertEqual(
            str(ctx.exception),
            "CategoryTree: Parameter 'depth' must be either None (for the full tree) or be greater than 0",
        )

    def test_network_errors_retried(self):
        """transient errors are retried, then reported"""
        wiki = site()
        error = requests.exceptions.ConnectionError("boom")
        with (
            mock.patch.object(MediaWiki, "categorymembers", side_effect=error) as members,
            mock.patch("mediawiki.mediawiki.time.sleep") as sleep,
            self.assertRaises(MediaWikiCategoryTreeError) as ctx,
        ):
            wiki.categorytree(BLED)
        self.assertEqual(members.call_count, 11)
        self.assertEqual(sleep.call_count, 11)
        self.assertEqual(ctx.exception.category, BLED)
        self.assertEqual(
            str(ctx.exception),
            f"Categorytree threw an exception for trying to get the same category '{BLED}' too many times. "
            "Please try again later and perhaps use the rate limiting option.",
        )

    def test_retry_then_succeed(self):
        wiki = site()
        real = MediaWiki.categorymembers
        calls = []

        def flaky(self, *args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise requests.exceptions.Timeout("slow")
            return real(self, *args, **kwargs)

        with (
            mock.patch.object(MediaWiki, "categorymembers", autospec=True, side_effect=flaky),
            mock.patch("mediawiki.mediawiki.time.sleep"),
        ):
            tree = wiki.categorytree(BLED, depth=1)
        self.assertIn(BLED, tree)

    def test_other_errors_not_retried(self):
        wiki = site()
        with (
            mock.patch.object(MediaWiki, "categorymembers", side_effect=KeyError("bug")) as members,
            self.assertRaises(KeyError),
        ):
            wiki.categorytree(BLED)
        self.assertEqual(members.call_count, 1)


if __name__ == "__main__":
    unittest.main()
