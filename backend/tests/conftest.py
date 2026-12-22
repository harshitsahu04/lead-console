import pytest


@pytest.fixture(autouse=True)
def no_real_dns(monkeypatch):
    """Tests use made-up sites, so treat every host as a public one instead of looking it up."""
    monkeypatch.setattr("leaddesk.scraper.scraper.resolve_host", lambda host: ["93.184.216.34"])
