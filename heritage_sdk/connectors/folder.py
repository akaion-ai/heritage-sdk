"""Una cartella di documenti (.md, .txt): il connettore più semplice che si possa scrivere, e quello di prova dell'SDK.

Ogni file è un `document`; `ref` è il percorso relativo, quindi un file rinominato è un documento nuovo. Il cursore è la
modifica più recente vista: al giro dopo escono solo i file toccati da allora.

Variabili: FOLDER_PATH; facoltativa FOLDER_NAME (come chiamarla in Heritage).
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

from heritage_sdk.connector import Checkpoint, Connector, env
from heritage_sdk.facts import Document, Fact

SUFFIXES = {".md", ".markdown", ".txt"}


class Folder(Connector):
    source, name = "cartella", "Cartella di documenti"

    def __init__(self, path: str | Path, name: str = ""):
        self.path = Path(path)
        self.name = name or self.name
        if not self.path.is_dir():
            raise FileNotFoundError(f"la cartella non c'è: {self.path}")

    @classmethod
    def from_env(cls, e: dict | None = None):
        return cls(env("FOLDER_PATH", source=e), env("FOLDER_NAME", "", e))

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        since = float(cursor or 0)
        newest = since
        files = sorted((f for f in self.path.rglob("*") if f.is_file() and f.suffix.lower() in SUFFIXES
                        and not any(p.startswith(".") for p in f.relative_to(self.path).parts)),
                       key=lambda f: f.stat().st_mtime)
        for f in files:
            mtime = f.stat().st_mtime
            if mtime <= since:
                continue
            text = f.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                rel = f.relative_to(self.path)
                title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("# ")), f.stem)
                yield Document(ref=rel.as_posix(), title=title, text=text, folder=rel.parent.as_posix().strip("."),
                               updated_at=datetime.fromtimestamp(mtime, UTC).isoformat())
            newest = max(newest, mtime)
            yield Checkpoint(repr(newest))  # in ordine di modifica: ogni file è un punto da cui ripartire
