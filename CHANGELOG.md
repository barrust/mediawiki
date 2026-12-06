# MediaWiki Changelog

## Version 0.8.0

### Breaking changes

* Settings moved to a public `Configuration`, available as `MediaWiki.config`
  * `MediaWiki(url, lang, *, config=None, username=None, password=None, **settings)`: every argument after `url` and `lang` is keyword-only, and `settings` are `Configuration` fields
  * Durations are numbers of seconds: `timeout`, `rate_limit` and `cache_ttl`
  * Changes to `wiki.config` apply to the next request; invalid values raise `ValueError` instead of falling back to a default, and misspelled settings raise
  * Changing the user agent, proxies or TLS verification no longer replaces the HTTP session, so you stay logged in; turning rate limiting on or off no longer clears the cache
  * `verify_ssl` is honored even when `REQUESTS_CA_BUNDLE` is set in the environment (it was overridden before)
  * `lang` only fills the `{lang}` placeholder in the URL; a URL without it is used as given
  * Upgrading from 0.7:

    | 0.7 | 0.8 |
    | --- | --- |
    | `wiki.timeout`, `wiki.proxies`, `wiki.use_cache`, `wiki.cache_size`, `wiki.verify_ssl`, `wiki.category_prefix`, `wiki.user_agent`, `wiki.http_auth` | `wiki.config.<same name>` |
    | `rate_limit=True, rate_limit_wait=timedelta(milliseconds=500)`; `wiki.rate_limit`, `wiki.rate_limit_min_wait` | `rate_limit=0.5` (minimum seconds between requests; `None`, the default, for no limit); `wiki.config.rate_limit` |
    | `wiki.refresh_interval` | `wiki.config.cache_ttl` (seconds) |
    | `MediaWiki(cat_prefix=...)` | `MediaWiki(category_prefix=...)` |
    | `wiki.language = "fr"` | `wiki.set_api_url(lang="fr")` (`language` is read-only) |
    | `MediaWiki(url, "en", 15.0)` (positional settings) | `MediaWiki(url, "en", timeout=15.0)` |
    | `from mediawiki.configuraton import ...` (misspelled module) | `from mediawiki import Configuration`, or `mediawiki.configuration` |
* Require Python 3.10 or newer; tested on 3.10 - 3.15

### Security

* The configuration's `repr()` masks `password` and `http_auth` instead of printing them
* The language must be a language code such as `en` or `zh-min-nan`; anything else raises `ValueError` before a request is made. It becomes part of the API host name, so a value such as `evil.example/x?` could send requests, with any HTTP credentials, to another host

### New

