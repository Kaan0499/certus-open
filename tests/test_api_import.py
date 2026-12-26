"""GAEB import surface tests (``POST /api/v1/tenders/import``).

Mirrors the upload-route test discipline (tests/test_api_surface.py,
test_api_security.py, test_concurrent_upload_race.py): auth gate, tenant
scoping, content-SHA dedup 409, size cap 413, typed 400 rejections, and the
GAEB happy paths (X31, DA-XML, GAEB 2000, GAEB 90) through the REAL
DB-backed pipeline. Fixtures are small synthetic inline documents, shared
with the parser tests (tests/test_parser_gaeb_adapter.py).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from spec.contracts.packaging import Trade
from tests.test_parser_gaeb_adapter import GAEB_DA_XML, GAEB_X31
from tests.test_t10_orchestrator import ONLV

TOKEN = "test-secret-token"

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "source": "uploaded_list",
    "email": "angebote@belgor-bau.example.com",
    "trades": [t.value for t in Trade],
}

# GAEB 2000 phase file (P83, ``#begin[GAEB]`` blocks, ANSI).
GAEB_2000 = (
    "#begin[GAEB]\n"
    "#begin[PrjInfo]\n"
    "[Name]GAEB 2000 Testprojekt[end]\n"
    "[Wae]EUR[end]\n"
    "#end[PrjInfo]\n"
    "#begin[Vergabe]\n"
    "[DP]83[end]\n"
    "#begin[AG]\n"
    "#begin[Adresse]\n"
    "[Name1]Test Auftraggeber[end]\n"
    "#end[Adresse]\n"
    "#end[AG]\n"
    "#begin[LV]\n"
    "#begin[LVInfo]\n"
    "#end[LVInfo]\n"
    "#begin[LVBereich]\n"
    "[OZ]01[end]\n"
    "[BezTx]Erdarbeiten[end]\n"
    "#begin[LVBereich]\n"
    "[OZ]0101[end]\n"
    "[BezTx]Aushub[end]\n"
    "#begin[Position]\n"
    "[OZ]01010001[end]\n"
    "[Menge]10,500[end]\n"
    "[ME]m3[end]\n"
    "#begin[Beschreibung]\n"
    "[Kurztext]Grab aushuben[end]\n"
    "#end[Beschreibung]\n"
    "#end[Position]\n"
    "#end[LVBereich]\n"
    "#end[LVBereich]\n"
    "#end[LV]\n"
    "#end[Vergabe]\n"
    "#end[GAEB]\n"
)


def _gaeb_90() -> str:
    """GAEB 90 fixed-format line records (2-char type + 6-digit sequence)."""
    title = "01" + "Testprojekt GAEB90".ljust(30) + "000001"
    # 21-record: OZ (cols 3-10), flag region (12), spacer, 11-digit
    # implied-3dp quantity ("00000010500" = 10.500), unit, sequence no.
    item = "21" + "0101".ljust(8) + " " * 12 + " " + "00000010500" + "m3" + "000002"
    kurztext = "25" + "Grab aushuben".ljust(20) + "000003"
    return f"{title}\n{item}\n{kurztext}\n"


def _import_file(client: TestClient, *, filename: str, content: bytes, headers=None):
    return client.post(
        "/api/v1/tenders/import",
        files={"file": (filename, content, "application/octet-stream")},
        headers=headers,
    )


class TestImportHappyPath:
    def test_x31_gaeb_import_returns_upload_contract(self, make_app):
        client = make_app()
        resp = _import_file(client, filename="ausschreibung.x31", content=GAEB_X31.encode("utf-8"))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["tender_id"] == body["pipeline_id"]
        assert body["stage"] == "ingested"
        assert body["title"] == "Testprojekt GAEB"
        assert body["auftraggeber"] == "Test AG"
        assert body["position_count"] == 3
        assert body["price_status"] == "unpriced"
        assert body["onlv_version"] == "GAEB-X31"
        assert body["source_document_id"]

    def test_da_xml_import(self, make_app):
        client = make_app()
        resp = _import_file(client, filename="da86.xml", content=GAEB_DA_XML.encode("utf-8"))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["position_count"] == 2
        assert body["onlv_version"] == "GAEB-DA86-3.2"
        assert body["title"] == "DA Testprojekt"

    def test_x86_gaeb_da_xml_extension_is_accepted(self, make_app):
        """The committed demo LV ships as ``.x86`` (GAEB DA-XML DA86)."""
        client = make_app()
        resp = _import_file(
            client,
            filename="musterbau-demo-lv.x86",
            content=GAEB_DA_XML.encode("utf-8"),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["position_count"] == 2
        assert body["onlv_version"] == "GAEB-DA86-3.2"
        assert body["title"] == "DA Testprojekt"

    def test_gaeb_2000_phase_file_import(self, make_app):
        client = make_app()
        resp = _import_file(
            client,
            filename="phase.gaeb",
            content=GAEB_2000.encode("latin-1"),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["title"] == "GAEB 2000 Testprojekt"
        assert body["auftraggeber"] == "Test Auftraggeber"
        assert body["position_count"] == 1
        assert body["onlv_version"] == "GAEB-2000-P83"

    def test_gaeb_90_phase_file_import(self, make_app):
        client = make_app()
        resp = _import_file(
            client,
            filename="phase.d83",
            content=_gaeb_90().encode("latin-1"),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["title"] == "Testprojekt GAEB90"
        assert body["position_count"] == 1
        assert body["onlv_version"] == "GAEB-90-D83"

    def test_onlv_import_still_lands_in_same_pipeline_state(self, make_app):
        client = make_app()
        with open(ONLV, "rb") as fh:
            resp = _import_file(client, filename="multi_level.onlv", content=fh.read())
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["stage"] == "ingested"
        assert body["position_count"] == 6

    def test_imported_pipeline_is_runnable_through_the_standard_surface(self, make_app):
        """The SAME pipeline state: an imported tender drives T02..T04 unchanged."""
        client = make_app()
        pipe_id = _import_file(
            client, filename="ausschreibung.x31", content=GAEB_X31.encode("utf-8")
        ).json()["pipeline_id"]
        resp = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": [SUPPLIER], "replies": []},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["stage"] == "dispatched"


class TestImportGuards:
    def test_duplicate_import_is_409(self, make_app):
        client = make_app()
        content = GAEB_X31.encode("utf-8")
        first = _import_file(client, filename="a.x31", content=content)
        assert first.status_code == 200, first.text
        second = _import_file(client, filename="b.xml", content=content)
        assert second.status_code == 409, second.text
        assert "bereits hochgeladen" in second.json()["detail"]

    def test_oversize_is_413(self, make_app, monkeypatch):
        monkeypatch.setenv("CERTUS_MAX_UPLOAD_BYTES", str(2 * 1024 * 1024))
        client = make_app()
        resp = _import_file(client, filename="big.onlv", content=b"x" * (3 * 1024 * 1024))
        assert resp.status_code == 413

    def test_disallowed_extension_is_400(self, make_app):
        client = make_app()
        resp = _import_file(client, filename="evil.exe", content=b"MZ\x90\x00")
        assert resp.status_code == 400
        assert "not allowed" in resp.json()["detail"]

    def test_txt_extension_is_still_400(self, make_app):
        client = make_app()
        resp = _import_file(client, filename="angebot.txt", content=GAEB_DA_XML.encode("utf-8"))
        assert resp.status_code == 400
        assert "not allowed" in resp.json()["detail"]

    def test_zip_bytes_are_rejected(self, make_app):
        client = make_app()
        zip_bytes = b"PK\x03\x04\x14\x00\x00\x00\x00\x00" + b"\x00" * 40
        resp = _import_file(client, filename="bundle.gaeb", content=zip_bytes)
        assert resp.status_code == 400

    def test_invalid_xml_is_typed_400(self, make_app):
        client = make_app()
        resp = _import_file(client, filename="tender.xml", content=b"<foo/>")
        assert resp.status_code == 400
        assert "not a valid .ONLV or GAEB document" in resp.json()["detail"]

    def test_broken_gaeb_is_typed_400(self, make_app):
        client = make_app()
        resp = _import_file(
            client,
            filename="tender.xml",
            content=b'<GAEB><GAEBInfo Version="X31"/></GAEB>',
        )
        assert resp.status_code == 400

    def test_garbage_non_xml_is_magic_rejected_400(self, make_app):
        client = make_app()
        resp = _import_file(client, filename="tender.d86", content=b"that is not a tender")
        assert resp.status_code == 400

    def test_path_traversal_filename_is_400(self, make_app):
        client = make_app()
        resp = _import_file(
            client, filename="../../etc/passwd.onlv", content=GAEB_X31.encode("utf-8")
        )
        assert resp.status_code == 400

    def test_missing_file_is_400(self, make_app):
        client = make_app()
        resp = client.post("/api/v1/tenders/import")
        assert resp.status_code in {400, 422}


class TestImportAuthAndTenancy:
    def test_401_without_token_when_token_mode_on(self, make_app, monkeypatch):
        monkeypatch.setenv("CERTUS_AUTH_TOKEN", TOKEN)
        client = make_app()
        resp = _import_file(client, filename="a.x31", content=GAEB_X31.encode("utf-8"))
        assert resp.status_code == 401

    def test_200_with_bearer_token(self, make_app, monkeypatch):
        monkeypatch.setenv("CERTUS_AUTH_TOKEN", TOKEN)
        client = make_app()
        headers = {"Authorization": f"Bearer {TOKEN}"}
        resp = _import_file(
            client,
            filename="a.x31",
            content=GAEB_X31.encode("utf-8"),
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

    def test_import_is_tenant_scoped(self, make_app):
        """Same content in another org is NOT a duplicate; cross-org reads 404."""
        client = make_app()
        org_a, org_b = (
            "11111111-1111-1111-1111-111111111111",
            ("22222222-2222-2222-2222-222222222222"),
        )
        content = GAEB_X31.encode("utf-8")
        first = _import_file(
            client, filename="a.x31", content=content, headers={"X-Tenant-Id": org_a}
        )
        assert first.status_code == 200, first.text
        pipe_a = first.json()["pipeline_id"]
        other_org_same_content = _import_file(
            client, filename="a.x31", content=content, headers={"X-Tenant-Id": org_b}
        )
        assert other_org_same_content.status_code == 200, other_org_same_content.text
        assert (
            client.get(
                f"/api/v1/pipelines/{pipe_a}/status", headers={"X-Tenant-Id": org_a}
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/pipelines/{pipe_a}/status", headers={"X-Tenant-Id": org_b}
            ).status_code
            == 404
        )
