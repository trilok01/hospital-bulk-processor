import httpx
import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app

CSV = "name,address,phone\nGeneral,1 Main St,555-1\nCity,2 Oak Ave,\nSt Mary,3 Elm Rd,555-3\n"


class FakeUpstream:
    def __init__(self):
        self.next_id = 100
        self.fail_names = set()
        self.flaky_503 = 0
        self.activated = []
        self.deleted = []
        self.created = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        import json
        path = request.url.path
        if request.method == "POST" and path == "/hospitals/":
            if self.flaky_503 > 0:
                self.flaky_503 -= 1
                return httpx.Response(503)
            body = json.loads(request.content)
            if body["name"] in self.fail_names:
                return httpx.Response(422, json={"detail": "bad"})
            self.next_id += 1
            self.created.append(body)
            return httpx.Response(200, json={"id": self.next_id, **body})
        if request.method == "PATCH" and path.endswith("/activate"):
            self.activated.append(path)
            return httpx.Response(200, json={})
        if request.method == "DELETE":
            self.deleted.append(path)
            return httpx.Response(200, json={})
        return httpx.Response(404)


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)
    up = FakeUpstream()
    with TestClient(app) as c:
        app.state.service.client = httpx.AsyncClient(base_url="http://up", transport=httpx.MockTransport(up.handler))
        yield c, up


def post(c, text, **params):
    return c.post("/hospitals/bulk", params=params, files={"file": ("h.csv", text, "text/csv")})


def test_happy_path(ctx):
    c, up = ctx
    r = post(c, CSV)
    assert r.status_code == 200
    d = r.json()
    assert d["total_hospitals"] == 3 and d["processed_hospitals"] == 3 and d["failed_hospitals"] == 0
    assert d["batch_activated"] is True
    assert {h["status"] for h in d["hospitals"]} == {"created_and_activated"}
    assert len(up.activated) == 1 and all(b["creation_batch_id"] == d["batch_id"] for b in up.created)
    assert "phone" not in up.created[1]  # optional phone omitted


def test_partial_failure_blocks_activation_then_resume(ctx):
    c, up = ctx
    up.fail_names = {"City"}
    d = post(c, CSV).json()
    assert d["failed_hospitals"] == 1 and d["processed_hospitals"] == 2
    assert d["batch_activated"] is False and up.activated == []
    up.fail_names = set()
    created_before = len(up.created)
    d2 = c.post(f"/hospitals/bulk/{d['batch_id']}/resume").json()
    assert d2["batch_activated"] is True and d2["failed_hospitals"] == 0
    assert len(up.created) == created_before + 1  # only the failed row was retried
    assert c.post(f"/hospitals/bulk/{d['batch_id']}/resume").status_code == 409


def test_retries_transient_5xx(ctx):
    c, up = ctx
    up.flaky_503 = 2
    assert post(c, CSV).json()["batch_activated"] is True


@pytest.mark.parametrize("text,frag", [
    ("", "empty"),
    ("name,phone\nA,1\n", "address"),
    ("name,address\n,x\nB,\n", "required"),
    ("name,address\n", "no data rows"),
    ("name,address\n" + "\n".join(f"H{i},A{i}" for i in range(21)), "maximum"),
])
def test_validation_errors(ctx, text, frag):
    c, up = ctx
    r = post(c, text)
    assert r.status_code == 422 and frag in str(r.json()).lower()
    assert up.created == []


def test_exactly_20_rows_ok_and_validate_endpoint(ctx):
    c, up = ctx
    text = "name,address\n" + "\n".join(f"H{i},A{i}" for i in range(20))
    r = c.post("/hospitals/bulk/validate", files={"file": ("h.csv", text, "text/csv")})
    assert r.json() == {"valid": True, "total_rows": 20} and up.created == []
    assert post(c, text).json()["processed_hospitals"] == 20


def test_rejects_non_csv(ctx):
    c, _ = ctx
    assert c.post("/hospitals/bulk", files={"file": ("h.txt", CSV, "text/plain")}).status_code == 400


def test_async_mode_and_status(ctx):
    c, _ = ctx
    r = post(c, CSV, async_mode="true")
    assert r.status_code == 202
    s = c.get(f"/hospitals/bulk/{r.json()['batch_id']}").json()
    assert s["progress"]["percent"] == 100.0 and s["batch_activated"] is True
    assert c.get("/hospitals/bulk/nope").status_code == 404


def test_delete(ctx):
    c, up = ctx
    d = post(c, CSV).json()
    assert c.delete(f"/hospitals/bulk/{d['batch_id']}").json()["deleted"] is True
    assert c.get(f"/hospitals/bulk/{d['batch_id']}").status_code == 404
