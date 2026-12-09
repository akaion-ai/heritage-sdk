"""IT Glue: le procedure scritte, cliente per cliente. Sola lettura, e **mai password né segreti**.

Come lo garantisce: non chiama mai `/passwords`, non chiede mai `include=passwords`, e dai campi delle schede
flessibili toglie tutto quello che ha l'aria di un segreto (`SECRET`). In più, la chiave API va creata in IT Glue con
«Password Access» spento: così il segreto non esce nemmeno se qualcuno cambia questo codice.

Variabili: ITGLUE_API_KEY; ITGLUE_URL (https://api.itglue.com, https://api.eu.itglue.com o https://api.au.itglue.com);
facoltative ITGLUE_ORGS (id delle organizzazioni, separati da virgola; vuoto = tutte) e ITGLUE_FLEXIBLE_TYPES (nomi dei
tipi di scheda flessibile da portare come documenti, es. «Procedure,Applicazioni»; vuoto = nessuno).

Cosa esce: ogni organizzazione è un `customer`; ogni documento non archiviato, con le sue sezioni in testo, è un
`document`. Il cursore tiene da quando (`since`) e l'ultima organizzazione finita: un giro interrotto riparte da lì.
Limite di IT Glue: 3000 richieste in 5 minuti; al 429 si aspetta e si riprova.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from html.parser import HTMLParser

import httpx

from heritage_sdk.connector import Checkpoint, Connector, env
from heritage_sdk.facts import Customer, Document, Fact

SECRET = re.compile(r"pass|pwd|secret|segret|token|chiave|key|pin\b|credential|credenzial|otp|2fa|community", re.I)
PAGE = 100


class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol"}

    def __init__(self):
        super().__init__()
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK:
            self.out.append("\n- " if tag == "li" else "\n")

    def handle_data(self, data):
        self.out.append(data)


def html_text(html: str) -> str:
    p = _Text()
    p.feed(html or "")
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", "".join(p.out))).strip()


def sections_text(sections: list[dict]) -> str:
    out = []
    for s in sections or []:
        a = s.get("attributes", s)
        body = html_text(a.get("content") or a.get("rendered-content") or "")
        if body:
            out.append(("## " + body) if "Heading" in (a.get("resource-type") or "") else body)
    return "\n\n".join(out)


def traits_text(traits: dict) -> str:
    """I campi di una scheda flessibile, senza quelli che hanno l'aria di un segreto."""
    lines = []
    for k, v in (traits or {}).items():
        if SECRET.search(k) or v in (None, "", [], {}):
            continue
        if isinstance(v, dict):  # un campo «tag»: {type, values: [{name…}]}
            if SECRET.search(str(v.get("type", ""))):
                continue
            v = ", ".join(str(x.get("name", "")) for x in v.get("values", []) if isinstance(x, dict))
        lines.append(f"**{k}**: {html_text(str(v))}")
    return "\n\n".join(lines)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class ItGlue(Connector):
    source, name = "itglue", "IT Glue"

    def __init__(self, key: str, url: str = "https://api.itglue.com", orgs: list[str] | None = None,
                 flexible_types: list[str] | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(base_url=url.rstrip("/"), timeout=60, transport=transport,
                                       headers={"x-api-key": key, "Content-Type": "application/vnd.api+json"})
        self.orgs, self.flexible_types = orgs or [], [t.lower() for t in flexible_types or []]

    @classmethod
    def from_env(cls, e: dict | None = None):
        split = lambda v: [x.strip() for x in v.split(",") if x.strip()]  # noqa: E731
        return cls(env("ITGLUE_API_KEY", source=e), env("ITGLUE_URL", "https://api.itglue.com", e),
                   split(env("ITGLUE_ORGS", "", e)), split(env("ITGLUE_FLEXIBLE_TYPES", "", e)))

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict | None = None) -> dict:
        assert "password" not in path and "password" not in json.dumps(params or {}).lower(), "mai le password"
        for attempt in range(6):
            r = await self._http.get(path, params=params)
            if r.status_code != 429:
                r.raise_for_status()
                return r.json()
            await asyncio.sleep(min(60, 5 * 2 ** attempt))
        r.raise_for_status()
        return {}

    async def _pages(self, path: str, params: dict) -> AsyncIterator[dict]:
        n = 1
        while True:
            body = await self._get(path, params | {"page[size]": PAGE, "page[number]": n})
            for row in body.get("data") or []:
                yield row
            if n >= ((body.get("meta") or {}).get("total-pages") or 1):
                return
            n += 1

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        st = json.loads(cursor) if cursor else {}
        since, after = st.get("since") or "", int(st.get("after_org") or 0)
        started = st.get("started") or _now()
        types = {}
        if self.flexible_types:
            async for t in self._pages("/flexible_asset_types", {}):
                if t["attributes"]["name"].lower() in self.flexible_types:
                    types[t["id"]] = t["attributes"]["name"]

        params = {"sort": "id"} | ({"filter[id]": ",".join(self.orgs)} if self.orgs else {})
        async for org in self._pages("/organizations", params):
            oid, a = org["id"], org["attributes"]
            if int(oid) <= after:
                continue
            yield Customer(ref=f"organizations:{oid}", name=a["name"], sector=a.get("organization-type-name") or "")
            # dal più recente: appena si arriva a un documento già visto, per questa organizzazione è finita
            async for d in self._pages(f"/organizations/{oid}/relationships/documents",
                                       {"filter[document_folder_id]": "null", "sort": "-updated_at"}):
                da = d["attributes"]
                if since and (da.get("updated-at") or "") <= since:
                    break
                if da.get("archived"):
                    continue
                full = (await self._get(f"/documents/{d['id']}"))["data"]["attributes"]
                text = sections_text(full.get("sections") or [])
                if text:
                    yield Document(ref=f"documents:{d['id']}", title=da.get("name") or f"Documento {d['id']}", text=text,
                                   folder=a["name"], url=da.get("resource-url") or "", updated_at=da.get("updated-at") or "")
            for tid, tname in types.items():
                async for fa in self._pages("/flexible_assets", {
                        "filter[flexible-asset-type-id]": tid, "filter[organization-id]": oid, "sort": "-updated_at"}):
                    fa_a = fa["attributes"]
                    if since and (fa_a.get("updated-at") or "") <= since:
                        break
                    text = traits_text(fa_a.get("traits") or {})
                    if text and not fa_a.get("archived"):
                        yield Document(ref=f"flexible_assets:{fa['id']}", title=f"{tname}: {fa_a.get('name') or fa['id']}",
                                       text=text, folder=a["name"], url=fa_a.get("resource-url") or "",
                                       updated_at=fa_a.get("updated-at") or "")
            yield Checkpoint(json.dumps({"since": since, "started": started, "after_org": int(oid)}))
        yield Checkpoint(json.dumps({"since": started}))
