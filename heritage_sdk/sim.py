"""Sistemi simulati: ogni connettore dell'SDK contro una copia finta del suo sistema, senza rete e senza credenziali.

    heritage-sdk run odoo-erp --simulate      # un connettore, contro il suo sistema simulato
    heritage-sdk demo                         # tutti, uno dopo l'altro: un'azienda inventata intera

Serve a tre cose: provare Heritage prima di avere le credenziali di un sistema, fare una dimostrazione, e scrivere un
connettore nuovo guardando cosa risponde quello vero. Il connettore è lo stesso che gira in produzione: cambia solo chi
gli risponde. Per non mischiare mai dati finti e veri, in simulazione la sorgente si chiama `<nome>-sim` e in Heritage
compare come «… (simulato)».

L'azienda è inventata (Officina Esempio, lavorazione del vetro) ed è la stessa in tutti i sistemi: le persone di Odoo
sono quelle che firmano le procedure del documentale.
"""

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import unquote

import httpx

from heritage_sdk.connector import ConfigError, Connector
from heritage_sdk.connectors._api import Api
from heritage_sdk.connectors.folder import Folder
from heritage_sdk.connectors.git_repos import GitHub, GitLab
from heritage_sdk.connectors.hubspot import HubSpot
from heritage_sdk.connectors.sibill import Sibill
from heritage_sdk.connectors.itglue import ItGlue
from heritage_sdk.connectors.metrics import Metrics
from heritage_sdk.connectors.obsidian import Obsidian
from heritage_sdk.connectors.odoo import Odoo, OdooCrm, OdooErp
from heritage_sdk.connectors.wikis import Confluence, Notion

PEOPLE = [("Gino Riva", "Molatore", "2001-03-01"), ("Marta Sala", "Responsabile tempra", "2009-09-14"),
          ("Luca Ferri", "Addetto al taglio", "2019-01-07"), ("Paola Neri", "Ufficio tecnico", "2014-05-20"),
          ("Dario Conti", "Posatore", "2022-06-01")]
CUSTOMERS = [("Serramenti Lago", "Serramenti", "Lecco"), ("Arredo Uno", "Arredamento", "Cantù"),
             ("Cantieri Nord", "Edilizia", "Como"), ("Hotel Belvedere", "Ospitalità", "Bellagio"),
             ("Studio Forma", "Architettura", "Milano"), ("Nautica Riva", "Nautica", "Sarnico")]
JOBS = [("Molatura filo lucido", "Molatrice", 0, 1.5), ("Tempra vetro 10 mm", "Forno di tempra", 1, 2.0),
        ("Taglio lastra float", "Banco di taglio", 2, 0.75), ("Stratifica con PVB", "Autoclave", 1, 3.0),
        ("Foratura per cerniere", "Trapano a colonna", 0, 0.5), ("Posa parapetto", "Cantiere", 4, 6.0)]
DOCS = [
    ("molatura/filo-lucido.md", "Molatura a filo lucido",
     "Si passa la mola 400 prima della 800: saltare la 400 lascia righe che la lucidatura non toglie.\n\n"
     "Il vetro extrachiaro vuole una passata in più e acqua pulita, cambiata a ogni turno.\n\nRiferimento: Gino Riva."),
    ("tempra/forno-10mm.md", "Tempra del vetro da 10 mm",
     "Forno a 690 °C, 400 secondi per il 10 mm. I fori si fanno prima della tempra, mai dopo.\n\n"
     "Dopo un fermo di più di due ore il primo carico è di prova: una lastra di scarto.\n\nRiferimento: Marta Sala."),
    ("taglio/lastra-float.md", "Taglio della lastra float",
     "L'olio da taglio va steso sulla linea, non sulla rotella. La lastra si apre entro un minuto dall'incisione.\n\n"
     "Sopra i 12 mm si incide una volta sola, con pressione costante."),
    ("stratifica/pvb.md", "Stratifica con PVB",
     "Il PVB sta in camera a 18 °C e 25 % di umidità: fuori da lì fa bolle in autoclave.\n\n"
     "Ciclo: 135 °C, 12 bar, 4 ore. Le lastre si accoppiano con i guanti puliti.\n\nRiferimento: Marta Sala."),
    ("posa/parapetti.md", "Posa dei parapetti",
     "Il profilo a pavimento si fissa ogni 20 cm; i cunei si serrano dal centro verso i lati.\n\n"
     "Prima del serraggio si controlla il piombo con la livella lunga, mai a occhio.\n\nRiferimento: Dario Conti."),
    ("ufficio/preventivi.md", "Come si fa un preventivo",
     "La lastra si conta al mezzo metro quadro superiore; le lavorazioni di bordo al metro lineare.\n\n"
     "Per i temprati sopra i 3 metri va chiesta conferma al forno prima di rispondere al cliente.\n\nRiferimento: Paola Neri."),
]
T0, SHA = "2026-11-20T09:00:00.000Z", "5im0000000000000000000000000000000000001"


