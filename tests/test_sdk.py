"""L'SDK contro sistemi finti (httpx.MockTransport): niente rete. Il giro vero contro Heritage sta in backend/tests/test_port.py."""

import json
import os
import time

from datetime import date

import httpx
import pytest

from heritage_sdk import Checkpoint, Connector, Heritage, Work, run, sim, verify_signature
from heritage_sdk.client import hashlib, hmac
from heritage_sdk.connector import ConfigError
from heritage_sdk.connectors import REGISTRY
from heritage_sdk.connectors._api import Api
from heritage_sdk.connectors.folder import Folder
from heritage_sdk.connectors.git_repos import GitHub
from heritage_sdk.connectors.hubspot import HubSpot
from heritage_sdk.connectors.itglue import ItGlue, html_text, traits_text
from heritage_sdk.connectors.odoo import Odoo, OdooCrm, OdooErp


def fake_heritage(calls: list, cursor=None, fail_first: int = 0):
    state = {"fails": fail_first}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/facts"):
            if state["fails"]:
                state["fails"] -= 1
                return httpx.Response(503)
            body = json.loads(req.content)
            calls.append(body)
            return httpx.Response(200, json={"created": len(body["facts"]), "updated": 0, "unchanged": 0, "cursor": body["cursor"]})
        return httpx.Response(200, json={"source": "x", "cursor": cursor})
    return Heritage("http://h", "hrt_x", transport=httpx.MockTransport(handler), retries=1)


async def collect(connector, cursor=None):
    return [x async for x in connector.pull(cursor)]


async def test_run_batches_and_only_saves_a_cursor_that_is_safe(monkeypatch):
    async def no_sleep(_): pass
    monkeypatch.setattr("heritage_sdk.client.asyncio.sleep", no_sleep)

    class Many(Connector):
        source = "tanti"

        async def pull(self, cursor):
            assert cursor == "c0"
            for i in range(7):
                yield Work(ref=str(i), name="Taglio", date="2026-01-01")
                yield Checkpoint(f"c{i + 1}")

    calls: list = []
    async with fake_heritage(calls, cursor="c0", fail_first=1) as h:  # il primo invio trova un 503: si riprova
        total = await run(Many(), h, batch=3)
    assert total["created"] == 7
    assert [(len(c["facts"]), c["cursor"]) for c in calls] == [(3, "c3"), (3, "c6"), (1, "c7")]
    assert calls[0]["facts"][0] == {"type": "work", "ref": "0", "name": "Taglio", "date": "2026-01-01"}


async def test_dry_run_sends_nothing():
    class One(Connector):
        source = "uno"

        async def pull(self, cursor):
            yield Work(ref="1", name="x", date="2026-01-01")

    assert (await run(One(), None, dry_run=True))["read"] == 1


def fake_odoo(tables: dict, fields: dict, log: list):
    def handler(req: httpx.Request) -> httpx.Response:
        p = json.loads(req.content)["params"]
        if p["method"] == "authenticate":
            assert p["args"][:3] == ["db", "utente", "chiave"]
            return httpx.Response(200, json={"result": 7})
        _db, uid, key, model, method, args, kw = p["args"]
        assert (uid, key) == (7, "chiave")
        if model not in tables:
            return httpx.Response(200, json={"error": {"message": "Odoo Server Error", "data": {"message": f"no model {model}"}}})
        if method == "fields_get":
            return httpx.Response(200, json={"result": {f: {} for f in fields[model]}})
        assert method == "search_read" and kw["order"] == "id asc"
        log.append((model, args[0]))
        rows = tables[model]
        for field, op, val in args[0]:
            assert field in fields[model] | {"id", "write_date"}, field
            if (field, op) == ("id", ">"):
                rows = [r for r in rows if r["id"] > val]
            if (field, op) == ("write_date", ">"):
                rows = [r for r in rows if r["write_date"] > val]
            if (field, op) == ("state", "="):
                rows = [r for r in rows if r["state"] == val]
        return httpx.Response(200, json={"result": [{k: r[k] for k in kw["fields"] + ["id"] if k in r} for r in rows[:kw["limit"]]]})
    return Odoo("http://odoo", "db", "utente", "chiave", transport=httpx.MockTransport(handler))


