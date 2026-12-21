from contextlib import closing
from pathlib import Path
from sqlite3 import connect

from flask import Blueprint, Flask, current_app, jsonify, request

bp = Blueprint("reading_list", __name__)


# @feature [FLASK-DEMO-STORE] Save a reading-list title in SQLite
# @invariant The stored title is nonempty and keeps the user's spelling.
# @test test_reading_list.py::test_create_and_list_books
def save_book(database: Path, title: str) -> dict[str, int | str]:
    with closing(connect(database)) as connection, connection:
        cursor = connection.execute("INSERT INTO books (title) VALUES (?)", (title,))
        book_id = cursor.lastrowid
    assert book_id is not None
    return {"id": book_id, "title": title}


# @feature [FLASK-DEMO-ADD] Add a book to the example reading list
# @boundary [public]
# @invariant Reject a missing or blank title without writing a book.
# @test test_reading_list.py::test_create_and_list_books
# @test test_reading_list.py::test_reject_invalid_title
@bp.post("/books")
def add_book():
    payload = request.get_json(silent=True)
    title = payload.get("title") if isinstance(payload, dict) else None
    if not isinstance(title, str) or not title.strip():
        return jsonify(error="Enter a book title."), 400
    return jsonify(save_book(current_app.config["DATABASE"], title.strip())), 201


# @feature [FLASK-DEMO-LIST] List books in insertion order
# @boundary [public]
# @test test_reading_list.py::test_create_and_list_books
@bp.get("/books")
def list_books():
    with closing(connect(current_app.config["DATABASE"])) as connection:
        books = connection.execute("SELECT id, title FROM books ORDER BY id").fetchall()
    return jsonify([{"id": book_id, "title": title} for book_id, title in books])


def create_app(database: Path | None = None) -> Flask:
    app = Flask(__name__)
    path = database if database is not None else Path(app.instance_path) / "books.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    app.config["DATABASE"] = path
    with closing(connect(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS books ("
            "id INTEGER PRIMARY KEY, title TEXT NOT NULL)"
        )
    app.register_blueprint(bp)
    return app
