"""Odoo, gestionale e CRM. Sola lettura.

Parla JSON-RPC (`/jsonrpc`, servizi `common` e `object`), che funziona da Odoo 14 a 21. Odoo lo toglie con la 22
(autunno 2028; Odoo Online 21.1, inverno 2027) a favore di `/json/2/<model>/<method>`: va aggiunto prima di allora.
Al posto della password si usa una chiave API dell'utente (Preferenze › Sicurezza dell'account).

Variabili: ODOO_URL, ODOO_DB, ODOO_USER, ODOO_API_KEY.

Provato il 9 dicembre 2026 contro un Odoo 18.0 vero (Produzione, Dipendenti, Fogli ore, CRM, Contabilità) con dati
creati dalla sua API. Non ancora contro l'Odoo di un cliente, con i suoi moduli e i suoi permessi.

Ogni modello si legge a pagine in ordine di id, fra le righe modificate dopo l'ultimo giro (`write_date`). Il cursore
tiene, per modello, da quando (`since`), l'ultimo id uscito e la modifica più recente vista: un giro interrotto riparte
dall'id dove era rimasto. Odoo restituisce `write_date` al secondo: a ogni giro le righe dell'ultimo secondo visto
tornano fuori un'altra volta, e Heritage le riconosce come già entrate. Un modello o un campo che in quella installazione non c'è (modulo non installato) si salta.
"""

import json
from collections.abc import AsyncIterator, Callable
from datetime import date

import httpx

from heritage_sdk.connector import Checkpoint, Connector, env
from heritage_sdk.facts import Customer, Fact, Person, Work

PAGE = 200


class OdooError(Exception):
    pass


def label(v) -> str:
    """Un campo many2one arriva come [id, "nome"], oppure False."""
    return v[1] if isinstance(v, list) and len(v) > 1 else ""