async def test_odoo_erp_pages_resumes_and_skips_what_is_not_installed():
    orders = [{"id": i, "name": "Molatura filo lucido", "state": "done" if i != 5 else "progress",
               "production_id": [3, "WH/MO/0003"], "workcenter_id": [1, "Molatrice"], "duration": 90.0,
               "date_finished": "2026-11-03 10:00:00", "write_date": f"2026-11-{1 + i // 100:02d} 10:00:00"} for i in range(1, 451)]
    tables = {"mrp.workorder": orders,
              "hr.employee": [{"id": 1, "name": "Gino Riva", "job_title": "Molatore", "write_date": "2026-01-01 00:00:00"}]}
    fields = {"mrp.workorder": {"name", "state", "production_id", "workcenter_id", "duration", "date_finished"},
              "hr.employee": {"name", "job_title"}}  # niente fogli ore, niente first_contract_date
    log: list = []
    out = await collect(OdooErp(fake_odoo(tables, fields, log)))
    facts = [x for x in out if not isinstance(x, Checkpoint)]
    work = [f for f in facts if f.type == "work"]
    assert len(work) == 449 and work[0].wire() == {
        "type": "work", "ref": "mrp.workorder:1", "name": "Molatura filo lucido", "date": "2026-11-03", "hours": 1.5,
        "order": "WH/MO/0003", "place": "Molatrice"}
    assert facts[-1].wire() == {"type": "person", "ref": "hr.employee:1", "name": "Gino Riva", "role": "Molatore"}
    assert {m for m, _ in log} == {"mrp.workorder", "hr.employee"}  # account.analytic.line non c'è: saltato

    cps = [json.loads(x.cursor) for x in out if isinstance(x, Checkpoint)]
    assert cps[0]["mrp.workorder"]["id"] == 201  # a metà (il 5 non è finito): si riparte dall'id
    resumed = await collect(OdooErp(fake_odoo(tables, fields, [])), json.dumps(cps[0]))
    assert [f.ref for f in resumed if not isinstance(f, Checkpoint)][0] == "mrp.workorder:202"
    done = cps[-1]
    assert done["mrp.workorder"] == {"since": "2026-11-05 10:00:00"}
    again = await collect(OdooErp(fake_odoo(tables, fields, [])), json.dumps(done))
    assert not [f for f in again if not isinstance(f, Checkpoint)]  # niente di modificato: non esce niente


async def test_odoo_crm_without_accounting_still_reads_companies():
    tables = {"res.partner": [{"id": 9, "name": "Mobilificio Esempio", "industry_id": [2, "Arredamento"], "city": "Seregno",
                               "write_date": "2026-01-01 00:00:00"}],
              "crm.lead": [{"id": 4, "partner_name": "Cucine Lago", "city": False, "write_date": "2026-01-02 00:00:00"}]}
    fields = {"res.partner": {"name", "is_company", "industry_id", "city"},  # customer_rank non c'è
              "crm.lead": {"partner_name", "city", "probability", "partner_id"}}
    out = [x.wire() for x in await collect(OdooCrm(fake_odoo(tables, fields, []))) if not isinstance(x, Checkpoint)]
    assert out == [{"type": "customer", "ref": "res.partner:9", "name": "Mobilificio Esempio", "sector": "Arredamento", "city": "Seregno"},
                   {"type": "customer", "ref": "crm.lead:4", "name": "Cucine Lago"}]


