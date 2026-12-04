"""
MediaWikiPage: loading (redirects, disambiguation, errors), properties, sections and HTML parsing
"""

import unittest
from decimal import Decimal
from unittest import mock

from mediawiki import DisambiguationError, MediaWiki, MediaWikiPage, PageError, RedirectError
from tests.utilities import AWOIAF, VCRTestCase, flatten_toc, site

BPP = "BPP (complexity)"  # small Wikipedia article with sections, links, categories, references


class TestPageLoading(VCRTestCase):
    """finding the page: titles, ids, suggestions, redirects"""

    def test_title(self):
        page = site().page(BPP)
        self.assertEqual(page.title, BPP)
        self.assertEqual(page.pageid, "4079")
        self.assertEqual(page.url, "https://en.wikipedia.org/wiki/BPP_(complexity)")

    def test_pageid(self):
        page = site().page(pageid=4079)
        self.assertEqual(page.title, BPP)

    def test_title_takes_precedence(self):
        self.assertEqual(site().page(BPP, pageid=5134).title, BPP)

    def test_auto_suggest_fixes_case(self):
        self.assertEqual(site().page("bpp (complexity)").title, BPP)

    def test_auto_suggest_uses_search(self):
        self.assertEqual(site().page("yonkers new york city").title, "Yonkers, New York")

    def test_redirect_followed(self):
        page = site().page("P = BPP problem", auto_suggest=False)
        self.assertEqual(page.title, BPP)
        self.assertEqual(page.original_title, BPP)

    def test_redirect_pageid(self):
        page = site().page(pageid=24337758)
        self.assertEqual(page.title, BPP)
        self.assertEqual(str(page.pageid), "4079")

    def test_redirect_error(self):
        with self.assertRaises(RedirectError) as ctx:
            site().page("P = BPP problem", auto_suggest=False, redirect=False)
        self.assertEqual(ctx.exception.title, "P = BPP problem")
        self.assertEqual(
            ctx.exception.message,
            '"P = BPP problem" resulted in a redirect. Set the redirect property to True to allow automatic redirects.',
        )

    def test_redirect_error_pageid(self):
        with self.assertRaises(RedirectError):
            site().page(pageid=24337758, redirect=False)

    def test_normalized_redirect(self):
        """lower case first letter is normalized, then the redirect followed (A Wiki of Ice and Fire)"""
        page = site(AWOIAF).page("arya", auto_suggest=False)
        self.assertEqual(page.title, "Arya Stark")
        self.assertEqual(page.original_title, "Arya Stark")

    def test_missing_title(self):
        with self.assertRaises(PageError) as ctx:
            site().page("gobbilygookqwxz")
        self.assertEqual(ctx.exception.title, "gobbilygookqwxz")
        self.assertEqual(ctx.exception.message, '"gobbilygookqwxz" does not match any pages. Try another query!')

    def test_missing_title_no_suggest(self):
        with self.assertRaises(PageError):
            site().page("gobbilygookqwxz", auto_suggest=False)

    def test_missing_pageid(self):
        with self.assertRaises(PageError) as ctx:
            site().page(pageid=-1)
        self.assertEqual(ctx.exception.pageid, -1)
        self.assertEqual(ctx.exception.message, 'Page id "-1" does not match any pages. Try another id!')

    def test_invalid_title(self):
        with self.assertRaises(PageError):
            site().page("Invalid [title]", auto_suggest=False)

    def test_no_title_or_pageid(self):
        wiki = site()
        for kwargs in ({}, {"title": None}, {"title": "  "}):
            with self.assertRaises(ValueError) as ctx:
                wiki.page(**kwargs)
            self.assertEqual(str(ctx.exception), "Either a title or a pageid must be specified")

    def test_direct_construction(self):
        wiki = site()
        self.assertEqual(MediaWikiPage(wiki, title=BPP).title, BPP)
        with self.assertRaises(ValueError):
            MediaWikiPage(wiki)


class TestDisambiguation(VCRTestCase):
    def test_disambiguation(self):
        with self.assertRaises(DisambiguationError) as ctx:
            site().page("Bush")
        err = ctx.exception
        self.assertEqual(err.title, "Bush")
        self.assertEqual(err.url, "https://en.wikipedia.org/wiki/Bush")
        self.assertIn("George W. Bush", err.options)
        self.assertEqual(err.options, sorted(err.unordered_options))
        self.assertTrue(err.message.startswith('\n"Bush" may refer to: \n  '))
        self.assertTrue(all("title" in d and "description" in d for d in err.details))

    def test_exact_title_disambiguation(self):
        """the exact title is used, even when search would rank another page first"""
        with self.assertRaises(DisambiguationError):
            site().page("bush")

    def test_unlinked_items(self):
        """list items without a link still get a title (issue: missing title in details)"""
        with self.assertRaises(DisambiguationError) as ctx:
            site().page("Leaching")
        details = ctx.exception.details
        self.assertTrue(details)
        self.assertTrue(all(d["title"] for d in details))


