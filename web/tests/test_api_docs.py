"""/docs, /redoc, /openapi.json and docs/DATA.md."""

from __future__ import annotations

from pathlib import Path

import pytest

from web.api_docs import DOCS_PATHS, ROUTE_DOCS, is_hidden_path
from web.api_models import PUBLIC_TAGS
from web.data_docs import TABLE_DOCS, current_schema, render_data_markdown, schema_doc_problems
from web.security import route_class

DATA_MD = Path(__file__).resolve().parents[2] / "docs" / "DATA.md"
ADMIN_OR_PRIVATE = ("/api/admin/", "/api/tournament/admin", "/api/qr", "/admin/", "/spectator/", "/t/", "/team/")


@pytest.fixture
def spec(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    return response.json()


def operations(spec):
    for path, path_item in spec["paths"].items():
        for method, operation in path_item.items():
            yield method.upper(), path, operation


def test_openapi_has_only_the_admin_key_scheme(spec):
    assert set(spec["components"]["securitySchemes"]) == {"AdminKey"}
    assert spec["components"]["securitySchemes"]["AdminKey"]["scheme"] == "bearer"
    assert [tag["name"] for tag in spec["tags"]] == list(PUBLIC_TAGS)


def test_every_shown_route_has_a_summary_tag_and_description(spec):
    shown = list(operations(spec))
    assert len(shown) >= 25
    for method, path, operation in shown:
        assert operation.get("summary"), (method, path)
        assert operation.get("description"), (method, path)
        assert operation.get("tags") and set(operation["tags"]) <= set(PUBLIC_TAGS), (method, path)
        assert "200" in operation["responses"], (method, path)


def test_no_admin_spectator_or_key_in_url_route_is_in_the_schema(spec):
    for _, path, _ in operations(spec):
        assert not path.startswith(ADMIN_OR_PRIVATE), path
        assert "{key}" not in path, path
    assert "/api/admin/round" not in spec["paths"]


def test_route_docs_name_only_real_routes(spec):
    shown = {(method, path) for method, path, _ in operations(spec)}
    assert set(ROUTE_DOCS) == shown


def test_only_the_file_upload_needs_a_key_and_team_reads_document_team(spec):
    for method, path, operation in operations(spec):
        route_doc = ROUTE_DOCS[(method, path)]
        assert operation["security"] == ([{"AdminKey": []}] if (method, path) == ("POST", "/api/submit") else []), (method, path)
        names = {(parameter["in"], parameter["name"].lower()) for parameter in operation.get("parameters", [])}
        assert ("header", "x-team-key") not in names and ("query", "key") not in names, (method, path)
        assert (("query", "team") in names) == route_doc.takes_team, (method, path)
    assert "410" in spec["paths"]["/api/orders"]["post"]["responses"]


def test_upload_documents_its_refusals_with_examples(spec):
    responses = spec["paths"]["/api/submit"]["post"]["responses"]
    for status in ("403", "422", "429"):
        assert responses[status]["content"]["application/json"]["example"], status
    assert "423" not in responses  # uploads during a live round are queued, not refused
    accepted = responses["200"]["content"]["application/json"]["example"]
    assert accepted["queued_for_round"] == 3 and "unless someone on your team submits again" in accepted["note"]
    upload_fields = spec["components"]["schemas"]["UploadResult"]["properties"]
    assert {"queued_for_round", "note", "team", "uploaded_by"} <= set(upload_fields)
    form = spec["paths"]["/api/submit"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"]
    assert {"team", "name", "bot"} <= set(form)
    assert "Retry-After" in responses["429"]["headers"]
    assert "multipart/form-data" in spec["paths"]["/api/submit"]["post"]["requestBody"]["content"]


def test_response_models_have_field_descriptions(spec):
    schemas = spec["components"]["schemas"]
    for name in ("BotResponse", "SqlResult", "RejectsResponse", "UploadResult", "TeamStateDoc"):
        properties = schemas[name]["properties"]
        assert all(field.get("description") for field in properties.values()), name


def test_data_docs_list_every_public_table_and_column(spec):
    data_tag = next(tag for tag in spec["tags"] if tag["name"] == "Data & SQL")
    for method, path in (("post", "/api/data/sql"), ("get", "/api/data/schema")):
        description = spec["paths"][path][method]["description"]
        for table in current_schema():
            assert f"`{table.name}`" in data_tag["description"]
            assert f"### `{table.name}`" in description
            for column in table.columns:
                assert f"| `{column.name}`" in description, (path, table.name, column.name)


def test_docs_routes_are_rate_limited_per_ip():
    for path in DOCS_PATHS:
        assert route_class(path) == "public"


def test_hidden_paths():
    assert is_hidden_path("/") and is_hidden_path("/t/abc") and is_hidden_path("/api/admin/round")
    assert is_hidden_path("/team/rome") and is_hidden_path("/live")
    assert not is_hidden_path("/api/state") and not is_hidden_path("/bot/AGENTS.md")


def test_every_column_has_a_meaning():
    assert schema_doc_problems(current_schema()) == ()


def test_schema_doc_problems_catches_drift():
    schema = current_schema()
    docs = {**TABLE_DOCS}
    docs.pop("leaderboard")
    assert "table leaderboard has no docs" in schema_doc_problems(schema, docs)


def test_data_md_is_generated_from_the_current_schema():
    assert DATA_MD.read_text("utf-8") == render_data_markdown(current_schema()), (
        "docs/DATA.md is stale: run `python -m web.data_docs > docs/DATA.md`"
    )
