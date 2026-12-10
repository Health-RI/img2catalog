from unittest.mock import patch

from img2catalog.outputs.fdp import FDPApiKeyClient


def test_api_key_client_sends_the_key_as_bearer_token_without_logging_in():
    with patch("fairclient.fdpclient.requests.post") as post:
        client = FDPApiKeyClient("http://fdp.example.com/", "secret")
    post.assert_not_called()
    assert client.base_url == "http://fdp.example.com"
    assert client.get_headers()["Authorization"] == "Bearer secret"
