"""Check the two CloudFront layouts without contacting AWS."""
from unittest.mock import patch

import pytest

pytest.importorskip("boto3")
from wikikit.site import hosting


def test_static_site_has_no_book_or_search_dependency():
    with patch.object(hosting.boto3, "client"), patch.object(hosting, "domain") as book:
        host = hosting.Host(False, static_domain="example.org")
        book.assert_not_called()
    config = host.config("cert", None, "access")
    assert config["DefaultRootObject"] == "index.html"
    assert config["Aliases"]["Items"] == ["example.org", "www.example.org"]
    assert config["Origins"]["Quantity"] == 1
    assert config["Origins"]["Items"][0]["OriginAccessControlId"] == "access"
    assert config["CacheBehaviors"] == {"Quantity": 0}
    assert config["DefaultCacheBehavior"]["ViewerProtocolPolicy"] == "redirect-to-https"


def test_book_retains_viewer_and_search():
    with patch.object(hosting.boto3, "client"), patch.object(hosting, "domain", return_value="example.org"):
        host = hosting.Host(False)
    config = host.config("cert", "search.example.org", "access")
    assert config["DefaultRootObject"] == "home.html"
    assert [o["Id"] for o in config["Origins"]["Items"]] == ["files", "search"]
    assert config["Origins"]["Items"][1]["DomainName"] == "search.example.org"
    assert config["CacheBehaviors"]["Items"][0]["PathPattern"] == "/search-api/*"
    with pytest.raises(ValueError):
        host.everything(None)