def fake_itglue(seen: list):
    docs = [{"id": "20", "attributes": {"name": "Ripristino del server posta", "updated-at": "2026-12-01T10:00:00.000Z", "archived": False}},
            {"id": "21", "attributes": {"name": "Vecchia", "updated-at": "2026-11-01T10:00:00.000Z", "archived": False}}]

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        assert req.headers["x-api-key"] == "ITG.k"
        path = req.url.path
        if path == "/organizations":
            return httpx.Response(200, json={"data": [{"id": "5", "attributes": {"name": "Studio Rossi", "organization-type-name": "Cliente"}}],
                                             "meta": {"total-pages": 1}})
        if path == "/organizations/5/relationships/documents":
            assert req.url.params["filter[document_folder_id]"] == "null" and req.url.params["sort"] == "-updated_at"
            return httpx.Response(200, json={"data": docs, "meta": {"total-pages": 1}})
        if path == "/documents/20":
            return httpx.Response(200, json={"data": {"attributes": {"sections": [
                {"resource-type": "Document::Heading", "content": "<h2>Quando serve</h2>"},
                {"resource-type": "Document::Step", "content": "<p>Ferma il servizio.</p><ul><li>Poi il backup</li></ul>"}]}}})
        if path == "/flexible_asset_types":
            return httpx.Response(200, json={"data": [{"id": "3", "attributes": {"name": "Applicazioni"}},
                                                      {"id": "4", "attributes": {"name": "Altro"}}], "meta": {"total-pages": 1}})
        if path == "/flexible_assets":
            assert req.url.params["filter[flexible-asset-type-id]"] == "3"
            return httpx.Response(200, json={"data": [{"id": "70", "attributes": {
                "name": "Gestionale", "updated-at": "2026-12-02T10:00:00.000Z",
                "traits": {"versione": "12", "admin-password": "S3greta!", "API Key": "abc", "note": "<p>Riavvio di notte</p>",
                           "referente": {"type": "Contacts", "values": [{"name": "Anna"}]},
                           "accesso": {"type": "Passwords", "values": [{"name": "root"}]}}}}], "meta": {"total-pages": 1}})
        if path == "/documents/21":
            return httpx.Response(200, json={"data": {"attributes": {"sections": [{"resource-type": "Document::Text", "content": "<p>Vecchia</p>"}]}}})
        raise AssertionError(path)
    return httpx.MockTransport(handler)


async def test_itglue_reads_procedures_never_secrets_and_stops_at_what_it_has_seen():
    seen: list = []
    c = ItGlue("ITG.k", "https://api.eu.itglue.com", flexible_types=["applicazioni"], transport=fake_itglue(seen))
    out = await collect(c, json.dumps({"since": "2026-11-15T00:00:00.000Z"}))
    facts = [x.wire() for x in out if not isinstance(x, Checkpoint)]
    assert facts[0] == {"type": "customer", "ref": "organizations:5", "name": "Studio Rossi", "sector": "Cliente"}
    assert facts[1]["ref"] == "documents:20" and facts[1]["folder"] == "Studio Rossi"
    assert facts[1]["text"] == "## Quando serve\n\nFerma il servizio.\n\n- Poi il backup"
    assert [f["ref"] for f in facts] == ["organizations:5", "documents:20", "flexible_assets:70"]  # il 21 è già visto
    asset = facts[2]["text"]
    assert "Riavvio di notte" in asset and "Anna" in asset and "versione" in asset
    assert "S3greta" not in asset and "abc" not in asset and "root" not in asset
    assert not any("password" in u.lower() for u in seen) and not any("/documents/21" in u for u in seen)
    last = json.loads(out[-1].cursor)
    assert set(last) == {"since"} and last["since"] > "2026-12-01"
    assert json.loads(out[-2].cursor)["after_org"] == 5


def test_text_helpers():
    assert html_text("<p>Uno&nbsp;due</p><br><p>tre</p>") == "Uno\xa0due\n\ntre"
    assert traits_text({"PIN": "1234", "token-vpn": "x", "sede": "Lecco"}) == "**sede**: Lecco"


