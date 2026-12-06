import pytest

from database_url import normalize_async_database_url


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "postgresql://postgres:secret@db.example.supabase.co:5432/postgres",
            "postgresql+asyncpg://postgres:secret@db.example.supabase.co:5432/postgres",
        ),
        (
            "postgres://postgres:secret@pooler.example:6543/postgres",
            "postgresql+asyncpg://postgres:secret@pooler.example:6543/postgres",
        ),
        (
            "postgresql+pg8000://postgres:secret@db.example:5432/postgres",
            "postgresql+asyncpg://postgres:secret@db.example:5432/postgres",
        ),
        (
            "postgresql+asyncpg://postgres:secret@db.example:5432/postgres?ssl=require",
            "postgresql+asyncpg://postgres:secret@db.example:5432/postgres?ssl=require",
        ),
        (
            "postgresql://postgres:secret@pooler.example:5432/postgres?ssl=require",
            "postgresql+asyncpg://postgres:secret@pooler.example:5432/postgres?ssl=require",
        ),
    ],
)
def test_normalize_async_database_url_uses_asyncpg(source, expected):
    assert normalize_async_database_url(source) == expected


def test_normalize_async_database_url_preserves_encoded_credentials():
    source = "postgresql://user:p%40ss%3Aword@db.example:5432/postgres"
    assert "p%40ss%3Aword@" in normalize_async_database_url(source)


@pytest.mark.parametrize("source", ["", "not-a-url", "sqlite:///local.db"])
def test_normalize_async_database_url_rejects_invalid_or_non_postgres(source):
    with pytest.raises(ValueError):
        normalize_async_database_url(source)
