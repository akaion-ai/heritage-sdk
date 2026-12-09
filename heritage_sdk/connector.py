"""Un connettore: legge un sistema e restituisce fatti. Il resto (lotti, ripresa, riprovare) lo fa `run`.

    class IlMio(Connector):
        source = "il-mio-sistema"
        name = "Il mio sistema"

        async def pull(self, cursor):
            for riga in leggi_dopo(cursor):
                yield Work(ref=riga.id, name=riga.lavorazione, date=riga.data)
                yield Checkpoint(riga.modificato)   # «fin qui è tutto uscito»

`Checkpoint` è il punto da cui ripartire. Heritage lo salva insieme al lotto che lo precede: dopo un'interruzione
`pull` riceve l'ultimo checkpoint davvero entrato. Senza checkpoint si riparte ogni volta da capo, e va bene lo
stesso: l'ingresso è idempotente.
"""

import logging
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass

from heritage_sdk.client import MAX_FACTS, Heritage
from heritage_sdk.facts import Fact

log = logging.getLogger("heritage_sdk")


@dataclass
class Checkpoint:
    cursor: str


class ConfigError(Exception):
    pass


def env(name: str, default: str | None = None, source: dict | None = None) -> str:
    v = (os.environ if source is None else source).get(name) or default
    if v is None:
        raise ConfigError(f"manca la variabile {name}")
    return v


class Connector:
    source = ""  # minuscole, cifre e trattini: è il nome con cui Heritage riconosce i fatti di questo connettore
    name = ""

    @classmethod
    def from_env(cls, e: dict | None = None) -> "Connector":
        return cls()

    def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        raise NotImplementedError

    async def close(self) -> None:
        pass


async def run(connector: Connector, heritage: Heritage | None, *, batch: int = 200, read_documents: bool = False,
              dry_run: bool = False) -> dict:
    """Un giro di sincronizzazione. `dry_run`: legge il sistema e conta, senza mandare niente a Heritage."""
    batch = max(1, min(batch, MAX_FACTS))
    total = {"created": 0, "updated": 0, "unchanged": 0, "read": 0}
    buf: list[Fact] = []
    start = None if dry_run or heritage is None else await heritage.cursor(connector.source)

    async def flush(cursor: str | None):
        if dry_run or heritage is None:
            total["read"] += len(buf)
        elif buf or cursor is not None:
            r = await heritage.send(connector.source, buf, cursor=cursor, source_name=connector.name,
                                    read_documents=read_documents)
            for k in ("created", "updated", "unchanged"):
                total[k] += r[k]
            total["read"] += len(buf)
            log.info("%s: %d fatti (%d nuovi, %d aggiornati)", connector.source, len(buf), r["created"], r["updated"])
        buf.clear()

    last = None
    try:
        async for item in connector.pull(start):
            if isinstance(item, Checkpoint):
                last = item.cursor
                if len(buf) >= batch:
                    await flush(last)
                    last = None
            else:
                buf.append(item)
                if len(buf) >= MAX_FACTS:  # nessun checkpoint da un pezzo: il lotto entra comunque, senza cursore
                    await flush(None)
        await flush(last)
    finally:
        await connector.close()
    return total