async def test_folder_sends_only_what_changed(tmp_path):
    (tmp_path / "officina").mkdir()
    a = tmp_path / "officina" / "cambio-stampo.md"
    a.write_text("# Cambio stampo\n\nSi scalda prima lo stampo mobile.")
    (tmp_path / "note.txt").write_text("Chiamare Gino per la molatrice.")
    (tmp_path / ".nascosto.md").write_text("no")
    (tmp_path / "vuoto.md").write_text("")
    os.utime(a, (1_000, 1_000))
    os.utime(tmp_path / "note.txt", (2_000, 2_000))
    out = await collect(Folder(tmp_path))
    docs = [x.wire() for x in out if not isinstance(x, Checkpoint)]
    assert [(d["ref"], d["title"], d.get("folder")) for d in docs] == [
        ("officina/cambio-stampo.md", "Cambio stampo", "officina"), ("note.txt", "note", None)]
    cursor = [x.cursor for x in out if isinstance(x, Checkpoint)][1]
    assert float(cursor) == 2_000
    os.utime(a, (3_000, 3_000))
    again = [x for x in await collect(Folder(tmp_path), cursor) if not isinstance(x, Checkpoint)]
    assert [d.ref for d in again] == ["officina/cambio-stampo.md"]


def test_webhook_signature():
    body, ts = b'{"id":1}', int(time.time())
    sig = hmac.new(b"whsec_x", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    assert verify_signature("whsec_x", f"t={ts},v1={sig}", body)
    assert not verify_signature("whsec_x", f"t={ts},v1={sig}", body + b" ")
    assert not verify_signature("altro", f"t={ts},v1={sig}", body)
    assert not verify_signature("whsec_x", f"t={ts},v1={sig}", body, now=ts + 3600)  # vecchia: non si accetta
    assert not verify_signature("whsec_x", "robaccia", body)


@pytest.mark.parametrize("source", list(sim.SIMULATORS))
async def test_every_connector_runs_against_its_simulated_system(source):
    assert set(sim.SIMULATORS) == set(REGISTRY)  # un connettore nuovo esce con la sua simulazione
    c = sim.simulated(source)
    assert c.source == f"{source}-sim" and c.name.endswith("(simulato)")
    out = await collect(c)
    facts = [x for x in out if not isinstance(x, Checkpoint)]
    assert facts and all(f.wire()["ref"] and f.wire()["type"] for f in facts)
    assert len({(f.type, f.ref) for f in facts}) == len(facts)
    for d in (f for f in facts if f.type == "document"):
        assert d.title and len(d.text) > 40 and "<p>" not in d.text
    # dal cursore finale, niente di cambiato: non tornano né documenti né lavori
    again = await collect(sim.simulated(source), [x.cursor for x in out if isinstance(x, Checkpoint)][-1])
    assert not [x for x in again if not isinstance(x, Checkpoint) and x.type in ("document", "work")]
    await c.close()


async def test_a_repo_only_rereads_the_files_that_changed():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        seen.append(path)
        if "/compare/" in path:
            assert path.endswith("/compare/vecchio...nuovo")
            return httpx.Response(200, json={"files": [{"filename": "a/uno.md", "status": "modified"},
                                                       {"filename": "a/tolto.md", "status": "removed"},
                                                       {"filename": "src/x.py", "status": "added"}]})
        if "/commits/" in path:
            return httpx.Response(200, json={"sha": "nuovo", "commit": {"committer": {"date": "2026-12-01T10:00:00Z"}}})
        if "/contents/" in path:
            assert req.headers["accept"] == "application/vnd.github.raw+json" and req.url.params["ref"] == "nuovo"
            return httpx.Response(200, text="# Uno\n\nTesto.")
        assert path == "/repos/o/r"
        return httpx.Response(200, json={"default_branch": "main", "html_url": "https://github.com/o/r"})

    gh = GitHub(Api("https://api.github.com", transport=httpx.MockTransport(handler)), "o/r")
    out = await collect(gh, "vecchio")
    assert [x.wire() for x in out[:-1]] == [{"type": "document", "ref": "a/uno.md", "title": "Uno", "text": "# Uno\n\nTesto.",
                                             "url": "https://github.com/o/r/blob/main/a/uno.md", "folder": "a",
                                             "updated_at": "2026-12-01T10:00:00Z"}]
    assert out[-1].cursor == "nuovo" and not any("/git/trees/" in p for p in seen)
    assert await collect(gh, "nuovo") == []  # stesso commit: non si chiede nemmeno l'elenco


async def test_hubspot_moves_its_cursor_only_past_what_is_all_out():
    stamps = ["2026-11-01T10:00:00.000Z"] * 2 + ["2026-11-02T10:00:00.000Z"] * 2
    rows = [{"id": str(i), "properties": {"name": f"Cliente {i}", "hs_lastmodifieddate": t}} for i, t in enumerate(stamps)]

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        start = int(body.get("after") or 0)
        page = rows[start:start + 3]
        nxt = {"paging": {"next": {"after": str(start + 3)}}} if start + 3 < len(rows) else {}
        return httpx.Response(200, json={"results": page} | nxt)

    out = await collect(HubSpot(Api("https://api.hubapi.com", transport=httpx.MockTransport(handler))))
    assert [x.ref for x in out if not isinstance(x, Checkpoint)] == [f"companies:{i}" for i in range(4)]
    # a metà della coppia del 2 novembre il cursore resta al 1: ripartendo da lì non si perde il quarto
    assert [x.cursor for x in out if isinstance(x, Checkpoint)] == ["2026-11-01T10:00:00.000Z", "2026-11-02T10:00:00.000Z"]



async def test_an_obsidian_vault_sends_only_what_its_owner_shares(tmp_path):
    from heritage_sdk.connectors.obsidian import Obsidian
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "app.md").write_text("# impostazioni\n\nnon è una nota")
    (tmp_path / "Lavoro").mkdir()
    (tmp_path / "Heritage").mkdir()
    (tmp_path / "Lavoro" / "tempra.md").write_text(
        "---\ntags:\n  - heritage\n---\n# Tempra\n\nVedi [[Forno 2]] e chiedi a [[Mario Rossi|Mario]]. ![[foto.png]]\n")
    (tmp_path / "Lavoro" / "idea.md").write_text("# Idea\n\nUn pensiero mio, con #heritagefuturo che non è il tag giusto.\n")
    (tmp_path / "diario.md").write_text("# Diario\n\nPrivato.\n")
    (tmp_path / "Heritage" / "scheda.md").write_text("# Scheda\n\n#heritage scritta da Heritage: non torna indietro.\n")

    v = Obsidian(tmp_path, "Mario Rossi")
    assert v.source == "obsidian-mario-rossi" and v.name == "Appunti di Mario Rossi"
    docs = [x for x in await collect(v) if not isinstance(x, Checkpoint)]
    assert [d.ref for d in docs] == ["Lavoro/tempra.md"]
    assert "Vedi Forno 2 e chiedi a Mario." in docs[0].text and "[[" not in docs[0].text and "tags:" not in docs[0].text
    assert docs[0].text.endswith("Collegato a: Forno 2, Mario Rossi, foto.png")

    folder = [x.ref for x in await collect(Obsidian(tmp_path, "Mario Rossi", "cartella:Lavoro")) if not isinstance(x, Checkpoint)]
    assert sorted(folder) == ["Lavoro/idea.md", "Lavoro/tempra.md"]
    everything = [x.ref for x in await collect(Obsidian(tmp_path, "Mario Rossi", "tutto")) if not isinstance(x, Checkpoint)]
    assert sorted(everything) == ["Lavoro/idea.md", "Lavoro/tempra.md", "diario.md"]  # mai Heritage/ né .obsidian/
    with pytest.raises(ConfigError):
        Obsidian(tmp_path, "Mario Rossi", "qualcosa")