def _json(data, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=data)


def _odoo(req: httpx.Request) -> httpx.Response:
    p = json.loads(req.content)["params"]
    if p["method"] == "authenticate":
        return _json({"result": 2})
    model, method, args, kw = p["args"][3], p["args"][4], p["args"][5], p["args"][6]
    stamp = "2026-11-20 09:00:00"
    tables = {
        "mrp.workorder": [{"id": i + 1, "name": JOBS[i % 4][0], "state": "done", "production_id": [i + 1, f"WH/MO/{i + 1:05d}"],
                           "workcenter_id": [i % 4 + 1, JOBS[i % 4][1]], "duration": JOBS[i % 4][3] * 60,
                           "date_finished": f"2026-{9 + i % 3:02d}-{1 + i % 27:02d} 16:00:00", "write_date": stamp} for i in range(36)],
        "account.analytic.line": [{"id": i + 1, "name": JOBS[4 + i % 2][0], "unit_amount": JOBS[4 + i % 2][3],
                                   "date": f"2026-{10 + i % 2:02d}-{2 + i:02d}", "employee_id": [JOBS[4 + i % 2][2] + 1, PEOPLE[JOBS[4 + i % 2][2]][0]],
                                   "task_id": [i % 2 + 1, JOBS[4 + i % 2][0]], "project_id": [1, "Cantiere Hotel Belvedere"],
                                   "write_date": stamp} for i in range(12)],
        "hr.employee": [{"id": i + 1, "name": n, "job_title": r, "first_contract_date": d, "write_date": stamp}
                        for i, (n, r, d) in enumerate(PEOPLE)],
        "res.partner": [{"id": i + 1, "name": n, "is_company": True, "customer_rank": 1, "industry_id": [i + 1, s], "city": c,
                         "write_date": stamp} for i, (n, s, c) in enumerate(CUSTOMERS)],
        "crm.lead": [{"id": 1, "partner_name": "Vetrine Centro", "city": "Monza", "probability": 100, "partner_id": False,
                      "write_date": stamp}],
    }
    if model not in tables:
        return _json({"error": {"message": "Odoo Server Error", "data": {"message": f"Object {model} doesn't exist"}}})
    if method == "fields_get":
        return _json({"result": {f: {"type": "char"} for f in tables[model][0]}})
    rows = tables[model]
    for field, op, val in args[0]:
        if (field, op) == ("id", ">"):
            rows = [r for r in rows if r["id"] > val]
        if (field, op) == ("write_date", ">"):
            rows = [r for r in rows if r["write_date"] > val]
    return _json({"result": [{k: r[k] for k in kw["fields"] + ["id"] if k in r} for r in rows[:kw["limit"]]]})


def _itglue(req: httpx.Request) -> httpx.Response:
    path = req.url.path
    if path == "/organizations":
        return _json({"data": [{"id": str(i + 1), "attributes": {"name": n, "organization-type-name": s}}
                               for i, (n, s, _) in enumerate(CUSTOMERS[:3])], "meta": {"total-pages": 1}})
    if path.endswith("/relationships/documents"):
        mine = DOCS if path.split("/")[2] == "1" else []
        return _json({"data": [{"id": str(100 + i), "attributes": {"name": t, "updated-at": T0, "archived": False,
                                                                 "resource-url": f"https://esempio.itglue.com/1/docs/{100 + i}"}}
                               for i, (_, t, _) in enumerate(mine)], "meta": {"total-pages": 1}})
    if path.startswith("/documents/"):
        body = DOCS[int(path.rsplit("/", 1)[1]) - 100][2]
        return _json({"data": {"attributes": {"sections": [{"attributes": {"resource-type": "Document::Text",
                                                                          "content": "".join(f"<p>{p}</p>" for p in body.split("\n\n"))}}]}}})
    return _json({"data": [], "meta": {"total-pages": 1}})


