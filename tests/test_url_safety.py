"""Tests for tools/url_safety.py — block dark, allow normal."""
from tools.url_safety import filter_urls, is_career_site, is_safe


class TestIsSafe:
    def test_https_ok(self):
        assert is_safe("https://example.com")
        assert is_safe("https://example.com/path?q=1")

    def test_http_ok(self):
        assert is_safe("http://localhost:8080")

    def test_blocks_onion(self):
        assert not is_safe("http://example.onion/x")
        assert not is_safe("https://abcdef.onion")

    def test_blocks_dark_patterns(self):
        for u in [
            "https://thepiratebay.org/torrent/123",
            "https://x.com/some-warez-download",
            "https://leakedmodels.com/x",
            "https://example.com/xxx/video",
            "https://example.com/carding-tutorial",
        ]:
            assert not is_safe(u), u

    def test_blocks_non_http(self):
        for u in ["file:///etc/passwd", "javascript:alert(1)", "ftp://x.com"]:
            assert not is_safe(u), u

    def test_blocks_empty(self):
        assert not is_safe("")
        assert not is_safe(None)

    def test_blocks_no_host(self):
        assert not is_safe("https://")
        assert not is_safe("http:///path")


class TestIsCareerSite:
    def test_linkedin(self):
        assert is_career_site("https://www.linkedin.com/jobs/view/123")

    def test_indeed(self):
        assert is_career_site("https://www.indeed.com/viewjob?jk=abc")

    def test_greenhouse(self):
        assert is_career_site("https://boards.greenhouse.io/company/jobs/456")

    def test_lever(self):
        assert is_career_site("https://jobs.lever.co/example/abc-def")

    def test_random_site_not_career(self):
        assert not is_career_site("https://blog.example.com")
        assert not is_career_site("https://en.wikipedia.org/wiki/X")


class TestFilterURLs:
    def test_keeps_safe_drops_unsafe(self):
        urls = [
            "https://good.com",
            "https://bad.onion/x",
            "javascript:alert(1)",
            "https://another-good.com",
        ]
        assert filter_urls(urls) == ["https://good.com", "https://another-good.com"]

    def test_empty_input(self):
        assert filter_urls([]) == []
