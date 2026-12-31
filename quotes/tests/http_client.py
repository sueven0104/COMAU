"""Exercise business APIs through the same local session as the browser."""

from fastapi.testclient import TestClient

from app.web.local_access import DEMO_USER, DEMO_PASS


def signed_in_client(app):
    client = TestClient(app)
    response = client.post("/api/login", json={"username": DEMO_USER, "password": DEMO_PASS},
                           headers={"X-QuoteIntel": "roadshow"})
    assert response.status_code == 200 and response.json() == {"ok": True}
    return client
