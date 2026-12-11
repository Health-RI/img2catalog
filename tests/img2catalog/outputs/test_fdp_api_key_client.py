from unittest.mock import patch

import pytest

from img2catalog.outputs.fdp import FDPApiKeyClient, FDPApiKeyInsecureError, FDPOutput


def test_api_key_client_sends_the_key_as_bearer_token_without_logging_in():
    with patch("fairclient.fdpclient.requests.post") as post:
        client = FDPApiKeyClient("http://fdp.example.com/", "secret")
    post.assert_not_called()
    assert client.base_url == "http://fdp.example.com"
    assert client.get_headers()["Authorization"] == "Bearer secret"


@pytest.mark.parametrize("url", ["http://fdp.example.com", "ftp://fdp.example.com", "fdp.example.com"])
def test_api_key_is_not_sent_over_http(url):
    with patch("img2catalog.outputs.fdp.FDPApiKeyClient") as client, pytest.raises(FDPApiKeyInsecureError):
        FDPOutput({}, url, fdp_api_key="secret")
    client.assert_not_called()


@pytest.mark.parametrize("url", ["https://fdp.example.com", "http://localhost:8082", "http://127.0.0.1:8082"])
def test_api_key_is_sent_over_https_and_to_a_local_fdp(url):
    with patch("img2catalog.outputs.fdp.FDPApiKeyClient") as client:
        FDPOutput({}, url, fdp_api_key="secret")
    client.assert_called_once_with(url, "secret")