class TestPageBasics(VCRTestCase):
    """identity, string forms and preloading"""

    def test_str_repr(self):
        page = site().page(BPP)
        self.assertEqual(str(page), "<MediaWikiPage 'BPP (complexity)'>")
        self.assertEqual(repr(page), str(page))

    def test_unicode_title(self):
        page = site().page("Jacques Léonard Muller", auto_suggest=False)
        self.assertEqual(str(page), "<MediaWikiPage 'Jacques Léonard Muller'>")

    def test_equality(self):
        wiki = site()
        self.assertEqual(wiki.page(BPP), wiki.page(pageid=24337758))
        self.assertNotEqual(wiki.page(BPP), wiki.page("Chess", auto_suggest=False))
        self.assertNotEqual(wiki.page(BPP), "BPP (complexity)")

    def test_equality_missing_attribute(self):
        wiki = site()
        page = wiki.page(BPP)
        other = wiki.page(BPP)
        delattr(other, "pageid")
        self.assertNotEqual(page, other)

    def test_no_preload(self):
        page = site().page(BPP)
        for attr in ("_content", "_summary", "_images", "_references", "_links", "_sections", "_redirects",
                     "_backlinks", "_categories"):  # fmt: skip
            self.assertIsNone(getattr(page, attr), attr)
        self.assertIs(page._coordinates, False)

    def test_preload(self):
        page = site().page(BPP, preload=True)
        for attr in ("_content", "_summary", "_images", "_references", "_links", "_sections", "_redirects",
                     "_backlinks", "_categories"):  # fmt: skip
            self.assertIsNotNone(getattr(page, attr), attr)
        self.assertIsNot(page._coordinates, False)


