"""MediaWikiPage class module."""

# MIT License
# Author: Tyler Barrus (barrust@gmail.com)

import re
from collections import OrderedDict
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from mediawiki.exceptions import (
    ODD_ERROR_MESSAGE,
    DisambiguationError,
    MediaWikiException,
    PageError,
    RedirectError,
)
from mediawiki.utilities import is_relative_url, str_or_unicode

_HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
_BLOCKS = ["p", "li", "dd", "dt", "pre", "blockquote", "br", "div"]
# roughly what TextExtracts strips by default (plus `aside`, used for infoboxes on e.g. Fandom)
_NON_TEXT = (
    "table, figure, aside, script, style, input, sup.reference, ol.references, ul.gallery, .mw-editsection, "
    ".mw-references-wrap, .reflist, .navbox, .hatnote, .thumb, .toc, #toc, .noprint, .noexcerpt, .error, "
    ".sortkey, .mw-empty-elt"
)


def _section_headings(content: str) -> list[tuple[int, int, str]]:
    """Find the section headings in plain text page content.

    A heading is a whole line such as "== Title ==" or "=== Sub-section ===", with the same number of "=" on both
    sides. This checks each line directly rather than with a regex, so its cost stays linear in the size of the
    content whatever the page contains.

    Returns:
        list: (start, end, title) for each heading line, in order
    """
    headings = []
    position = 0
    for line in content.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("=") and stripped.endswith("="):
            leading = len(stripped) - len(stripped.lstrip("="))
            trailing = len(stripped) - len(stripped.rstrip("="))
            title = stripped[leading : len(stripped) - trailing].strip()
            if leading == trailing and title:
                headings.append((position, position + len(line), title))
        position += len(line)
    return headings


def html_to_text(html: str) -> str:
    """Convert parsed page HTML into plain text resembling TextExtracts output.

    Headings become `== Heading ==` section markers so that section parsing works the same way.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    for elm in soup.select(_NON_TEXT):
        if not getattr(elm, "decomposed", False):
            elm.decompose()
    # TextExtracts drops every <div> inside the parser output (sidebars, notices, galleries, ...). Do the same,
    # but keep any <div> wrapping a heading: those are structure (section wrappers, the 1.43+ div.mw-heading)
    root = soup.find("div", class_="mw-parser-output") or soup
    for div in root.find_all("div"):
        if getattr(div, "decomposed", False) or "mw-heading" in (div.get("class") or []):
            continue
        if div.find(_HEADINGS) is None:
            div.decompose()
    for heading in soup.find_all(_HEADINGS):
        marks = "=" * int(heading.name[1])
        title = " ".join(heading.get_text(" ", strip=True).split())
        heading.replace_with(f"\n\n{marks} {title} {marks}\n")
    for block in soup.find_all(_BLOCKS):
        if "mw-heading" not in (block.get("class") or []):  # the heading text already ends with a newline
            block.insert_after("\n")
    text = "\n".join(line.strip() for line in soup.get_text().splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _attr(tag: Tag, name: str) -> str | None:
    """Return a tag attribute as a string; multi-valued attributes (e.g. `class`) are joined with spaces."""
    value = tag.get(name)
    if value is None or isinstance(value, str):
        return value
    return " ".join(value)


def _classes(tag: Tag) -> list[str]:
    """Return a tag's CSS classes as a list."""
    value = tag.get("class")
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _absolute_src(src: str, base_url: str) -> str:
    """Make an image src absolute."""
    if src.startswith("//"):
        return f"https:{src}"
    if src.startswith("/"):
        return f"{base_url}{src}"
    return src


