"""The evidence router serves committed evaluation reports unchanged."""

import json

from fastapi.testclient import TestClient

from backend.api.routes.evidence import EVALUATION_DIR, REPORTS
from backend.app import app


def test_lists_every_report_with_how_to_regenerate_it():
    with TestClient(app) as client:
        body = client.get("/api/v1/evidence").json()
    assert {r["name"] for r in body["reports"]} == set(REPORTS)
    for report in body["reports"]:
        assert report["available"] == (EVALUATION_DIR / f"{report['name']}.json").is_file()
        assert report["regenerate"]


def test_serves_the_committed_report_verbatim():
    with TestClient(app) as client:
        for name in REPORTS:
            path = EVALUATION_DIR / f"{name}.json"
            response = client.get(f"/api/v1/evidence/{name}")
            if not path.is_file():
                assert response.status_code == 404
                continue
            assert response.status_code == 200
            assert response.json()["report"] == json.loads(path.read_text(encoding="utf-8"))


def test_unknown_report_is_404_and_paths_are_not_followed():
    with TestClient(app) as client:
        assert client.get("/api/v1/evidence/secrets").status_code == 404
        assert client.get("/api/v1/evidence/..%2F..%2F.env").status_code == 404
