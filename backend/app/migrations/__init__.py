"""Numbered schema migrations, applied in order by `python -m app.migrate`.

Each migration is a module named `NNNN_slug.py` that defines `SQL`, a SurrealQL script.
The runner executes the script and records the migration in one transaction. The token
`__EMBEDDING_DIM__` is replaced with the embedding dimension.

The checksum covers the whole module file, so an applied migration must never be edited:
add a new, higher-numbered migration instead.
"""
import hashlib
import importlib
import re
from dataclasses import dataclass
from pathlib import Path

DIM_TOKEN = "__EMBEDDING_DIM__"
_NAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.py$")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str
    checksum: str

    @property
    def needs_dim(self) -> bool:
        return DIM_TOKEN in self.sql

    def render(self, dim: int | None) -> str:
        if self.needs_dim:
            if not dim:
                raise ValueError(f"migration {self.version} needs the embedding dimension")
            return self.sql.replace(DIM_TOKEN, str(int(dim)))
        return self.sql


def checksum_of(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode()).hexdigest()


def load_migrations() -> list[Migration]:
    """All migrations in this package, sorted by version. Gaps and duplicates are errors."""
    found: list[Migration] = []
    for path in sorted(Path(__file__).parent.glob("[0-9]*.py")):
        match = _NAME_RE.match(path.name)
        if not match:
            raise ValueError(f"bad migration filename {path.name!r}; expected NNNN_slug.py")
        module = importlib.import_module(f"{__name__}.{path.stem}")
        sql = getattr(module, "SQL", None)
        if not isinstance(sql, str) or not sql.strip():
            raise ValueError(f"migration {path.name} defines no SQL")
        found.append(Migration(int(match.group(1)), match.group(2), sql, checksum_of(path.read_text())))
    versions = [m.version for m in found]
    if versions != list(range(1, len(found) + 1)):
        raise ValueError(f"migration versions must be 1..N with no gaps or duplicates, got {versions}")
    return found
