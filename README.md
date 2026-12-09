# Heritage SDK

Collega un sistema a [Heritage](https://heritage.akaion.com): il gestionale, il CRM, il documentale, una macchina, o
uno strumento che non abbiamo mai visto. Licenza Apache-2.0: lo usi, lo modifichi, ci costruisci sopra.

Heritage raccoglie il sapere che sta nella testa delle persone. I sistemi dell'azienda gli dicono **chi c'è**, **cosa
si fa e quanto spesso**, **per chi**, **cosa è già scritto** e **cosa succede alle macchine**. Niente altro entra, e
tutto entra dalla stessa porta: `POST /api/v1/port/facts`, che questo pacchetto impacchetta.

## Installare

```bash
pip install git+https://github.com/akaion-ai/heritage-sdk
```

Serve Python 3.11 o più recente; l'unica dipendenza è `httpx`.

## I cinque fatti

| Classe         | Cos'è                                   | Cosa ne fa Heritage                                       |
|----------------|-----------------------------------------|-----------------------------------------------------------|
| `Document`     | una procedura, una pagina, un appunto   | lo conserva; letto dal modello diventa saperi *proposti*  |
| `Person`       | una persona dall'HR                     | la aggiunge o ne aggiorna ruolo, anzianità, pensione      |
| `Work`         | un lavoro svolto (commessa, intervento) | ricalcola quanto spesso serve ogni sapere                 |
| `Customer`     | un cliente                              | lo tiene come contesto                                    |
| `MachineEvent` | un'anomalia di macchina                 | richiama la scheda con quella firma, o fa una domanda     |

Tre regole, garantite dal server e non dalla buona volontà di chi scrive il connettore:

1. **Idempotente.** Ogni fatto ha un `ref`, il suo id nel sistema d'origine. Rimandarlo aggiorna, non duplica.
2. **Proposta, mai sentenza.** Da qui non si conferma una scheda e non si tocca un sapere confermato.
3. **Ripresa.** Il punto da cui ripartire (`Checkpoint`) si salva in Heritage insieme al lotto: il connettore non
   tiene stato su disco, e dopo un'interruzione riparte dall'ultimo lotto davvero entrato.

## Un connettore in venti righe

```python
from heritage_sdk import Checkpoint, Connector, Work

class Interventi(Connector):
    source = "interventi"            # minuscole, cifre, trattini
    name = "Registro interventi"

    async def pull(self, cursor):
        for riga in leggi_interventi(dopo=cursor):          # il tuo codice
            yield Work(ref=str(riga.id), name=riga.lavorazione, date=riga.data, person=riga.tecnico)
            yield Checkpoint(riga.modificato)                # «fin qui è tutto uscito»
```

```bash
export HERITAGE_URL=https://heritage.akaion.com     # o l'indirizzo del server in azienda
export HERITAGE_KEY=hrt_...                         # Collegamenti › chiave con permesso «dati»
python -m heritage_sdk run mio_pacchetto.interventi:Interventi --dry-run   # legge e conta, non manda niente
python -m heritage_sdk run mio_pacchetto.interventi:Interventi             # un giro: mettilo in un cron
```

Le credenziali del tuo sistema restano nel processo del connettore. A Heritage arrivano solo i fatti.

## I connettori che escono con l'SDK

| Nome       | Sistema                 | Cosa porta                                   | Variabili                                                          |
|------------|-------------------------|----------------------------------------------|--------------------------------------------------------------------|
| `odoo-erp` | Odoo, gestionale        | ordini di lavoro finiti, fogli ore, dipendenti | `ODOO_URL` `ODOO_DB` `ODOO_USER` `ODOO_API_KEY`                  |
| `odoo-crm` | Odoo, CRM               | aziende clienti, opportunità vinte           | le stesse                                                          |
| `itglue`   | IT Glue                 | organizzazioni e documenti; mai password     | `ITGLUE_API_KEY` `ITGLUE_URL` (`ITGLUE_ORGS` `ITGLUE_FLEXIBLE_TYPES`) |
| `cartella` | una cartella .md / .txt | un documento per file                        | `FOLDER_PATH` (`FOLDER_NAME`)                                      |

`python -m heritage_sdk list` li elenca. Sono scritti con le stesse classi che usi tu: sono anche gli esempi.

Stato onesto: tutti e quattro hanno i test contro sistemi finti e contro un Heritage vero. `odoo-erp` e `odoo-crm`
sono stati provati anche contro un Odoo 18.0 vero, in locale, non ancora contro quello di un cliente. `itglue` **non è
ancora stato provato contro un IT Glue vero**: è scritto sulla documentazione ufficiale. Odoo parla JSON-RPC, che Odoo toglie con
la versione 22: prima di allora va aggiunto `/json/2`.

## Leggere e ascoltare

```python
from heritage_sdk import Heritage, verify_signature

async with Heritage(url, key) as h:
    await h.whoami()                  # azienda, permesso della chiave, contratto
    await h.map()                     # la Mappa Heritage: luoghi, flussi, persone, saperi
    await h.search("cambio stampo")   # le schede, con le fonti
    await h.events(after=ultimo_id)   # card.confirmed, topic.at_risk, question.opened
```

Gli stessi eventi arrivano anche come webhook (si registra in Collegamenti). Ogni invio è firmato:

```python
ok = verify_signature(segreto, request.headers["X-Heritage-Signature"], corpo_grezzo)
```

In ordine, almeno una volta: usa `id` per scartare i doppioni.

## Permessi delle chiavi

`leggi` (mappa, schede, eventi) · `dati` (in più: far entrare fatti) · `scrivi` (in più: gli strumenti MCP che
modificano il gemello). Un connettore usa `dati`.

## Sviluppo

```bash
uv run pytest          # i test dell'SDK, senza rete
```