def _git(req: httpx.Request) -> httpx.Response:
    """GitHub e GitLab insieme: gli indirizzi non si sovrappongono."""
    path = unquote(req.url.path)
    files = {p: f"# {t}\n\n{body}\n" for p, t, body in DOCS} | {"README.md": "# Procedure di Officina Esempio\n\nUna cartella per reparto.\n",
                                                                "script/controlla.py": "print('non è un documento')\n"}
    for p, text in files.items():  # il testo di un file
        if path.endswith(f"/contents/{p}") or path.endswith(f"/repository/files/{p}/raw"):
            return httpx.Response(200, text=text)
    if "/compare" in path:
        return _json({"files": [], "diffs": []})
    if "/git/trees/" in path:
        return _json({"tree": [{"path": p, "type": "blob"} for p in files]})
    if path.endswith("/repository/tree"):
        return _json([{"path": p, "type": "blob"} for p in files])
    if "/commits/" in path:
        return _json({"sha": SHA, "id": SHA, "committed_date": T0, "commit": {"committer": {"date": T0}}})
    return _json({"default_branch": "main", "html_url": "https://github.com/officina-esempio/procedure",
                  "web_url": "https://gitlab.com/officina-esempio/procedure"})


def _confluence(req: httpx.Request) -> httpx.Response:
    return _json({"results": [{"id": str(200 + i), "title": t, "spaceId": "OFF", "version": {"createdAt": T0},
                               "body": {"storage": {"value": "".join(f"<p>{p}</p>" for p in body.split("\n\n"))}},
                               "_links": {"webui": f"/spaces/OFF/pages/{200 + i}"}} for i, (_, t, body) in enumerate(DOCS)],
                  "_links": {}})


def _notion(req: httpx.Request) -> httpx.Response:
    if req.url.path == "/v1/search":
        return _json({"results": [{"id": f"pagina-{i}", "last_edited_time": T0, "url": f"https://www.notion.so/pagina-{i}",
                                   "properties": {"Nome": {"type": "title", "title": [{"plain_text": t}]}}}
                                  for i, (_, t, _) in enumerate(DOCS)], "has_more": False})
    body = DOCS[int(req.url.path.split("/")[3].removeprefix("pagina-"))][2]
    return _json({"results": [{"id": f"b{n}", "type": "paragraph", "has_children": False,
                               "paragraph": {"rich_text": [{"plain_text": p}]}} for n, p in enumerate(body.split("\n\n"))],
                  "has_more": False})


def _hubspot(req: httpx.Request) -> httpx.Response:
    body = json.loads(req.content)
    gt = next((int(f["value"]) for g in body["filterGroups"] for f in g["filters"] if f["operator"] == "GT"), 0)
    rows = [{"id": str(300 + i), "properties": {"name": n, "industry": s.upper(), "city": c, "hs_lastmodifieddate": T0}}
            for i, (n, s, c) in enumerate(CUSTOMERS)]
    return _json({"results": rows if gt < 1_795_000_000_000 else []})  # T0 in millisecondi sta sotto: al secondo giro niente


