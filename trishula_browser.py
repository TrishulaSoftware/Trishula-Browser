"""
Trishula-Browser: Sovereign Browser Automation Engine
Trishula Software — Built on Playwright (Apache-2.0)

Full browser automation with zero LLM API costs.
Handles JS-heavy sites, login walls, infinite scroll,
search result scraping, and data extraction.

No OpenAI. No Anthropic. No per-call charges. Ours.

Usage:
    from trishula_browser import TrishulaBrowser
    with TrishulaBrowser() as browser:
        result = browser.scrape("https://x.com/search?q=github.com+model")
        links  = browser.extract_links(result.html, pattern=r'github\\.com/[\\w.-]+/[\\w.-]+')
"""

import re
import time
import json
import datetime
from dataclasses import dataclass, field
from typing import Optional, Callable
from pathlib import Path


# ── Result Types ───────────────────────────────────────────────────────────────
@dataclass
class BrowseResult:
    url: str
    html: str
    text: str
    title: str
    success: bool
    fetched_at: str = field(default_factory=lambda: datetime.datetime.now().isoformat())
    error: Optional[str] = None

    def find_links(self, pattern: str) -> list[str]:
        """Extract links matching a regex pattern from the page HTML."""
        matches = re.findall(pattern, self.html, re.IGNORECASE)
        return list(set(matches))

    def find_text(self, pattern: str) -> list[str]:
        """Find all regex matches in page text."""
        return re.findall(pattern, self.text, re.IGNORECASE)


@dataclass
class SearchResult:
    query: str
    results: list[str]         # extracted items (links, text, etc.)
    raw_html: str
    pages_scraped: int
    fetched_at: str = field(default_factory=lambda: datetime.datetime.now().isoformat())


