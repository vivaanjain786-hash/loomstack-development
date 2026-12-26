def test_liveness(client):
    response = client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.get_json()["status"] == "alive"


def test_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.get_json()["api"] == "/api/v1"


def test_unknown_route_is_json(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.is_json