def _sibill(req: httpx.Request) -> httpx.Response:
    eur = lambda n: {"amount": str(n), "currency": "EUR"}  # noqa: E731
    if req.url.path.endswith("/accounts"):
        return _json({"data": [{"nickname": "Conto", "currency": "EUR", "current_balance": eur(18400)}]})
    docs = [{"id": f"d{i}", "type": "INVOICE", "direction": "ISSUED", "status": "SENT", "counterpart_name": n,
             "creation_date": f"2026-{9 + i % 3:02d}-10", "net_amount": eur(4000 + 500 * i),
             "flows": [{"payment_status": "TO_PAY" if i == 2 else "PAID", "amount": eur(4880 + 610 * i)}]}
            for i, (n, _, _) in enumerate(CUSTOMERS[:4])]
    docs.append({"id": "b1", "type": "BILL", "direction": "RECEIVED", "status": "RECEIVED", "counterpart_name": "Fornitore Acciai",
                 "creation_date": "2026-10-20", "net_amount": eur(2600), "flows": [{"payment_status": "TO_PAY", "amount": eur(3172)}]})
    return _json({"data": docs, "page": {"has_next_page": False}})


def _api(handler, url: str = "https://simulato.example") -> Api:
    return Api(url, transport=httpx.MockTransport(handler))


def _folder() -> Folder:
    root = Path(tempfile.gettempdir()) / "heritage-sim-cartella"  # sempre la stessa, con la data dei documenti finti
    for p, t, body in DOCS:
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text(f"# {t}\n\n{body}\n", encoding="utf-8")
        os.utime(root / p, (1_795_165_200, 1_795_165_200))
    return Folder(root)


def _vault() -> Obsidian:
    """Il vault di una persona inventata: una nota condivisa con il tag, una privata che non deve uscire."""
    root = Path(tempfile.gettempdir()) / "heritage-sim-vault"
    notes = {
        "Lavoro/Cambio stampo.md": "---\ntags: [heritage, pressa]\n---\n# Cambio stampo sulla pressa 2\n\nPrima di tutto "
                                   "si scalda lo stampo, vedi [[Forno 2]]. Per le staffe chiedere a [[Dario Colombo|Dario]].\n",
        "Lavoro/Taratura.md": "# Taratura del calibro\n\nOgni lunedì, con il blocchetto da 25 mm. #heritage\n",
        "Privato/Diario.md": "# Diario\n\nCose mie, che non riguardano l'azienda e non devono uscire dal vault.\n",
        "Heritage/Scheda.md": "# Una scheda scritta da Heritage\n\nNon deve tornare indietro come appunto.\n",
    }
    for p, body in notes.items():
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text(body, encoding="utf-8")
        os.utime(root / p, (1_795_165_200, 1_795_165_200))
    return Obsidian(root, "Persona di Prova")


def _metrics() -> Metrics:
    path = Path(tempfile.gettempdir()) / "heritage-sim-misure.csv"
    rows = ["nome;periodo;valore;unita"]
    for i, month in enumerate(("2026-07", "2026-08", "2026-09", "2026-10", "2026-11")):
        rows += [f"Fatturato;{month};{180000 + i * 6500};€", f"Clienti acquisiti;{month};{3 + i % 3};",
                 f"Commesse consegnate in ritardo;{month};{7 - i};"]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return Metrics(path)


def _odoo_client() -> Odoo:
    return Odoo("https://simulato.example", "officina", "sim", "sim", transport=httpx.MockTransport(_odoo))


SIMULATORS = {
    "odoo-erp": lambda: OdooErp(_odoo_client()),
    "odoo-crm": lambda: OdooCrm(_odoo_client()),
    "itglue": lambda: ItGlue("sim", "https://simulato.example", transport=httpx.MockTransport(_itglue)),
    "cartella": _folder,
    "github": lambda: GitHub(_api(_git), "officina-esempio/procedure"),
    "gitlab": lambda: GitLab(_api(_git), "officina-esempio/procedure"),
    "confluence": lambda: Confluence(_api(_confluence)),
    "notion": lambda: Notion(_api(_notion)),
    "hubspot": lambda: HubSpot(_api(_hubspot)),
    "sibill": lambda: Sibill(_api(_sibill), "azienda-sim"),
    "obsidian": _vault,
    "misure": _metrics,
}


def simulated(source: str) -> Connector:
    """Il connettore vero di quella sorgente, attaccato al suo sistema simulato."""
    if source not in SIMULATORS:
        raise ConfigError(f"{source} non ha una simulazione. Ce l'hanno: {', '.join(SIMULATORS)}")
    c = SIMULATORS[source]()
    c.source, c.name = f"{source}-sim", f"{c.name} (simulato)"
    return c