async def test_metrics_come_from_a_csv_as_they_are_exported(tmp_path):
    from heritage_sdk.connectors.metrics import Metrics
    f = tmp_path / "misure.csv"
    f.write_text("\ufeffNome;Periodo;Valore;Unita\nFatturato;2026-11;1.250,50;€\nClienti acquisiti;2026-11;0;\n", encoding="utf-8")
    facts = [x.wire() for x in await collect(Metrics(f)) if not isinstance(x, Checkpoint)]
    assert facts == [
        {"type": "metric", "ref": "Fatturato:2026-11", "name": "Fatturato", "value": 1250.5, "unit": "€", "period": "2026-11"},
        {"type": "metric", "ref": "Clienti acquisiti:2026-11", "name": "Clienti acquisiti", "value": 0.0, "period": "2026-11"}]
    f.write_text("nome,periodo\nFatturato,2026-11\n")
    with pytest.raises(ConfigError, match="riga 2"):
        await collect(Metrics(f))


def test_a_confirmed_card_becomes_a_note_with_links():
    from heritage_sdk import vault
    text = vault.note({"titolo": "Cambio stampo: pressa 2", "stato": "confermata", "autore": "Dario Colombo",
                       "sapere": "Cambio stampo", "passi": ["Scaldo lo stampo", "Serro le staffe"],
                       "parametri": [{"nome": "Coppia", "valore": "300 Nm"}], "contesto": "A ogni cambio lotto", "errori": []})
    assert "Insegnata da [[Dario Colombo]] · sapere: [[Cambio stampo]]" in text
    assert "1. Scaldo lo stampo\n2. Serro le staffe" in text and "- **Coppia**: 300 Nm" in text and "Errori" not in text
    assert vault._name("Cambio stampo: pressa 2/3") == "Cambio stampo  pressa 2 3"


