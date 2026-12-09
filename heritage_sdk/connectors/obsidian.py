"""Il vault Obsidian di una persona: i suoi appunti di lavoro diventano documenti di Heritage, solo quelli che sceglie.

Un vault è una cartella di `.md`, quindi questo è il connettore `cartella` con tre cose in più:

- **di chi è**: `OBSIDIAN_PERSON` dà il nome alla sorgente («Appunti di Mario Rossi») e ogni persona ha la sua, con
  il suo punto di ripresa;
- **cosa esce**: `OBSIDIAN_SHARE` decide. `tag:heritage` (il valore di partenza) manda solo le note con il tag
  `#heritage`, o con `heritage: true` in testa; `cartella:Lavoro` solo quella cartella; `tutto` l'intero vault.
  Il resto non lascia il computer;
- **i collegamenti**: `[[Forno 2]]` diventa testo, e in fondo alla nota resta l'elenco di ciò a cui è collegata.

La cartella `Heritage/` del vault è quella dove `heritage-sdk vault` scrive le schede confermate: non si rimanda indietro.

Variabili: OBSIDIAN_VAULT, OBSIDIAN_PERSON; facoltativa OBSIDIAN_SHARE.
"""

import re
from pathlib import Path

from heritage_sdk.connector import ConfigError, env
from heritage_sdk.connectors.folder import Folder
from heritage_sdk.facts import Document

EXPORT = "Heritage"
_LINK = re.compile(r"!?\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]")
_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


class Obsidian(Folder):
    source, name = "obsidian", "Vault Obsidian"

    def __init__(self, path: str | Path, person: str, share: str = "tag:heritage"):
        super().__init__(path, f"Appunti di {person}")
        if not _slug(person):
            raise ConfigError("OBSIDIAN_PERSON: serve il nome di chi tiene il vault")
        self.source = f"obsidian-{_slug(person)}"[:40].rstrip("-")
        self.kind, _, self.arg = share.partition(":")
        if self.kind not in ("tag", "cartella", "tutto") or (self.kind != "tutto" and not self.arg):
            raise ConfigError("OBSIDIAN_SHARE: tag:<nome>, cartella:<nome> oppure tutto")

    @classmethod
    def from_env(cls, e: dict | None = None):
        return cls(env("OBSIDIAN_VAULT", source=e), env("OBSIDIAN_PERSON", source=e), env("OBSIDIAN_SHARE", "tag:heritage", e))

    def _shared(self, d: Document) -> bool:
        if d.ref.split("/")[0] == EXPORT:
            return False
        if self.kind == "tutto":
            return True
        if self.kind == "cartella":
            return d.ref.startswith(self.arg.strip("/") + "/")
        front = (_FRONT.match(d.text) or [None, ""])[1]
        tag = re.escape(self.arg)
        return bool(re.search(rf"(?<![\w/])#{tag}(?![\w/-])", d.text) or re.search(rf"^{tag}:\s*true\s*$", front, re.M | re.I)
                    or re.search(rf"^tags:.*\b{tag}\b", front, re.M | re.I) or re.search(rf"^\s*-\s*{tag}\s*$", front, re.M | re.I))

    async def pull(self, cursor: str | None):
        async for item in super().pull(cursor):
            if isinstance(item, Document):
                if not self._shared(item):
                    continue
                links = sorted({m.group(1).strip() for m in _LINK.finditer(item.text)})
                item.text = _LINK.sub(lambda m: (m.group(2) or m.group(1)).strip(), _FRONT.sub("", item.text)).strip()
                if links:
                    item.text += "\n\nCollegato a: " + ", ".join(links)
            yield item