class MediaWikiPage:
    """MediaWiki Page Instance.

    Args:
        mediawiki (MediaWiki): MediaWiki class object from which to pull
        title (str): Title of page to retrieve
        pageid (int): MediaWiki site pageid to retrieve
        redirect (bool): **True:** Follow redirects
        preload (bool): **True:** Load most properties after getting page
        original_title (str): Not to be used from the caller; used to help follow redirects

    Attributes:
        title (str): The page's title, after following any redirect
        pageid (int): The page's id on the site
        url (str): The page's full URL
        original_title (str): The title that was asked for, before any redirect
        mediawiki (MediaWiki): The :py:class:`mediawiki.MediaWiki` object the page was loaded through

    Raises:
        :py:func:`mediawiki.exceptions.PageError`: if page provided does not exist
        :py:func:`mediawiki.exceptions.DisambiguationError`: if page provided is a disambiguation page
        :py:func:`mediawiki.exceptions.RedirectError`: if redirect is **False** and the pageid or title
            provided redirects to another page

    Warning:
        This should never need to be used directly! Please use :func:`mediawiki.MediaWiki.page`
    """

    __slots__ = [
        "mediawiki",
        "url",
        "title",
        "original_title",
        "pageid",
        "_content",
        "_revision_id",
        "_parent_id",
        "_html",
        "_soup",
        "_images",
        "_references",
        "_categories",
        "_coordinates",
        "_links",
        "_redirects",
        "_backlinks",
        "_langlinks",
        "_summary",
        "_sections",
        "_table_of_contents",
        "_logos",
        "_hatnotes",
        "_wikitext",
        "_preview",
    ]

    def __init__(
        self,
        mediawiki,
        title: str | None = None,
        pageid: int | None = None,
        redirect: bool = True,
        preload: bool = False,
        original_title: str = "",
    ):
        self.mediawiki = mediawiki
        self.url: str | None = None
        if title is not None:
            self.title = title
            self.original_title = original_title or title
        elif pageid is not None:
            self.pageid = pageid
        else:
            raise ValueError("Either a title or a pageid must be specified")

        self._content: str | None = None
        self._revision_id: int | None = None
        self._parent_id: int | None = None
        self._html: bool | str = False  # None signifies nothing returned...
        self._images: list[str] | None = None
        self._references: list[str] | None = None
        self._categories: list[str] | None = None
        self._coordinates: bool | None | tuple[Decimal, Decimal] = False  # None signifies nothing returned...
        self._links: list[str] | None = None
        self._redirects: list[str] | None = None
        self._backlinks: list[str] | None = None
        self._langlinks: dict[str, str] | None = None
        self._summary: str | None = None
        self._sections: list[str] | None = None
        self._table_of_contents: dict[str, Any] | None = None
        self._logos: list[str] | None = None
        self._hatnotes: list[str] | None = None
        self._soup: BeautifulSoup | None = None
        self._wikitext: str | None = None
        self._preview: dict[str, str] | None = None

        self.__load(redirect=redirect, preload=preload)

        preload_props = [
            "content",
            "summary",
            "images",
            "references",
            "links",
            "sections",
            "redirects",
            "coordinates",
            "backlinks",
            "categories",
        ]
        if preload:
            for prop in preload_props:
                getattr(self, prop)

    # end __init__

    def __repr__(self):
        """Return the same text as str()."""
        return self.__str__()

    def __unicode__(self):
        """Return the page as `<MediaWikiPage 'title'>`."""
        return f"""<MediaWikiPage '{self.title}'>"""

    def __str__(self):
        """Return the page as `<MediaWikiPage 'title'>`, safe for the current stdout."""
        return str_or_unicode(self.__unicode__())

    def __eq__(self, other):
        """Pages are equal when their pageid, title and url match."""
        try:
            return self.pageid == other.pageid and self.title == other.title and self.url == other.url
        except AttributeError:
            return False

    # Properties
    def _pull_content_revision_parent(self) -> tuple[str | None, int | None, int | None]:
        """Combine the pulling of these three properties."""
        if self._revision_id is None:
            query_params = {
                "prop": "extracts|revisions",
                "explaintext": "",
                "rvprop": "ids",
            }
            query_params.update(self.__title_query_param())
            request = self.mediawiki.wiki_request(query_params)
            page_info = request["query"]["pages"][self.pageid]
            self._content = page_info.get("extract", None)
            self._revision_id = page_info["revisions"][0]["revid"]
            self._parent_id = page_info["revisions"][0]["parentid"]

            if self._content is None and not self._has_text_extracts:
                # No TextExtracts (common outside of Wikimedia): build the plain text from the parsed HTML
                self._content = html_to_text(self.html)
        return self._content, self._revision_id, self._parent_id

    @property
    def _has_text_extracts(self) -> bool:
        """bool: whether the site provides the TextExtracts extension (prop=extracts)."""
        return "TextExtracts" in self.mediawiki.extensions

    def _fallback_summary(self, sentences: int = 0, chars: int = 0) -> str:
        """Approximate the TextExtracts summary from the page content when the extension is missing."""
        intro = self.content.split("\n==", 1)[0].strip()
        if sentences:
            parts = re.split(r"(?<=[.!?])\s+", intro)
            return " ".join(parts[: min(sentences, 10)])
        if chars:
            return intro[: max(chars, 1)]
        return intro

    @property
    def content(self) -> str:
        """str: The page content in text format.

        Note:
            Not settable
        Note:
            Side effect is to also get revision_id and parent_id
        """
        if self._content is None:
            self._pull_content_revision_parent()
        return self._content  # type: ignore

    @property
    def revision_id(self) -> int:
        """int: The current revision id of the page.

        Note:
            Not settable
        Note:
            Side effect is to also get content and parent_id
        """
        if self._revision_id is None:
            self._pull_content_revision_parent()
        return self._revision_id  # type: ignore

    @property
    def parent_id(self) -> int:
        """int: The parent id of the page.

        Note:
            Not settable
        Note:
            Side effect is to also get content and revision_id
        """
        if self._parent_id is None:
            self._pull_content_revision_parent()
        return self._parent_id  # type: ignore

    @property
    def html(self) -> str:
        """str: HTML representation of the page.

        Note:
            Not settable
        Warning:
            This can be slow for very large pages
        """
        if self._html is False:
            self._html = self._parsed_html(self.pageid)
        return self._html  # type: ignore

    def _parsed_html(self, pageid: int | str) -> str:
        """Return the parsed HTML of the page's current revision.

        Uses `action=parse` (the `rvparse` option of `prop=revisions` is deprecated); the limit report, an HTML comment
        with parser statistics, is left out so the HTML matches what `rvparse` returned.
        """
        query_params = {
            "action": "parse",
            "pageid": pageid,
            "prop": "text",
            "formatversion": 2,
            "disablelimitreport": 1,
        }
        request = self.mediawiki.wiki_request(query_params)
        self.mediawiki._check_error_response(request, getattr(self, "title", str(pageid)))
        return request["parse"]["text"]

    @property
    def wikitext(self) -> str:
        """str: Wikitext representation of the page.

        Note:
            Not settable
        """
        if self._wikitext is None:
            query_params = {
                "action": "parse",
                "pageid": self.pageid,
                "prop": "wikitext",
                "formatversion": "latest",
            }
            request = self.mediawiki.wiki_request(query_params)
            wikitext: str = request["parse"]["wikitext"]
            self._wikitext = wikitext
        return self._wikitext

    @property
    def images(self) -> list[str]:
        """list: Images on the page.

        Note:
            Not settable
        """
        if self._images is None:
            params = {
                "generator": "images",
                "gimlimit": "max",
                "prop": "imageinfo",  # this will be replaced by fileinfo
                "iiprop": "url",
            }
            self._images = [
                page["imageinfo"][0]["url"]
                for page in self._continued_query(params)
                if "imageinfo" in page and "url" in page["imageinfo"][0]
            ]
            self._images = sorted(self._images)
        return self._images

    @property
    def logos(self) -> list[str]:
        """list: Parse images within the infobox signifying either the main image or logo.

        Note:
            Not settable
        Note:
            Side effect is to also pull the html which can be slow
        Note:
            This is a parsing operation and not part of the standard API
        """
        if self._logos is None:
            self._logos = []
            # Cache the results of parsing the html, so that multiple calls happen much faster
            if not self._soup:
                self._soup = BeautifulSoup(self.html, "html.parser")
            info = self._soup.find("table", {"class": "infobox"})
            if info is not None and isinstance(info, Tag):
                # "a.image" is the legacy parser markup; MediaWiki 1.40+ uses "a.mw-file-description"
                children = info.select("a.image, a.mw-file-description")
                for child in children:
                    src = _attr(child.img, "src") if child.img is not None else None
                    if src:
                        self._logos.append(_absolute_src(src, self.mediawiki.base_url))
        return self._logos

    @property
    def hatnotes(self) -> list[str]:
        """list: Parse hatnotes from the HTML.

        Note:
            Not settable
        Note:
            Side effect is to also pull the html which can be slow
        Note:
            This is a parsing operation and not part of the standard API
        """
        if self._hatnotes is None:
            self._hatnotes = []
            # Cache the results of parsing the html, so that multiple calls happen much faster
            if not self._soup:
                self._soup = BeautifulSoup(self.html, "html.parser")
            notes = self._soup.find_all("div", class_="hatnote")
            if notes is not None:
                for note in notes:
                    self._hatnotes.append("".join(child.get_text() for child in note.children))
        return self._hatnotes

    @property
    def references(self) -> list[str]:
        """list: External links, or references, listed anywhere on the MediaWiki page.

        Note:
            Not settable
        Note:
            May include external links within page that are not technically cited anywhere.
        """
        if self._references is None:
            self._references = []
            self.__pull_combined_properties()
        return self._references

    @property
    def categories(self) -> list[str]:
        """list: Non-hidden categories on the page.

        Note:
            Not settable
        """
        if self._categories is None:
            self._categories = []
            self.__pull_combined_properties()
        return self._categories

    @property
    def coordinates(self) -> tuple[Decimal, Decimal] | None:
        """tuple: GeoCoordinates of the place referenced as a (lat, long) tuple of Decimals, or None if not present.

        Note:
            Not settable
        Note:
            Requires the GeoData extension to be installed
        """
        if self._coordinates is False:
            self._coordinates = None
            self.__pull_combined_properties()
        return self._coordinates  # type: ignore

    @property
    def links(self) -> list[str]:
        """list: List of all MediaWiki page links on the page.

        Note:
            Not settable
        """
        if self._links is None:
            self._links = []
            self.__pull_combined_properties()
        return self._links

    @property
    def redirects(self) -> list[str]:
        """list: List of all redirects to this page; **i.e.,** the titles listed here will redirect to this page title.

        Note:
            Not settable
        """
        if self._redirects is None:
            self._redirects = []
            self.__pull_combined_properties()
        return self._redirects

    @property
    def backlinks(self) -> list[str]:
        """list: Pages that link to this page.

        Note:
            Not settable
        """
        if self._backlinks is None:
            self._backlinks = []
            params = {
                "action": "query",
                "list": "backlinks",
                "bltitle": self.title,
                "bllimit": "max",
                "blfilterredir": "nonredirects",
                "blnamespace": 0,
            }
            tmp = [link["title"] for link in self._continued_query(params, "backlinks")]
            self._backlinks = sorted(tmp)
        return self._backlinks

    @property
    def langlinks(self) -> dict[str, str]:
        """dict: Names of the page in other languages.

        The key is the language code and the value is the name of the page in that language.

        Note:
            Not settable
        Note:
            list of all language links from the provided pages to other
            languages according to: https://www.mediawiki.org/wiki/API:Langlinks
        """
        if self._langlinks is None:
            params = {"prop": "langlinks", "lllimit": "max"}
            query_result = self._continued_query(params)

            langlinks = {}
            for lang_info in query_result:
                langlinks[lang_info["lang"]] = lang_info["*"]
            self._langlinks = langlinks
        return self._langlinks

    @property
    def preview(self) -> dict[str, str]:
        """dict: Page preview information that builds the preview hover.

        Note:
            Not settable
        """
        if self._preview is None:
            params = {
                "action": "query",
                "formatversion": "2",
                "prop": "info|extracts|pageimages|revisions|pageterms|coordinates|pageviews",
                "exsentences": "5",
                "explaintext": "true",
                "piprop": "thumbnail|original",
                "pithumbsize": "320",
                "pilicense": "any",
                "rvprop": "timestamp|ids",
                "wbptterms": "description",
                "titles": self.title,
            }
            raw = self.mediawiki.wiki_request(params)
            preview: dict[str, str] = raw.get("query", {}).get("pages", [])[0]
            self._preview = preview
        return self._preview

    @property
    def summary(self) -> str | None:
        """str: Default page summary.

        Note:
            Not settable
        """
        if self._summary is None:
            self.__pull_combined_properties()
            if self._summary is None:
                self._summary = "" if self._has_text_extracts else self._fallback_summary()
        return self._summary

    def summarize(self, sentences: int = 0, chars: int = 0) -> str:
        """Summarize page either by number of sentences, chars, or first section (**default**).

        Args:
            sentences (int): Number of sentences to use in summary (first `x` sentences)
            chars (int): Number of characters to use in summary (first `x` characters)

        Returns:
            str: The summary of the MediaWiki page
        Note:
            Precedence for parameters: sentences then chars; if both are 0 then the entire first section is returned
        Note:
            Without the TextExtracts extension the summary is approximated from the page HTML
        """
        if not self._has_text_extracts:
            return self._fallback_summary(sentences, chars)
        query_params: dict[str, Any] = {"prop": "extracts", "explaintext": "", "titles": self.title}
        if sentences:
            query_params["exsentences"] = min(sentences, 10)
        elif chars:
            query_params["exchars"] = max(chars, 1)
        else:
            query_params["exintro"] = ""

        request = self.mediawiki.wiki_request(query_params)
        return request["query"]["pages"][self.pageid].get("extract")

    @property
    def sections(self) -> list[str]:
        """list: Table of contents sections.

        Note:
            Not settable
        """
        # NOTE: Due to MediaWiki sites adding superscripts or italics or bold
        #       information in the sections, moving to regex to get the
        #       `non-decorated` name instead of using the query api!
        if self._sections is None:
            self._parse_sections()
            if self._sections is None:
                self._sections = []
        return self._sections

    @property
    def table_of_contents(self) -> dict[str, Any]:
        """OrderedDict: Dictionary of sections and sub-sections.

        Note:
            Leaf nodes are empty OrderedDict objects
        Note:
            Not settable
        """
        if self._table_of_contents is None:
            self._parse_sections()
            if self._table_of_contents is None:
                self._table_of_contents = {}
        return self._table_of_contents

    def section(self, section_title: str | None) -> str | None:
        """Plain text section content.

        Args:
            section_title (str|None): Name of the section to pull or None for the header section
        Returns:
            str or None: The content of the section; **None** if the section isn't found or is empty
        Note:
            Use **None** if the header section is desired
        Note:
            Only the text between the title and the next section or sub-section title is returned
        Note:
            Side effect is to also pull the content which can be slow
        Note:
            This is a parsing operation and not part of the standard API
        """
        content = self.content or ""
        # only whole lines such as "== Title ==" are headings; "a == b" inside the text is not
        headings = _section_headings(content)
        if not section_title:
            start, end = 0, headings[0][0] if headings else len(content)
        else:
            position = next((i for i, heading in enumerate(headings) if heading[2] == section_title), None)
            if position is None:
                return None
            start = headings[position][1]
            end = headings[position + 1][0] if position + 1 < len(headings) else len(content)
        return content[start:end].strip() or None

    def parse_section_links(self, section_title: str | None) -> list[tuple[str, str]] | None:
        """Parse all links within a section.

        Args:
            section_title (str|None): Name of the section to pull or, if None is provided, the links between the
                main heading and the first section
        Returns:
            list: List of (title, url) tuples
        Note:
            Use **None** to pull the links from the header section
        Note:
            Returns **None** if section title is not found
        Note:
            Side effect is to also pull the html which can be slow
        Note:
            This is a parsing operation and not part of the standard API
        """
        # Cache the results of parsing the html, so that multiple calls happen much faster
        if not self.html:
            return None
        if not self._soup:
            self._soup = BeautifulSoup(self.html, "html.parser")

        if not section_title:
            return self._parse_section_links(None)

        tmp_soup = BeautifulSoup(section_title, "html.parser")
        tmp_sec_title = tmp_soup.get_text().strip().lower()
        id_tag = None
        for headline in self._headlines():
            if headline.get_text().strip().lower() == tmp_sec_title:
                id_tag = _attr(headline, "id")
                break

        return self._parse_section_links(id_tag) if id_tag is not None else None

    def _headlines(self) -> list[Tag]:
        """Return the elements carrying section titles and ids.

        Supports both the legacy `<h2><span class="mw-headline" id=..>` markup and the MediaWiki 1.43+
        `<div class="mw-heading"><h2 id=..>` markup.
        """
        if not self._soup:
            self._soup = BeautifulSoup(self.html, "html.parser")
        heads = self._soup.find_all("span", class_="mw-headline")
        for wrapper in self._soup.find_all("div", class_="mw-heading"):
            heading = wrapper.find(_HEADINGS)
            if heading is not None and heading.get("id"):
                heads.append(heading)
        return heads

    @staticmethod
    def _is_section_heading(node: Tag) -> bool:
        """Is this sibling node the start of the next section?"""
        if node.name in _HEADINGS:
            return True
        if "mw-heading" in (node.get("class") or []):
            return True
        return node.find("span", {"class": "mw-headline"}) is not None

    # Protected Methods
    def __load(self, redirect: bool = True, preload: bool = False):
        """Load the basic page information."""
        query_params = {
            "prop": "info|pageprops",
            "inprop": "url",
            "ppprop": "disambiguation",
            "redirects": "",
        }
        query_params.update(self.__title_query_param())

        request = self.mediawiki.wiki_request(query_params)

        query = request["query"]
        pageid = list(query["pages"].keys())[0]
        page = query["pages"][pageid]

        # determine result of the request
        # missing is present if the page is missing; invalid if the title can't exist (e.g. contains '[')
        if "missing" in page or "invalid" in page:
            self._raise_page_error()
        # redirects is present in query if page is a redirect
        elif "redirects" in query:
            self._handle_redirect(redirect, preload, query, page)
        # if pageprops is returned, it must be a disambiguation error
        elif "pageprops" in page:
            self._raise_disambiguation_error(page, pageid)
        else:
            self.pageid = pageid
            self.title = page["title"]
            self.url = page["fullurl"]

    def _raise_page_error(self):
        """Raise the correct type of page error."""
        if hasattr(self, "title"):
            raise PageError(title=self.title)
        raise PageError(pageid=self.pageid)

    def _raise_disambiguation_error(self, page: dict, pageid: int):
        """Parse and throw a disambiguation error."""
        html = self._parsed_html(pageid)

        lis = BeautifulSoup(html, "html.parser").find_all("li")
        filtered_lis = [li for li in lis if "tocsection" not in "".join(_classes(li))]
        may_refer_to = [li.a.get_text() for li in filtered_lis if li.a]

        disambiguation = []
        for lis_item in filtered_lis:
            item = lis_item.find_all("a")
            one_disambiguation = {}
            one_disambiguation["description"] = lis_item.text
            title = _attr(item[0], "title") if item else None
            if title is not None:
                one_disambiguation["title"] = title
            else:
                # these are non-linked records so double up the text
                one_disambiguation["title"] = lis_item.text
            disambiguation.append(one_disambiguation)
        raise DisambiguationError(
            getattr(self, "title", page["title"]),
            may_refer_to,
            page["fullurl"],
            disambiguation,
        )

    def _handle_redirect(self, redirect: bool, preload: bool, query: dict, page: dict[str, Any]):
        """Follow the redirect by reloading the page as its target, or raise RedirectError."""
        if not redirect:
            raise RedirectError(getattr(self, "title", page["title"]))

        redirects = query["redirects"][0]

        if "normalized" in query:
            normalized = query["normalized"][0]
            if normalized["from"] != self.title:
                raise MediaWikiException(ODD_ERROR_MESSAGE)
            from_title = normalized["to"]
        else:
            if not getattr(self, "title", None):
                self.title = redirects["from"]
                delattr(self, "pageid")
            from_title = self.title
        if redirects["from"] != from_title:
            raise MediaWikiException(ODD_ERROR_MESSAGE)

        # change the title and reload the whole object (type(self) keeps a subclass's __init__)
        type(self).__init__(
            self,
            self.mediawiki,
            title=redirects["to"],
            redirect=redirect,
            preload=preload,
        )

    def _continued_query(self, query_params: dict[str, Any], key: str = "pages") -> Iterator[dict[Any, Any]]:
        """Yield the results of a query, following its continuation.

        See https://www.mediawiki.org/wiki/API:Query#Continuing_queries
        """
        query_params.update(self.__title_query_param())

        last_cont: dict = {}
        prop = query_params.get("prop")

        while True:
            params = query_params.copy()
            params.update(last_cont)

            request = self.mediawiki.wiki_request(params)

            if "query" not in request:
                break

            pages = request["query"][key]
            if "generator" in query_params:
                yield from pages.values()
            elif isinstance(pages, list):
                yield from [v for x, v in enumerate(pages)]
            else:
                yield from pages[self.pageid].get(prop, [])

            if "continue" not in request or request["continue"] == last_cont:
                break

            last_cont = request["continue"]

    def _parse_section_links(self, id_tag: str | None) -> list[tuple[str, str]]:
        """Given a section id, parse the links in the unordered list."""
        all_links: list[tuple[str, str]] = []

        if not self._soup:
            self._soup = BeautifulSoup(self.html, "html.parser")

        if id_tag is None:
            root = self._soup.find("div", {"class": "mw-parser-output"})
            if root is None or isinstance(root, NavigableString):
                return all_links
            candidates = root.children
        else:
            root = self._soup.find(id=id_tag)
            if root is None or not isinstance(root, Tag) or root.parent is None:
                return all_links
            # legacy: <h2><span id=..>; new: <div class="mw-heading"><h2 id=..>
            anchor = root.parent if root.name == "span" or "mw-heading" in _classes(root.parent) else root
            candidates = anchor.next_siblings

        for node in candidates:
            if not isinstance(node, Tag) or node.get("role", "") == "navigation":
                continue
            classes = _classes(node)
            if "infobox" in classes:
                continue

            # If the classname contains "toc", the element is a table of contents.
            # The comprehension is necessary because there are several possible
            # types of tocs: "toclevel", "toc", ...
            toc_classnames = [cname for cname in classes if "toc" in cname]
            if toc_classnames:
                continue

            if self._is_section_heading(node):
                break
            if node.name == "a":
                all_links.append(self.__parse_link_info(node))
            else:
                all_links.extend(self.__parse_link_info(link) for link in node.find_all("a"))
        return all_links

    def __parse_link_info(self, link: Tag) -> tuple[str, str]:
        """Parse the <a> tag for the link."""
        href = link.get("href", "")
        if isinstance(href, list):
            href = href[0]
        href = "" if href is None else href
        txt = link.string or href
        is_rel = is_relative_url(href)
        if is_rel is True:
            tmp = f"{self.mediawiki.base_url}{href}"
        elif is_rel is None:
            tmp = f"{self.url}{href}"
        else:
            tmp = href
        return txt, tmp

    def _parse_sections(self):
        """Parse sections and TOC."""

        def _list_to_dict(_dict, path, sec):
            tmp = _dict
            for elm in path[:-1]:
                tmp = tmp[elm]
            tmp[sec] = OrderedDict()

        self._sections = []
        section_regexp = r"\n==* .* ==*\n"  # '== {STUFF_NOT_\n} =='
        found_obj = re.findall(section_regexp, self.content or "")

        res = OrderedDict()
        path = []
        last_depth = 0
        for obj in found_obj:
            depth = obj.count("=") / 2  # this gets us to the single side...
            depth -= 2  # now, we can calculate depth

            sec = obj.lstrip("\n= ").rstrip(" =\n")
            if depth == 0:
                last_depth = 0
                path = [sec]
                res[sec] = OrderedDict()
            elif depth > last_depth:
                last_depth = depth
                path.append(sec)
                _list_to_dict(res, path, sec)
            elif depth < last_depth:
                while last_depth > depth:
                    path.pop()
                    last_depth -= 1
                if path:
                    path.pop()
                path.append(sec)
                _list_to_dict(res, path, sec)
                last_depth = depth
            else:
                if path:
                    path.pop()
                path.append(sec)
                _list_to_dict(res, path, sec)
                last_depth = depth
            self._sections.append(sec)

        self._table_of_contents = res

    def __title_query_param(self) -> dict[str, Any]:
        """Return the query parameter that identifies the page: its title, or else its pageid."""
        if getattr(self, "title", None) is not None:
            return {"titles": self.title}
        return {"pageids": self.pageid}

    def __pull_combined_properties(self):
        """Pull the summary, links, categories, coordinates, redirects and references in one query."""
        query_params = {
            "titles": self.title,
            "prop": "extracts|redirects|links|coordinates|categories|extlinks",
            "continue": {},
            # summary
            "explaintext": "",
            "exintro": "",  # full first section for the summary!
            # redirects
            "rdprop": "title",
            "rdlimit": "max",
            # links
            "plnamespace": 0,
            "pllimit": "max",
            # coordinates
            "colimit": "max",
            # categories
            "cllimit": "max",
            "clshow": "!hidden",
            # references
            "ellimit": "max",
        }

        last_cont = {}
        results = {}
        while True:
            params = query_params.copy()
            params.update(last_cont)

            request = self.mediawiki.wiki_request(params)

            if "query" not in request:
                break

            keys = [
                "extracts",
                "redirects",
                "links",
                "coordinates",
                "categories",
                "extlinks",
            ]
            new_cont = request.get("continue")
            request = request["query"]["pages"][self.pageid]
            if not results:
                results = request
            else:
                for key in keys:
                    if key in request and request.get(key) is not None:
                        val = request.get(key)
                        tmp = results.get(key)
                        if isinstance(tmp, (list, tuple)):
                            results[key] = results.get(key, list) + val
            if new_cont is None or new_cont == last_cont:
                break

            last_cont = new_cont

        # redirects
        tmp = [link["title"] for link in results.get("redirects", [])]
        self._redirects = sorted(tmp)

        # summary
        self._summary = results.get("extract")

        # links
        tmp = [link["title"] for link in results.get("links", [])]
        self._links = sorted(tmp)

        # categories
        def _get_cat(val):
            """Parse the category correctly."""
            tmp = val["title"]
            if tmp.startswith(self.mediawiki.config.category_prefix):
                return tmp[len(self.mediawiki.config.category_prefix) + 1 :]
            return tmp

        tmp = [_get_cat(link) for link in results.get("categories", [])]
        self._categories = sorted(tmp)

        # coordinates
        if "coordinates" in results:
            self._coordinates = (
                Decimal(results["coordinates"][0]["lat"]),
                Decimal(results["coordinates"][0]["lon"]),
            )

        # references
        tmp = [link["*"] for link in results.get("extlinks", [])]
        self._references = sorted(tmp)