async def test_sibill_turns_documents_into_monthly_numbers():
    from heritage_sdk.connectors.sibill import Sibill
    from heritage_sdk.facts import Customer, Metric
    eur = lambda n: {"amount": str(n)}  # noqa: E731
    docs = [
        {"type": "INVOICE", "direction": "ISSUED", "status": "SENT", "counterpart_name": "Rossi", "creation_date": "2026-10-03",
         "net_amount": eur(1000), "flows": [{"payment_status": "TO_PAY", "amount": eur(1220)}]},
        {"type": "INVOICE", "direction": "ISSUED", "status": "SENT", "counterpart_name": "Rossi", "creation_date": "2026-11-03",
         "net_amount": eur(500), "flows": [{"payment_status": "PAID", "amount": eur(610)}]},
        {"type": "CREDIT_NOTE", "direction": "ISSUED", "status": "SENT", "counterpart_name": "Rossi", "creation_date": "2026-11-09",
         "net_amount": eur(100)},
        {"type": "INVOICE", "direction": "ISSUED", "status": "DRAFT", "counterpart_name": "Bozza", "creation_date": "2026-11-10",
         "net_amount": eur(9999)},
        {"type": "BILL", "direction": "RECEIVED", "status": "RECEIVED", "counterpart_name": "Fornitore", "creation_date": "2026-11-12",
         "gross_amount": eur(300), "flows": [{"payment_status": "TO_PAY", "amount": eur(300)}]},
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/companies":
            return httpx.Response(200, json={"data": [{"id": "c1"}]})
        if req.url.path == "/companies/c1/accounts":
            return httpx.Response(200, json={"data": [{"currency": "EUR", "current_balance": eur(5000)},
                                                      {"currency": "USD", "current_balance": eur(70)}]})
        second = "cursor" in req.url.params  # due pagine: la seconda porta l'ultimo documento
        return httpx.Response(200, json={"data": docs[4:] if second else docs[:4],
                                         "page": {"has_next_page": not second, "cursor": "p2"}})

    out = await collect(Sibill(Api("https://sibill.example", transport=httpx.MockTransport(handler))))
    assert [c.name for c in out if isinstance(c, Customer)] == ["Rossi"]  # la bozza e il fornitore non sono clienti
    got = {(m.name, m.period): m.value for m in out if isinstance(m, Metric)}
    month = date.today().strftime("%Y-%m")
    assert got == {("Fatture emesse", "2026-10"): 1000, ("Fatture emesse", "2026-11"): 400, ("Fatture ricevute", "2026-11"): 300,
                   ("Clienti nuovi", "2026-10"): 1, ("Da incassare", month): 1220, ("Da pagare", month): 300,
                   ("Saldo dei conti", month): 5000}
    assert out[-1].cursor == "2026-11-12"
