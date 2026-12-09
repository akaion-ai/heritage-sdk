"""HubSpot: le aziende clienti diventano `customer`. Sola lettura.

Legge le aziende in ordine di ultima modifica, a pagine; il cursore è l'ultima modifica sotto la quale è uscito
tutto, quindi un giro interrotto riparte da lì. La ricerca di HubSpot non va oltre 10.000 risultati per domanda: prima
di arrivarci la domanda riparte dal cursore.

Variabili: HUBSPOT_TOKEN (il token di una «private app» con crm.objects.companies.read); facoltativa
HUBSPOT_LIFECYCLE (fase del ciclo di vita da portare: di serie `customer`; `tutte` = tutte le aziende).

Scritto sulla documentazione pubblica dell'API CRM v3 e provato contro un sistema simulato, non ancora contro uno vero.
"""

from collections.abc import AsyncIterator
from datetime import datetime

from heritage_sdk.connector import Checkpoint, Connector, env
from heritage_sdk.connectors._api import Api
from heritage_sdk.facts import Customer, Fact

PAGE = 100
WINDOW = 9_900  # la ricerca di HubSpot si ferma a 10.000 risultati per domanda


def _ms(iso: str) -> str:
    return str(int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000))


class HubSpot(Connector):
    source, name = "hubspot", "HubSpot"

    def __init__(self, api: Api, lifecycle: str = "customer"):
        self.api, self.lifecycle = api, lifecycle

    @classmethod
    def from_env(cls, e: dict | None = None):
        lifecycle = env("HUBSPOT_LIFECYCLE", "customer", e)
        return cls(Api("https://api.hubapi.com", {"Authorization": f"Bearer {env('HUBSPOT_TOKEN', source=e)}"}),
                   "" if lifecycle in ("tutte", "all", "*") else lifecycle)

    async def close(self) -> None:
        await self.api.close()

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        since = last = safe = cursor or ""  # safe: l'ultima modifica sotto la quale è uscito davvero tutto
        after = None
        while True:
            filters = ([{"propertyName": "hs_lastmodifieddate", "operator": "GT", "value": _ms(since)}] if since else []) + \
                      ([{"propertyName": "lifecyclestage", "operator": "EQ", "value": self.lifecycle}] if self.lifecycle else [])
            r = await self.api.post("/crm/v3/objects/companies/search", {
                "filterGroups": [{"filters": filters}] if filters else [],
                "sorts": [{"propertyName": "hs_lastmodifieddate", "direction": "ASCENDING"}],
                "properties": ["name", "industry", "city", "hs_lastmodifieddate"], "limit": PAGE} | ({"after": after} if after else {}))
            for c in r.get("results") or []:
                p = c.get("properties") or {}
                if p.get("name"):
                    yield Customer(ref=f"companies:{c['id']}", name=p["name"], city=p.get("city") or "",
                                   sector=(p.get("industry") or "").replace("_", " ").capitalize())
                ts = p.get("hs_lastmodifieddate") or ""
                if ts > last:
                    safe, last = last, ts
            after = ((r.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                if last:
                    yield Checkpoint(last)
                return
            if safe:
                yield Checkpoint(safe)
            if int(after) >= WINDOW:
                # ponytail: si riparte da `safe`; con più di 9.900 aziende modificate nello stesso millisecondo non
                # avanzerebbe mai. Se mai succede: spezzare la domanda anche per id.
                since, after = safe, None
