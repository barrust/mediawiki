"""
Shared test helpers: the vcrpy configuration, a TestCase base class that records/replays one cassette per test
class, and small utilities.

Cassettes live in tests/cassettes/<module>/<TestClass>.yaml. The first run of a test class records its HTTP
traffic; later runs replay it, so the suite is deterministic and needs no network.

* VCR_RECORD_MODE=none   replay only; any request missing from a cassette fails (used in CI)
* VCR_RECORD_MODE=once   default: record cassettes that don't exist yet, replay the rest
* To re-record a class (e.g. after adding a test to it), delete its cassette and run the tests again.
"""

import os
import unittest
from pathlib import Path
from typing import Any

import vcr

from mediawiki import MediaWiki

WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
WIKIPEDIA_FR = "https://fr.wikipedia.org/w/api.php"
AWOIAF = "https://awoiaf.westeros.org/api.php"  # A Wiki of Ice and Fire
ARCH = "https://wiki.archlinux.org/api.php"  # no TextExtracts, no CirrusSearch
GENTOO = "https://wiki.gentoo.org/api.php"  # no TextExtracts, no CirrusSearch
COPPERMIND = "https://coppermind.net/w/api.php"  # MediaWiki 1.35, absolute image URLs
MINECRAFT = "https://minecraft.wiki/api.php"  # language editions on their own subdomains
NOT_AN_API = "https://en.wikipedia.org/wiki/Main_Page"  # serves HTML, not the API

USER_AGENT = "pymediawiki-tests/1.0 (https://github.com/barrust/mediawiki)"

CASSETTES = Path(__file__).parent / "cassettes"


# Only these response headers are stored. Servers send back cookies and details about the client (Wikimedia
# echoes the caller's IP address in `x-client-ip`), so everything the library doesn't read is dropped.
KEEP_RESPONSE_HEADERS = {"content-type", "content-encoding", "cf-mitigated", "mediawiki-api-error"}


def scrub_response(response):
    """drop every response header that isn't needed to replay it"""
    for header in list(response["headers"]):
        if header.lower() not in KEEP_RESPONSE_HEADERS:
            del response["headers"][header]
    return response


VCR = vcr.VCR(
    cassette_library_dir=str(CASSETTES),
    path_transformer=vcr.VCR.ensure_suffix(".yaml"),
    record_mode=os.environ.get("VCR_RECORD_MODE", "once"),
    match_on=["method", "scheme", "host", "path", "query"],
    decode_compressed_response=True,
    filter_headers=["Cookie", "Authorization"],
    filter_post_data_parameters=["lgname", "lgpassword", "lgtoken"],
    before_record_response=scrub_response,
)


class VCRTestCase(unittest.TestCase):
    """Record / replay every test in the class against one cassette.

    Requests are matched on method + URL, and a recorded response can be replayed any number of times, so tests
    can create as many `MediaWiki` objects (each fetching the site info) as they like without growing the
    cassette."""

    _cassette_cm: Any = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        module = cls.__module__.rsplit(".", 1)[-1]
        cls._cassette_cm = VCR.use_cassette(f"{module}/{cls.__name__}", allow_playback_repeats=True)
        cls._cassette_cm.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._cassette_cm.__exit__(None, None, None)
        super().tearDownClass()


def site(url: str = WIKIPEDIA, **kwargs) -> MediaWiki:
    """build a MediaWiki instance for the given api url with the test user agent"""
    kwargs.setdefault("user_agent", USER_AGENT)
    return MediaWiki(url=url, **kwargs)


def find_depth(node) -> int:
    """find the depth of a category tree node"""

    def walk(next_node, depth):
        """walk down tree finding depth"""
        if next_node is None or "sub-categories" not in next_node or next_node["sub-categories"] is None:
            return depth
        if not next_node["sub-categories"]:
            return next_node["depth"]
        for key in next_node["sub-categories"]:
            path_depth = walk(next_node["sub-categories"][key], depth)
            if path_depth and path_depth > depth:
                depth = path_depth
        return depth

    return walk(node, 0)


def flatten_toc(toc: dict[str, Any]) -> list[str]:
    """flatten a table of contents into the list of section titles, in order"""
    res: list[str] = []
    for key, val in toc.items():
        res.append(key)
        res.extend(flatten_toc(val))
    return res
