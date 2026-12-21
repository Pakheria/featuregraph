from pathlib import Path

import pytest
from reading_list import create_app


def test_create_and_list_books(tmp_path: Path):
    database = tmp_path / "books.sqlite3"
    client = create_app(database).test_client()
    response = client.post("/books", json={"title": "  A Reader's Guide  "})
    second = client.post("/books", json={"title": "Local Maps"})

    assert response.status_code == second.status_code == 201
    assert response.get_json() == {"id": 1, "title": "A Reader's Guide"}
    assert second.get_json() == {"id": 2, "title": "Local Maps"}

    fresh_client = create_app(database).test_client()
    assert fresh_client.get("/books").get_json() == [
        response.get_json(),
        second.get_json(),
    ]


@pytest.mark.parametrize("payload", [{}, {"title": "  "}, {"title": 42}, ["Atlas"]])
def test_reject_invalid_title(tmp_path: Path, payload: object):
    client = create_app(tmp_path / "books.sqlite3").test_client()
    response = client.post("/books", json=payload)
    assert response.status_code == 400
    assert client.get("/books").get_json() == []
