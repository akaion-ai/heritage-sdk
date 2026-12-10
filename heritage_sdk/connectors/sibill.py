"""Sibill (fatture, scadenze, conti): i numeri dell'azienda diventano `metric`, i clienti fatturati `customer`. Sola lettura.

Per ogni mese: «Fatture emesse», «Fatture ricevute», «Clienti nuovi» (il mese della prima fattura a quel cliente).
Per il mese in corso, la fotografia: «Da incassare», «Da pagare», «Saldo dei conti». A ogni giro si rilegge tutto:
un numero uguale non cambia niente, uno corretto aggiorna il suo mese. Le bozze non contano; una nota di credito
toglie dal mese in cui è emessa.

Variabili: SIBILL_TOKEN (Sibill › Impostazioni › Integrazioni › Connettori); facoltativa SIBILL_COMPANY (l'id
dell'azienda: senza, la prima che la chiave apre).

Scritto sulla specifica pubblica (https://integration.sibill.com/api/spec) e provato contro un sistema simulato.
"""

from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import date

from heritage_sdk.connector import Checkpoint, ConfigError, Connector, env
from heritage_sdk.connectors._api import Api
from heritage_sdk.facts import Customer, Fact, Metric

PAGES = 50  # ponytail: 5.000 documenti; oltre serve un filtro per data, che oggi Sibill non regge
MONEY = {"INVOICE": 1, "BILL": 1, "DEBIT_NOTE": 1, "OTHER": 1, "CREDIT_NOTE": -1}


def _eur(money: dict | None) -> float:
    return float((money or {}).get("amount") or 0)


class Sibill(Connector):
    source, name = "sibill", "Sibill"

    def __init__(self, api: Api, company: str = ""):
        self.api, self.company = api, company

    @classmethod
    def from_env(cls, e: dict | None = None):
        return cls(Api("https://integration.sibill.com/api/v1", {"Authorization": f"Bearer {env('SIBILL_TOKEN', source=e)}"}),
                   env("SIBILL_COMPANY", "", e))

    async def close(self) -> None:
        await self.api.close()

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        if not self.company:
            companies = (await self.api.get("/companies")).get("data") or []
            if not companies:
                raise ConfigError("la chiave di Sibill non apre nessuna azienda")
            self.company = companies[0]["id"]
        base = f"/companies/{self.company}"
        docs, page = [], None
        for _ in range(PAGES):
            r = await self.api.get(f"{base}/documents", expand="flows", page_size=100, sort="-creation_date", cursor=page)
            docs += r.get("data") or []
            nxt = r.get("page") or {}
            if not nxt.get("has_next_page"):
                break
            page = nxt["cursor"]

        today = date.today().isoformat()
        issued, received = defaultdict(float), defaultdict(float)
        first: dict[str, str] = {}  # cliente → mese della prima fattura
        collect = pay = 0.0
        for d in docs:
            sign = MONEY.get(d.get("type") or "", 0)
            month = (d.get("creation_date") or "")[:7]
            if d.get("status") == "DRAFT" or not sign or not month:
                continue
            out = d.get("direction") == "ISSUED"
            (issued if out else received)[month] += sign * _eur(d.get("net_amount") or d.get("gross_amount"))
            who = (d.get("counterpart_name") or "").strip()
            if out and who and sign > 0:
                first[who] = min(first.get(who, month), month)
            for f in d.get("flows") or []:
                if f.get("payment_status") == "TO_PAY" and sign > 0:
                    if out:
                        collect += _eur(f.get("amount"))
                    else:
                        pay += _eur(f.get("amount"))

        for who in sorted(first):
            yield Customer(ref=f"clienti:{who.lower()}", name=who)
        new = defaultdict(int)
        for month in first.values():
            new[month] += 1
        for label, series, unit in (("Fatture emesse", issued, "€"), ("Fatture ricevute", received, "€"), ("Clienti nuovi", new, "")):
            for month in sorted(series):
                yield Metric(ref=f"{label}:{month}", name=label, period=month, value=round(series[month], 2), unit=unit)
        accounts = (await self.api.get(f"{base}/accounts")).get("data") or []
        balance = sum(_eur(a.get("current_balance")) for a in accounts if a.get("currency", "EUR") == "EUR")
        for label, value in (("Da incassare", collect), ("Da pagare", pay), ("Saldo dei conti", balance)):
            yield Metric(ref=f"{label}:{today[:7]}", name=label, period=today[:7], value=round(value, 2), unit="€")
        yield Checkpoint(max((d.get("creation_date") or "" for d in docs), default="") or today)
