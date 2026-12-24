from fastapi.testclient import TestClient

from app.main import app


def test_dashboard_and_local_assets():
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        assert 'lang="es"' in page.text
        assert "Hora de recepción" in page.text
        assert "Contacto con el dispositivo" in page.text
        assert 'id="latest-reception"' in page.text
        for field in ('id="start"', 'id="end"', 'id="download-history"', 'id="download-events"'):
            assert field in page.text
        assert 'id="alarms"' in page.text
        for asset in ("panel.css", "panel.js"):
            assert client.get(f"/static/{asset}").status_code == 200