class TestPageProperties(VCRTestCase):
    """properties of a Wikipedia page (TextExtracts available)"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.page = site().page(BPP)

    def test_content(self):
        content = self.page.content
        self.assertTrue(content.startswith("In computational complexity theory"))
        self.assertIn("== Definition ==", content)

    def test_revision_and_parent(self):
        self.assertIsInstance(self.page.revision_id, int)
        self.assertIsInstance(self.page.parent_id, int)
        self.assertLess(self.page.parent_id, self.page.revision_id)

    def test_summary(self):
        summary = self.page.summary
        self.assertTrue(summary.startswith("In computational complexity theory"))
        self.assertTrue(self.page.content.startswith(summary.split("\n")[0]))
        self.assertNotIn("==", summary)

    def test_summarize(self):
        one = self.page.summarize(sentences=1)
        self.assertTrue(one.endswith("."))
        self.assertGreater(len(self.page.summarize(sentences=2)), len(one))
        self.assertLess(len(self.page.summarize(chars=40)), len(self.page.summary))  # rounded to a word
        self.assertEqual(self.page.summarize(), self.page.summary)

    def test_html(self):
        self.assertIn("mw-parser-output", self.page.html)

    def test_html_uses_action_parse(self):
        """the HTML comes from action=parse; the rvparse option of prop=revisions is deprecated"""
        page = site().page(BPP)
        with mock.patch.object(MediaWiki, "wiki_request", autospec=True, side_effect=MediaWiki.wiki_request) as request:
            html = page.html
        params = [call.args[1] for call in request.call_args_list]
        self.assertEqual([p.get("action") for p in params], ["parse"])
        self.assertFalse(any("rvparse" in p for p in params))
        self.assertNotIn("warnings", request.side_effect(page.mediawiki, dict(params[0])))
        self.assertIn("mw-parser-output", html)
        self.assertNotIn("NewPP limit report", html)

    def test_wikitext(self):
        self.assertIn("{{", self.page.wikitext)
        self.assertIn("[[", self.page.wikitext)

    def test_links(self):
        links = self.page.links
        self.assertIn("Probabilistic Turing machine", links)
        self.assertEqual(links, sorted(links))

    def test_categories(self):
        self.assertIn("Probabilistic complexity classes", self.page.categories)
        self.assertFalse(any(cat.startswith("Category:") for cat in self.page.categories))

    def test_references(self):
        refs = self.page.references
        self.assertTrue(refs)
        self.assertEqual(refs, sorted(refs))

    def test_redirects(self):
        self.assertIn("P = BPP problem", self.page.redirects)

    def test_backlinks(self):
        backlinks = self.page.backlinks
        self.assertIn("Probabilistic Turing machine", backlinks)
        self.assertEqual(backlinks, sorted(backlinks))

    def test_images(self):
        images = self.page.images
        self.assertTrue(all(url.startswith("https://upload.wikimedia.org/") for url in images))

    def test_langlinks(self):
        langlinks = self.page.langlinks
        self.assertEqual(langlinks["fr"], "BPP (complexité)")

    def test_lazy_properties_any_order(self):
        """each lazily loaded property works when it is the first one accessed"""
        wiki = site()
        self.assertIsInstance(wiki.page(BPP).parent_id, int)
        self.assertIsInstance(wiki.page(BPP).revision_id, int)
        self.assertIn("P = BPP problem", wiki.page(BPP).redirects)
        self.assertIn("Probabilistic complexity classes", wiki.page(BPP).categories)
        self.assertTrue(wiki.page(BPP).references)
        self.assertIsNone(wiki.page(BPP).coordinates)

    def test_coordinates_none(self):
        self.assertIsNone(self.page.coordinates)

    def test_preview(self):
        preview = self.page.preview
        self.assertEqual(preview["title"], BPP)
        self.assertIn("extract", preview)

    def test_hatnotes(self):
        self.assertEqual(self.page.hatnotes, [])


class TestPageSections(VCRTestCase):
    """sections, table of contents and section text"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.page = site().page(BPP)

    def test_sections(self):
        sections = self.page.sections
        self.assertEqual(sections[0], "Definition")
        self.assertIn("References", sections)

    def test_table_of_contents(self):
        toc = self.page.table_of_contents
        self.assertEqual(flatten_toc(toc), self.page.sections)
        self.assertTrue(any(children for children in toc.values()))  # has sub-sections

    def test_section(self):
        text = self.page.section("Definition")
        self.assertTrue(text)
        self.assertNotIn("==", text)

    def test_section_header(self):
        self.assertTrue(self.page.summary.startswith(self.page.section(None)[:50]))

    def test_last_section(self):
        self.assertIsNotNone(self.page.section(self.page.sections[-1]) or "")

    def test_sub_section(self):
        """a deeper heading ("=== x ===") is matched in full"""
        parent = next(key for key, children in self.page.table_of_contents.items() if children)
        child = next(iter(self.page.table_of_contents[parent]))
        text = self.page.section(child)
        self.assertTrue(text)
        self.assertFalse(text.startswith("="))

    def test_missing_section(self):
        self.assertIsNone(self.page.section("gobbilygook"))

    def test_large_nested_toc(self):
        page = site().page("New York City", auto_suggest=False)
        toc = page.table_of_contents
        self.assertEqual(flatten_toc(toc), page.sections)
        self.assertIn("History", toc)
        self.assertTrue(toc["History"])
        self.assertTrue(page.section("Climate"))


