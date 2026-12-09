"""Le misure dell'azienda da un file CSV: fatturato, clienti acquisiti, appuntamenti… quello che il gestionale o un
cruscotto sa esportare. Ogni riga è un numero in un periodo; Heritage ne tiene la serie nel tempo.

Colonne (separate da `,` o `;`): `nome`, `periodo` (AAAA, AAAA-MM o AAAA-MM-GG), `valore`, facoltativa `unita`.
Il file si rilegge intero a ogni giro: una riga uguale non cambia niente, una corretta aggiorna il suo periodo.

Variabili: METRICS_CSV; facoltativa METRICS_NAME (come chiamare la sorgente in Heritage).
"""

import csv
from collections.abc import AsyncIterator
from pathlib import Path

from heritage_sdk.connector import Checkpoint, ConfigError, Connector, env
from heritage_sdk.facts import Fact, Metric


class Metrics(Connector):
    source, name = "misure", "Misure dell'azienda"

    def __init__(self, path: str | Path, name: str = ""):
        self.path, self.name = Path(path), name or self.name
        if not self.path.is_file():
            raise FileNotFoundError(f"il file non c'è: {self.path}")

    @classmethod
    def from_env(cls, e: dict | None = None):
        return cls(env("METRICS_CSV", source=e), env("METRICS_NAME", "", e))

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        text = self.path.read_text(encoding="utf-8-sig")
        rows = csv.DictReader(text.splitlines(), delimiter=";" if text.split("\n", 1)[0].count(";") else ",")
        for n, row in enumerate(rows, start=2):
            r = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            try:
                value = float(r["valore"].replace(".", "").replace(",", ".") if "," in r["valore"] else r["valore"])
                yield Metric(ref=f"{r['nome']}:{r['periodo']}", name=r["nome"], period=r["periodo"], value=value,
                             unit=r.get("unita", ""))
            except (KeyError, ValueError) as e:
                raise ConfigError(f"{self.path.name}, riga {n}: servono nome, periodo e valore ({e})") from e
        yield Checkpoint(str(self.path.stat().st_mtime))
