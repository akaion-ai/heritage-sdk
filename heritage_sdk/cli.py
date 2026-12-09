"""`python -m heritage_sdk run <connettore>`: un giro di sincronizzazione, da mettere in un cron o in un job.

La configurazione arriva dalle variabili d'ambiente: HERITAGE_URL e HERITAGE_KEY (una chiave con permesso «dati»), più
quelle del connettore. Le credenziali del sistema esterno restano in questo processo: a Heritage arrivano solo i fatti.
"""

import argparse
import asyncio
import importlib
import json
import logging
import sys

import httpx

from heritage_sdk.client import Heritage, HeritageError
from heritage_sdk.connector import ConfigError, Connector, env, run
from heritage_sdk import sim, vault
from heritage_sdk.connectors import REGISTRY


def find(name: str) -> type[Connector]:
    if name in REGISTRY:
        return REGISTRY[name]
    if ":" in name:  # un connettore di terzi: pacchetto.modulo:Classe
        mod, cls = name.split(":", 1)
        return getattr(importlib.import_module(mod), cls)
    raise ConfigError(f"connettore sconosciuto: {name}. Ci sono: {', '.join(REGISTRY)}; oppure modulo:Classe")


async def _main(a) -> dict:
    if a.cmd == "list":
        return {k: (c.__doc__ or sys.modules[c.__module__].__doc__ or c.name).strip().splitlines()[0]
                for k, c in REGISTRY.items()}
    if a.cmd == "whoami":
        async with Heritage(env("HERITAGE_URL"), env("HERITAGE_KEY")) as h:
            return await h.whoami()
    if a.cmd == "demo":  # tutti i sistemi simulati, uno dopo l'altro
        names = a.only or list(sim.SIMULATORS)
        if a.dry_run:
            return {n: await run(sim.simulated(n), None, dry_run=True) for n in names}
        async with Heritage(env("HERITAGE_URL"), env("HERITAGE_KEY")) as h:
            return {n: await run(sim.simulated(n), h, read_documents=a.read_documents) for n in names}
    if a.cmd == "vault":
        async with Heritage(env("HERITAGE_URL"), env("HERITAGE_KEY")) as h:
            return await vault.export(h, a.path)
    connector = sim.simulated(a.connector) if a.simulate else find(a.connector).from_env()
    if a.dry_run:
        return await run(connector, None, dry_run=True)
    async with Heritage(env("HERITAGE_URL"), env("HERITAGE_KEY")) as h:
        return await run(connector, h, batch=a.batch, read_documents=a.read_documents)


def main() -> None:
    p = argparse.ArgumentParser(prog="heritage-sdk", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="i connettori disponibili")
    sub.add_parser("whoami", help="controlla indirizzo e chiave di Heritage")
    r = sub.add_parser("run", help="un giro di sincronizzazione")
    r.add_argument("connector", help="nome (vedi list) oppure modulo:Classe")
    r.add_argument("--batch", type=int, default=200)
    r.add_argument("--read-documents", action="store_true",
                   help="fa leggere subito al modello i documenti nuovi (una chiamata al modello per documento)")
    r.add_argument("--dry-run", action="store_true", help="legge il sistema e conta, senza mandare niente a Heritage")
    r.add_argument("--simulate", action="store_true",
                   help="al posto del sistema vero risponde la sua copia simulata: niente credenziali, dati inventati")
    d = sub.add_parser("demo", help="un'azienda inventata intera: tutti i connettori contro i loro sistemi simulati")
    d.add_argument("--only", nargs="+", metavar="CONNETTORE", help="solo questi")
    d.add_argument("--read-documents", action="store_true")
    d.add_argument("--dry-run", action="store_true")
    v = sub.add_parser("vault", help="scrive le schede confermate in un vault Obsidian (cartella Heritage/)")
    v.add_argument("path", help="la cartella del vault")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # una riga per richiesta è rumore
    try:
        print(json.dumps(asyncio.run(_main(a)), ensure_ascii=False, indent=2))
    except (ConfigError, HeritageError, httpx.HTTPError, OSError) as e:
        print(f"errore: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:  # gli errori del sistema esterno (es. OdooError) escono puliti, senza traccia
        print(f"errore: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
