"""Database URL normalization for the asynchronous SQLAlchemy backend."""
from sqlalchemy.engine import make_url


def normalize_async_database_url(value: str) -> str:
    """Return a PostgreSQL URL using SQLAlchemy's asyncpg dialect."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("SUPABASE_DB_URL must be a non-empty PostgreSQL URL")
    try:
        url = make_url(value.strip())
    except Exception as exc:
        raise ValueError("SUPABASE_DB_URL is not a valid database URL") from exc
    if url.get_backend_name() not in {"postgresql", "postgres"}:
        raise ValueError("SUPABASE_DB_URL must use PostgreSQL")
    return url.set(drivername="postgresql+asyncpg").render_as_string(
        hide_password=False
    )