* `MediaWikiPage.preview` includes page view counts; [PR #150](https://github.com/barrust/mediawiki/pull/150) Thanks [JBocage](https://github.com/JBocage)
* Add `cache_size` (default 1000): the most cached results kept per method, dropping the least recently used; `None` for no limit. Previously the cache grew without bound
* `available_languages` reads the wiki's language editions from its interwiki map: one request instead of one site per supported language (~575 on Wikipedia), and it works for any MediaWiki site rather than always checking Wikipedia
* Type hints are checked with [ty](https://docs.astral.sh/ty/) in CI, and the remaining type errors are fixed (the package ships `py.typed`)
* The API documentation lists every public method and attribute, including `MediaWiki.config`, and incorrect docstrings are fixed (e.g. `random()`, `allpages()`, `opensearch()`); `HTTPTimeoutError`'s message now points to the `rate_limit` setting

### Fixes

* Fix use with non-Wikimedia sites
  * `page()` with `auto_suggest` now tries the exact title first and only falls back to a search suggestion when no such page exists; the top search hit is often a different page on wikis without CirrusSearch (also used by `geosearch(title=...)` and `categorytree`)
  * `content`, `summary`, `summarize()`, `sections`, `table_of_contents` and `section()` fall back to the parsed HTML when the TextExtracts extension is not installed
  * Clear errors for bot-protection challenges (e.g. Cloudflare), non-JSON responses, HTTP 429 and 5xx, instead of empty responses
  * `verify_ssl=False` and `timeout=None` are no longer ignored when passed to `MediaWiki()`
* `use_cache=False` in the configuration is no longer ignored in favor of the default
* Cached results are keyed on the arguments matched to the method's parameters: `search("x", 5)` and `search("x", results=5)` now share one cache entry, and arguments that only look alike as text (`5` and `"5"`) no longer share one
* `html` and disambiguation details use `action=parse`; the `rvparse` option they used is deprecated in MediaWiki (the HTML is unchanged)
* Support MediaWiki 1.43+ HTML in `parse_section_links()` and `logos`; `parse_section_links(None)` now stops at the first heading
* `section()` ends a section at the next heading line; it used to stop at any `==` in the text, truncating sections that mention comparisons such as `a == b`
* `logos` no longer prefixes a second scheme onto absolute image URLs
* `langlinks` requests up to the maximum per call (was sending `cllimit` instead of `lllimit`)
* `suggest()` returns the search suggestion when there are no search hits
* `prefixsearch(results=None)` no longer raises `TypeError`
* `set_api_url()` starts a fresh session so cookies and login state don't carry over to the new site
* `page(pageid=..., redirect=False)` honors `redirect`; invalid titles raise `PageError`
* `categorytree` only retries network errors and no longer hides other exceptions
* `login()` raises `MediaWikiLoginError` (when `strict`) if no login token can be retrieved
* Printing pages and exceptions no longer fails when stdout can't encode the text
* Fix changing `user_agent` after creation not taking effect (the session kept the old header)

### Development

* Packaging metadata moved from `setup.cfg`/`setup.py` to `pyproject.toml`; building no longer needs the runtime dependencies, and install with `pip install .`
* Use [ruff](https://docs.astral.sh/ruff/) for linting and formatting instead of black and flake8; type hints use the Python 3.10 syntax (`list[str]`, `str | None`) and docstrings are checked against the Google style
* Replace the JSON-mock test harness with tests that replay recorded HTTP traffic using [vcrpy](https://vcrpy.readthedocs.io), against Wikipedia, A Wiki of Ice and Fire, Arch Wiki, Gentoo Wiki and Coppermind

## Version 0.7.5

* Move configuration items to a configuration data class
  * Will allow for the deprication of some top level properties in lieu of changing against the `Configuration` class
* Added HTTPAuthenticator for web server authentication; [PR #141](https://github.com/barrust/mediawiki/pull/141) Thanks [gbenson](https://github.com/gbenson)

## Version 0.7.4

* Add typing support

## Version 0.7.3

* Add `unordered_options` to the `DisambiguationError` to attempt to get options in the order presented on the page; [issue #124](https://github.com/barrust/mediawiki/issues/124)
* Add [verify SSL support](https://requests.readthedocs.io/en/latest/user/advanced/#ssl-cert-verification) by passing info directly to the requests library.

## Version 0.7.2

* Add `page_preview` property to simulate the page preview hover [PR #114](https://github.com/barrust/mediawiki/pull/114)
* Add `available_languages` property [PR #116](https://github.com/barrust/mediawiki/pull/116)

## Version 0.7.1

* Add `page.wikitext` support for pulling the page contents as [wikitext](https://en.wikipedia.org/wiki/Help:Wikitext)
* Add [proxy support](https://requests.readthedocs.io/en/master/user/advanced/#proxies) by passing info directly to the requests library.

## Version 0.7.0

* Remove support for ***python 2.7***!
* Add files to `categorymembers()` pull [PR #100](https://github.com/barrust/mediawiki/pull/100) Thanks [tbm](https://github.com/tbm)
* Better support calls to limit results to the maximum 500 results per query (per API documentation) [PR #99](https://github.com/barrust/mediawiki/pull/99) Thanks [tbm](https://github.com/tbm)

## Version 0.6.7

* ***NOTE:*** Last planned support for **Python 2.7**
* Cache results of `BeautifulSoup` parsing of `page.html` [PR #90](https://github.com/barrust/mediawiki/pull/90) Thanks [ldorigo](https://github.com/ldorigo)
* Add ability to pull links from the header section; Thanks to [ldorigo](https://github.com/ldorigo) for example code!
* Add ability to pull the header section text
* Move to GitHub Actions and CodeCov for testing

## Version 0.6.6

* Fix a bug using `find_all()` on newer versions of BeautifulSoup4

## Version 0.6.5

* Fix for `suggest` [PR #85](https://github.com/barrust/mediawiki/pull/85) Thanks [rubabredwan](https://github.com/rubabredwan)
* `__slots__` usage

## Version 0.6.4

* Add ability to login during initialization [issue #79](https://github.com/barrust/mediawiki/issues/79)

## Version 0.6.3

* Capture timeout exception
* bs4 does not support `hasattr` but uses `*.has_attr()`

## Version 0.6.2

* Add `allpages` functionality [PR #75](https://github.com/barrust/mediawiki/pull/75)
* Add `langlinks` page property [PR #76](https://github.com/barrust/mediawiki/pull/76)

## Version 0.6.1

* Fix DisambiguationError title property [issue #72](https://github.com/barrust/mediawiki/issues/72)
* Change to using [black](https://github.com/ambv/black) formatting

## Version 0.6.0

* Fix for the table of contents for all subsections [issue #64](https://github.com/barrust/mediawiki/issues/64)
* Combined properties into a single set of pulling to reduce the load on the MediaWiki infrastructure [issue #55](https://github.com/barrust/mediawiki/issues/55)

## Version 0.5.1

* Added Table of Contents parsing based on sections: result is an OrderedDict
* Fix issue where some sections are not pulled correctly

## Version 0.5.0

* Add support for logging into the MediaWiki site [issue #59](https://github.com/barrust/mediawiki/issues/59)

## Version 0.4.1

* Default to `https`
* Add `category_prefix` property to properly support categories in non-English
MediaWiki sites [issue #48](https://github.com/barrust/mediawiki/issues/48)
* Add `user_agent` as an initialization parameter and added information to the
documentation about why one should set the user-agent string [issue #50](https://github.com/barrust/mediawiki/issues/50)

### Version 0.4.0

* Add fix to use the `query-continue` parameter to continue to pull category
members [issue #39](https://github.com/barrust/mediawiki/issues/39)
* Better handle large categorymember selections
* Add better handling of exception attributes including adding them to the
documentation
* Correct the pulling of the section titles without additional markup [issue #42](https://github.com/barrust/mediawiki/issues/42)
* Handle memoization of unicode parameters in python 2.7
* ***Change default timeout*** for HTTP requests to 15 seconds

### Version 0.3.16

* Add ability to turn off caching completely
* Fix bug when disambiguation link does not have a title [issue #35](https://github.com/barrust/mediawiki/issues/35)

### Version 0.3.15

* Add parse all links within a section [issue #33](https://github.com/barrust/mediawiki/issues/33)
* Add base url property to mediawiki site

### Version 0.3.14

* Add refresh interval to cached responses (Defaults to not refresh)
[issue #30](https://github.com/barrust/mediawiki/issues/30)
* Fix minor documentation issues

### Version 0.3.13

* Add pulling hatnotes [issue #6](https://github.com/barrust/mediawiki/issues/6)
* Add pulling list of main images or logos [issue #28](https://github.com/barrust/mediawiki/issues/28)

### Version 0.3.12

* Default API URL is now language specific: [PR #26](https://github.com/barrust/mediawiki/pull/26)

### Version 0.3.11

* Re-factor MediaWikiPage into its own file
* Remove setting properties outside of **init**()
* Better Unicode support
* Add CONTRIBUTING.md file

### Version 0.3.10

* Add categorytree support
* Remove adding 'http:' to references if missing

### Version 0.3.9

* Fix infinite loop on continued queries: [issue #15](https://github.com/barrust/mediawiki/issues/15)
* Check by looking at the continue variable over time; if it is the same, exit
* Fix image with no url: [issue #14](https://github.com/barrust/mediawiki/issues/14)

### Version 0.3.8

* Fix empty disambiguation list items

### Version 0.3.7

* Memoize support default parameters
* Add support test for Python 3.6

### Version 0.3.6

* Updated Exception documentation
* Fix badges in Readme file
* Additional test coverage

### Version 0.3.5

* Add documentation to README
  * Quickstart information
  * pip install instructions [pypi - pymediawiki](https://pypi.python.org/pypi/pymediawiki/)
  * Additional testing

### Version 0.3.4

* Update documentation
* Better continuous integration
* Better test data: [issue #4](https://github.com/barrust/mediawiki/issues/4)
* First version on PyPi: [issue #8](https://github.com/barrust/mediawiki/issues/8)

### Version 0.3.3

* Improve testing strategy
* Move tests to json from pickle
* Improve parameter checking for geosearch
* Code standardization
* Pep8
* Pylint
* Single quote strings

### Version 0.3.2

* OpenSearch functionality
* PrefixSearch functionality

### Version 0.3.1

* Page Summary
* Page Sections
* Enforce sorting of page properties

### Pre-Version 0.3.1

* Add MediaWiki class
* Add MediaWikiPage class
* Stubbed out functionality
* Add page properties
