from rooms.model_client import ModelClient


def test_railway_public_url_uses_https_to_preserve_api_methods():
    client = ModelClient(base_url="http://recommender-api-production-03dc7e98.up.railway.app", token="test")
    assert client.base_url == "https://recommender-api-production-03dc7e98.up.railway.app"


def test_local_recommender_keeps_http():
    client = ModelClient(base_url="http://127.0.0.1:8000", token="test")
    assert client.base_url == "http://127.0.0.1:8000"
