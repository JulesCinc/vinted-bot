"""Vinted data-access boundary.

Wraps vinted_scraper's catalog search (api/v2/catalog/items) as a thin,
swappable adapter: `VintedClient.search(gpu_model) -> list[Listing]`. Only
fields confirmed present in a live response are surfaced (see issue #12) —
nothing here assumes a category/catalog_id field exists.

The single-item JSON endpoint and the HTML/OpenGraph fallback are not used
on this path: the catalog search response already carries everything the
rest of the bot needs (price, Condition, title, brand, photo, url, id).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Protocol

from vinted_scraper import VintedScraper
from vinted_scraper.models import VintedItem

_log = logging.getLogger(__name__)

VINTED_BASE_URL = "https://www.vinted.fr"

# --- Request spacing (ADR 0003) ---------------------------------------------
# OBSERVED FACT: Vinted starts returning 403s after roughly 20 requests.
# Source: pyVinted issue #25
# (https://github.com/herissondev/vinted-api-wrapper/issues/25), cited in
# docs/research/vinted-listing-data-access.md (branch research/vinted-data-access).
BLOCK_THRESHOLD_REQUESTS = 20

# OBSERVED FACT (worst case): the same issue reports the ~20 requests happening
# in "4-5 minutes"; we take the lower bound, 4 minutes, as the worst case.
BLOCK_WINDOW_SECONDS = 4 * 60

# ASSUMPTION: aim for half the observed threshold, to leave room for the
# imprecision of a single anecdotal report and for vinted_scraper's own
# cookie-bootstrap request.
SAFETY_MARGIN = 0.5

# DERIVED: 240 s / (20 * 0.5) = 24 s between two consecutive search requests,
# i.e. at most 10 requests per 4-minute window.
MIN_SECONDS_BETWEEN_REQUESTS = BLOCK_WINDOW_SECONDS / (
    BLOCK_THRESHOLD_REQUESTS * SAFETY_MARGIN
)


@dataclass(frozen=True)
class Listing:
    """A single GPU Listing, normalized from a Vinted catalog search result."""

    id: int
    title: Optional[str]
    price: Optional[float]
    total_item_price: Optional[float]
    status: Optional[str]
    brand_title: Optional[str]
    photo_url: Optional[str]
    url: Optional[str]
    is_visible: Optional[bool]


class SearchesVintedItems(Protocol):
    """The slice of vinted_scraper's client interface VintedClient needs."""

    def search(self, params: Optional[dict] = None) -> List[VintedItem]: ...


class VintedClient:
    """Thin adapter over vinted_scraper's catalog search endpoint."""

    def __init__(
        self,
        scraper: Optional[SearchesVintedItems] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._scraper = (
            scraper if scraper is not None else VintedScraper(baseurl=VINTED_BASE_URL)
        )
        self._clock = clock
        self._sleep = sleep
        self._last_request_at: Optional[float] = None

    def search(self, gpu_model: str) -> List[Listing]:
        """Search Vinted's catalog for Listings matching a GPU Model.

        One call per tracked GPU Model per Pass (ADR 0003) — no per-item
        detail calls. Consecutive calls are spaced at least
        MIN_SECONDS_BETWEEN_REQUESTS apart; the first call does not wait.
        """
        self._wait_for_request_slot()
        items = self._scraper.search({"search_text": gpu_model})
        listings = []
        for item in items:
            listing = _to_listing(item)
            if listing is not None:
                listings.append(listing)
        return listings

    def _wait_for_request_slot(self) -> None:
        if self._last_request_at is not None:
            elapsed = self._clock() - self._last_request_at
            remaining = MIN_SECONDS_BETWEEN_REQUESTS - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at = self._clock()


def _to_listing(item: VintedItem) -> Optional[Listing]:
    if item.id is None:
        _log.warning("Skipping Vinted search result with no listing id: %r", item.title)
        return None
    photo_url = item.photos[0].url if item.photos else None
    return Listing(
        id=item.id,
        title=item.title,
        price=item.price,
        total_item_price=item.total_item_price,
        status=item.status,
        brand_title=item.brand_title,
        photo_url=photo_url,
        url=item.url,
        is_visible=item.is_visible,
    )
