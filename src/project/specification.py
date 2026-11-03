"""Cache identity checks for reports that read a replication cache."""


def validate_cache_identity(meta: dict, *, expected_format: int, options=None) -> None:
    """A report must read the cache schema and explicit settings it supports."""
    expected = {"format": expected_format, **(options or {})}
    bad = {key: (meta.get(key), value) for key, value in expected.items()
           if meta.get(key) != value}
    if bad:
        raise ValueError(f"Incompatible report cache: {bad}")