class Odoo:
    def __init__(self, url: str, db: str, user: str, key: str, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(base_url=url.rstrip("/"), timeout=60, transport=transport)
        self._db, self._user, self._key, self._uid = db, user, key, None

    async def _rpc(self, service: str, method: str, *args):
        r = await self._http.post("/jsonrpc", json={
            "jsonrpc": "2.0", "method": "call", "id": 1, "params": {"service": service, "method": method, "args": list(args)}})
        r.raise_for_status()
        body = r.json()
        if body.get("error"):
            e = body["error"]
            raise OdooError((e.get("data") or {}).get("message") or e.get("message") or str(e))
        return body.get("result")

    async def call(self, model: str, method: str, args: list, kwargs: dict | None = None):
        if self._uid is None:
            self._uid = await self._rpc("common", "authenticate", self._db, self._user, self._key, {})
            if not self._uid:
                raise OdooError("accesso a Odoo rifiutato: controlla database, utente e chiave API")
        return await self._rpc("object", "execute_kw", self._db, self._uid, self._key, model, method, args, kwargs or {})

    async def fields(self, model: str) -> set[str]:
        """I campi che quel modello ha davvero qui; vuoto se il modello non c'è (modulo non installato)."""
        try:
            return set(await self.call(model, "fields_get", [], {"attributes": ["type"]}))
        except OdooError:
            return set()

    async def close(self) -> None:
        await self._http.aclose()


class _OdooConnector(Connector):
    # (modello, dominio, campi desiderati, campi senza i quali si salta, riga → fatto o None)
    models: list[tuple[str, list, list[str], list[str], Callable[[dict], Fact | None]]] = []

    def __init__(self, odoo: Odoo):
        self.odoo = odoo

    @classmethod
    def from_env(cls, e: dict | None = None):
        return cls(Odoo(env("ODOO_URL", source=e), env("ODOO_DB", source=e), env("ODOO_USER", source=e),
                        env("ODOO_API_KEY", source=e)))

    async def close(self) -> None:
        await self.odoo.close()

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        state: dict = json.loads(cursor) if cursor else {}
        for model, domain, wanted, required, to_fact in self.models:
            have = await self.odoo.fields(model)
            if not have or not set(required) <= have:
                continue
            fields = [f for f in wanted if f in have] + ["write_date"]
            domain = [d for d in domain if not isinstance(d, (list, tuple)) or d[0] in have]
            st = state.get(model) or {}
            since, last_id, seen = st.get("since"), st.get("id", 0), st.get("seen") or st.get("since")
            while True:
                dom = domain + [["id", ">", last_id]] + ([["write_date", ">", since]] if since else [])
                rows = await self.odoo.call(model, "search_read", [dom], {"fields": fields, "order": "id asc", "limit": PAGE})
                for r in rows:
                    f = to_fact(r)
                    if f:
                        yield f
                    seen = max(seen or "", r.get("write_date") or "")
                if len(rows) < PAGE:
                    break
                last_id = rows[-1]["id"]
                state[model] = {"since": since, "id": last_id, "seen": seen}
                yield Checkpoint(json.dumps(state))
            state[model] = {"since": seen}  # finito: il prossimo giro parte dall'ultima modifica vista
            yield Checkpoint(json.dumps(state))


def _workorder(r: dict) -> Fact | None:
    day = str(r.get("date_finished") or "")[:10]
    if not r.get("name") or not day:
        return None
    return Work(ref=f"mrp.workorder:{r['id']}", name=r["name"], date=day, hours=round((r.get("duration") or 0) / 60, 2),
                order=label(r.get("production_id")), place=label(r.get("workcenter_id")))


def _timesheet(r: dict) -> Fact | None:
    name = label(r.get("task_id")) or r.get("name") or ""
    if not name or name == "/" or not r.get("date") or not r.get("unit_amount"):
        return None  # senza ore non è un lavoro svolto (Odoo ne crea di vuote sul progetto «Internal»)
    return Work(ref=f"account.analytic.line:{r['id']}", name=name, date=str(r["date"])[:10], hours=r.get("unit_amount"),
                order=label(r.get("project_id")), person=label(r.get("employee_id")))


def _employee(r: dict) -> Fact | None:
    years = None
    if r.get("first_contract_date"):
        years = round((date.today() - date.fromisoformat(str(r["first_contract_date"])[:10])).days / 365.25, 1)
    return Person(ref=f"hr.employee:{r['id']}", name=r["name"], role=r.get("job_title") or "", years_in_company=years)


class OdooErp(_OdooConnector):
    """Ordini di lavoro finiti (Produzione), ore sui progetti (Fogli ore) e dipendenti (Dipendenti)."""
    source, name = "odoo-erp", "Odoo · gestionale"
    models = [
        ("mrp.workorder", [["state", "=", "done"]],
         ["name", "production_id", "workcenter_id", "duration", "date_finished"], ["name", "date_finished"], _workorder),
        ("account.analytic.line", [["project_id", "!=", False]],
         ["name", "unit_amount", "date", "employee_id", "task_id", "project_id"], ["project_id", "date"], _timesheet),
        ("hr.employee", [], ["name", "job_title", "first_contract_date"], ["name"], _employee),
    ]


def _partner(r: dict) -> Fact | None:
    return Customer(ref=f"res.partner:{r['id']}", name=r["name"], sector=label(r.get("industry_id")),
                    city=r.get("city") or "") if r.get("name") else None


def _won_lead(r: dict) -> Fact | None:
    return Customer(ref=f"crm.lead:{r['id']}", name=r["partner_name"], city=r.get("city") or "") if r.get("partner_name") else None


class OdooCrm(_OdooConnector):
    """Le aziende clienti (con `customer_rank`, se c'è la contabilità) e le opportunità vinte senza anagrafica."""
    source, name = "odoo-crm", "Odoo · CRM"
    models = [
        ("res.partner", [["is_company", "=", True], ["customer_rank", ">", 0]],
         ["name", "industry_id", "city"], ["name"], _partner),
        ("crm.lead", [["probability", "=", 100], ["partner_id", "=", False]],
         ["partner_name", "city"], ["partner_name"], _won_lead),
    ]