class TestSectionText(VCRTestCase):
    """section() on a page whose text contains "==" (it used to end the section there)"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.page = site().page("Relational operator", auto_suggest=False)

    def test_section_continues_past_equals(self):
        text = self.page.section("Languages")
        self.assertIn("==", text)
        self.assertGreater(len(text), 1000)
        self.assertFalse(text.rstrip().endswith("if (x"))

    def test_every_section_ends_at_a_heading(self):
        content = self.page.content
        for title in self.page.sections:
            text = self.page.section(title)
            if text is None:
                continue
            end = content.index(text) + len(text)
            rest = content[end:].lstrip("\n")
            self.assertTrue(rest == "" or rest.startswith("="), title)

    def test_intro(self):
        intro = self.page.section(None)
        self.assertTrue(self.page.content.startswith(intro))
        self.assertEqual(intro, self.page.summary.strip())


class TestHtmlParsing(VCRTestCase):
    """logos, hatnotes and section links parsed from the page HTML (current MediaWiki markup)"""

    def test_logos(self):
        logos = site().page("Lake Bled", auto_suggest=False).logos
        self.assertTrue(logos)
        self.assertTrue(all(logo.startswith("https://") and "wikimedia.org/" in logo for logo in logos))

    def test_multiple_logos(self):
        self.assertGreater(len(site().page("Bled Castle", auto_suggest=False).logos), 1)

    def test_no_infobox(self):
        self.assertEqual(site().page("Rubber duck", auto_suggest=False).logos, [])

    def test_hatnotes(self):
        hatnotes = site().page("Chess", auto_suggest=False).hatnotes
        self.assertTrue(hatnotes)
        self.assertTrue(all(isinstance(note, str) and note for note in hatnotes))

    def test_section_links(self):
        page = site().page("Rubber duck", auto_suggest=False)
        see_also = page.parse_section_links("See also")
        self.assertIn(("Rubber duck debugging", "https://en.wikipedia.org/wiki/Rubber_duck_debugging"), see_also)
        self.assertEqual(page.parse_section_links("SEE ALSO"), see_also)
        self.assertEqual(page.parse_section_links("<i>See</i> also"), see_also)

    def test_section_links_external(self):
        links = site().page("Bled Castle", auto_suggest=False).parse_section_links("External links")
        self.assertTrue(links)
        self.assertTrue(any(not url.startswith("https://en.wikipedia.org/") for _, url in links))

    def test_section_links_header(self):
        page = site().page("Rubber duck", auto_suggest=False)
        header = page.parse_section_links(None)
        self.assertTrue(header)
        self.assertFalse(set(header) & set(page.parse_section_links("See also")))

    def test_section_links_missing_section(self):
        self.assertIsNone(site().page("Rubber duck", auto_suggest=False).parse_section_links("No such section"))

    def test_section_links_fragment(self):
        """in-page anchors resolve against the page url"""
        page = site().page("Rubber duck", auto_suggest=False)
        links = [url for _, url in page.parse_section_links(None) if "#" in url]
        self.assertTrue(all(url.startswith(page.url) or "://" in url for url in links))

    def test_section_links_every_section(self):
        """legacy markup (A Wiki of Ice and Fire): every section is found"""
        page = site(AWOIAF).page("Arya Stark", auto_suggest=False)
        found = [page.parse_section_links(section) for section in page.sections]
        self.assertTrue(all(links is not None for links in found))
        self.assertTrue(any(found))

    def test_headlines_parses_html_on_demand(self):
        """the section headings are found even before anything else has parsed the page HTML"""
        page = site().page("Rubber duck", auto_suggest=False)
        self.assertIsNone(page._soup)
        headings = [heading.get_text() for heading in page._headlines()]
        self.assertIn("See also", headings)

    def test_section_links_no_html(self):
        page = site().page(BPP)
        page._html = ""
        self.assertIsNone(page.parse_section_links("Definition"))


class TestOtherSite(VCRTestCase):
    """a page on a non-Wikimedia site (A Wiki of Ice and Fire)"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.page = site(AWOIAF).page("Arya Stark")

    def test_basics(self):
        self.assertEqual(self.page.title, "Arya Stark")
        self.assertEqual(self.page.url, "https://awoiaf.westeros.org/index.php/Arya_Stark")

    def test_content_and_sections(self):
        self.assertIn("Arya", self.page.content)
        self.assertTrue(self.page.sections)
        self.assertTrue(self.page.section(self.page.sections[0]))
        self.assertIn("Arya", self.page.summary)

    def test_lists(self):
        self.assertIn("Jon Snow", self.page.links)
        self.assertTrue(self.page.categories)
        self.assertTrue(self.page.images)
        self.assertGreater(len(self.page.backlinks), 500)  # continued query
        self.assertIn("Arya", self.page.redirects)


class TestPageRegressions(VCRTestCase):
    """special cases found in the wild"""

    def test_coordinates(self):
        lat, lon = site().page("Washington Monument", auto_suggest=False).coordinates
        self.assertEqual((round(lat, 4), round(lon, 4)), (Decimal("38.8894"), Decimal("-77.0353")))

    def test_large_continued_links(self):
        """links are continued across several requests (continue='||...')"""
        links = site().page("Washington Monument", auto_suggest=False).links
        self.assertGreater(len(links), 500)
        self.assertEqual(len(links), len(set(links)))

    def test_references_without_scheme(self):
        refs = site().page("Minneapolis", auto_suggest=False).references
        self.assertTrue(refs)
        self.assertTrue(all("//" in ref or ref.startswith(("http", "ftp", "mailto")) for ref in refs))

    def test_hidden_file(self):
        """issue #14: images without a url (hidden files) are skipped instead of raising KeyError"""
        images = site().page("One Two Three... Infinity", auto_suggest=False).images
        self.assertTrue(all(url.startswith("http") for url in images))

    def test_images_terminate(self):
        """issue #15: image continuation used to loop forever"""
        wiki = site()
        page = wiki.page("Rober Eryol", auto_suggest=False)
        with mock.patch.object(MediaWiki, "_get_response", autospec=True, side_effect=MediaWiki._get_response) as get:
            images = page.images
        self.assertLess(get.call_count, 20)
        self.assertEqual(images, sorted(set(images)))


if __name__ == "__main__":
    unittest.main()