# ── Core Engine ───────────────────────────────────────────────────────────────
class TrishulaBrowser:
    """
    Trishula sovereign browser automation engine.
    Pure Playwright — no LLM API costs, no external dependencies.

    Supports:
    - Authenticated sessions (x_auth_state.json compatible)
    - Headless / headed modes
    - Infinite scroll
    - Custom extraction logic
    - Search result scraping
    """

    DEFAULT_STATE = str(Path(__file__).parent.parent / "scratch" / "x_auth_state.json")
    # Fallback state paths
    STATE_PATHS = [
        str(Path.home() / ".gemini" / "antigravity" / "scratch" / "x_auth_state.json"),
    ]

    def __init__(
        self,
        headless: bool = True,
        state_file: Optional[str] = None,
        user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        viewport: dict = None,
        timeout: int = 45000,
    ):
        self.headless    = headless
        self.state_file  = state_file
        self.user_agent  = user_agent
        self.viewport    = viewport or {"width": 1280, "height": 900}
        self.timeout     = timeout
        self._playwright = None
        self._browser    = None
        self._context    = None
        self._page       = None

    # ── Context Manager ───────────────────────────────────────────────────────
    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *args):
        self.stop()

    def start(self):
        from playwright.sync_api import sync_playwright
        self._pw      = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self.headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-setuid-sandbox",
            ]
        )
        ctx_kwargs = dict(
            viewport=self.viewport,
            user_agent=self.user_agent,
        )
        # Load session state if available
        sf = self._resolve_state_file()
        if sf:
            ctx_kwargs["storage_state"] = sf

        self._context = self._browser.new_context(**ctx_kwargs)
        self._page    = self._context.new_page()
        # Mask webdriver fingerprint
        self._page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        return self

    def stop(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    def _resolve_state_file(self) -> Optional[str]:
        if self.state_file and Path(self.state_file).exists():
            return self.state_file
        for p in self.STATE_PATHS:
            if Path(p).exists():
                return p
        return None

    # ── Core: Navigate + Extract ──────────────────────────────────────────────
    def goto(self, url: str, wait_for: Optional[str] = None, wait_ms: int = 3000) -> BrowseResult:
        """Navigate to a URL and return page content."""
        try:
            self._page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
            if wait_for:
                try:
                    self._page.wait_for_selector(wait_for, timeout=10000)
                except:
                    pass
            self._page.wait_for_timeout(wait_ms)
            html  = self._page.content()
            text  = self._page.evaluate("() => document.body.innerText")
            title = self._page.title()
            return BrowseResult(url=url, html=html, text=text, title=title, success=True)
        except Exception as e:
            return BrowseResult(url=url, html="", text="", title="", success=False, error=str(e))

    def scroll_and_collect(
        self,
        url: str,
        selector: str,
        max_scrolls: int = 8,
        scroll_pause_ms: int = 3000,
        wait_for: Optional[str] = None,
        extractor: Optional[Callable] = None,
    ) -> list[str]:
        """
        Navigate to URL, scroll repeatedly, collect text from matching elements.
        extractor: optional callable(element) → str, defaults to inner_text()
        """
        self._page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
        if wait_for:
            try:
                self._page.wait_for_selector(wait_for, timeout=10000)
            except:
                pass
        self._page.wait_for_timeout(3000)

        seen    = set()
        results = []

        for _ in range(max_scrolls):
            elements = self._page.query_selector_all(selector)
            for el in elements:
                try:
                    val = extractor(el) if extractor else el.inner_text()
                    if val and val not in seen:
                        seen.add(val)
                        results.append(val)
                except:
                    pass
            self._page.keyboard.press("End")
            self._page.wait_for_timeout(scroll_pause_ms)

        return results

    def scrape(self, url: str, scrolls: int = 0) -> BrowseResult:
        """Scrape a page, optionally scrolling to load dynamic content."""
        result = self.goto(url)
        if scrolls > 0 and result.success:
            for _ in range(scrolls):
                self._page.keyboard.press("End")
                self._page.wait_for_timeout(2500)
            result.html  = self._page.content()
            result.text  = self._page.evaluate("() => document.body.innerText")
        return result

    def extract_links(self, html: str, pattern: str) -> list[str]:
        """Extract unique links matching a regex from HTML."""
        return list(set(re.findall(pattern, html, re.IGNORECASE)))

    # ── Specialized: X Search ─────────────────────────────────────────────────
    def search_x(self, query: str, max_scrolls: int = 8, extract_pattern: Optional[str] = None) -> SearchResult:
        """
        Search X (Twitter) and collect GitHub repo links.
        Extracts from page innerText (visible text) to catch URLs
        that X truncates in hrefs behind t.co redirects.
        """
        import urllib.request

        encoded = query.replace(" ", "%20")
        url     = f"https://x.com/search?q={encoded}&src=typed_query&f=live"

        self._page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
        try:
            self._page.wait_for_selector('[data-testid="tweetText"]', timeout=12000)
        except:
            pass
        self._page.wait_for_timeout(5000)  # extra wait for tweet rendering

        found   = set()
        # Match github.com/user/repo — allow longer repo names, stop at whitespace/quotes
        gh_pattern = re.compile(
            r'github\.com/([a-zA-Z0-9_.\-]{1,64}/[a-zA-Z0-9_.\-]{1,64})',
            re.IGNORECASE
        )
        # Match t.co shortened links
        tco_pattern = re.compile(r'https?://t\.co/[a-zA-Z0-9]+', re.IGNORECASE)

        tco_to_resolve = set()

        for _ in range(max_scrolls):
            # ── Pass 1: page HTML ─────────────────────────────────────────
            html    = self._page.content()
            for m in gh_pattern.findall(html):
                found.add(f"https://github.com/{m}")

            # ── Pass 2: visible innerText (catches display URLs) ──────────
            try:
                text = self._page.evaluate("() => document.body.innerText")
                for m in gh_pattern.findall(text):
                    found.add(f"https://github.com/{m}")
            except:
                pass

            # ── Pass 3: collect t.co links to resolve later ───────────────
            for tco in tco_pattern.findall(html):
                tco_to_resolve.add(tco)

            self._page.keyboard.press("End")
            self._page.wait_for_timeout(3000)

        # ── Resolve t.co redirects → find hidden GitHub URLs ─────────────
        for tco_url in list(tco_to_resolve)[:30]:  # cap at 30 to avoid slowdown
            try:
                req = urllib.request.Request(
                    tco_url,
                    headers={"User-Agent": self.user_agent}
                )
                # Don't follow — just get the Location header
                import urllib.error
                try:
                    urllib.request.urlopen(req, timeout=4)
                except urllib.error.HTTPError as e:
                    if e.code in (301, 302, 303, 307, 308):
                        loc = e.headers.get("Location", "")
                        for m in gh_pattern.findall(loc):
                            found.add(f"https://github.com/{m}")
                except:
                    pass
            except:
                pass

        return SearchResult(
            query=query,
            results=sorted(found),
            raw_html=self._page.content(),
            pages_scraped=max_scrolls,
        )


    # ── Specialized: GitHub Scan ──────────────────────────────────────────────
    def scan_profile(self, github_url: str) -> dict:
        """Visit a GitHub profile/repo page and extract key metadata."""
        result = self.goto(github_url, wait_ms=3000)
        if not result.success:
            return {"url": github_url, "error": result.error}
        # Extract repo name, description, language, stars from page text
        text = result.text
        return {
            "url":         github_url,
            "title":       result.title,
            "description": text[:500],
            "fetched_at":  result.fetched_at,
        }

    # ── Session Management ────────────────────────────────────────────────────
    def save_session(self, path: str) -> None:
        """Save current browser session state to file."""
        self._context.storage_state(path=path)
        print(f"Session saved → {path}")

    def is_logged_in_to_x(self) -> bool:
        """Check if the current session is authenticated on X."""
        self._page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=30000)
        self._page.wait_for_timeout(3000)
        return "login" not in self._page.url.lower() and "i/flow" not in self._page.url.lower()


# ── CLI ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 3:
        print("Trishula-Browser CLI")
        print("  Scrape:      python trishula_browser.py scrape <url>")
        print("  X search:    python trishula_browser.py x_search <query>")
        sys.exit(0)

    mode = sys.argv[1]
    arg  = " ".join(sys.argv[2:])

    with TrishulaBrowser() as tb:
        if mode == "scrape":
            r = tb.scrape(arg, scrolls=3)
            if r.success:
                print(f"✅  {r.title}")
                print(r.text[:2000])
            else:
                print(f"❌  {r.error}")

        elif mode == "x_search":
            print(f"Searching X: '{arg}'")
            r = tb.search_x(arg, max_scrolls=8)
            print(f"Found {len(r.results)} GitHub repos:\n")
            for i, repo in enumerate(r.results, 1):
                print(f"  {i:>3}. {repo}")
