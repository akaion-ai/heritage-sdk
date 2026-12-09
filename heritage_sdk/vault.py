"""La strada inversa: le schede confermate di Heritage scritte in un vault Obsidian, una nota per scheda.

Finiscono in `<vault>/Heritage/`, con autore e sapere come collegamenti `[[…]]`: così nel grafo di Obsidian una
scheda sta accanto agli appunti di chi l'ha insegnata. Si rilancia senza danni: ogni nota viene riscritta, e una
scheda non più confermata resta dov'è finché non la togli tu (Heritage non cancella file dal tuo computer).
"""

import re
from pathlib import Path

from heritage_sdk.client import Heritage

SECTIONS = (("contesto", "Quando serve"), ("segnali", "Cosa guardare"), ("passi", "Passi"), ("parametri", "Parametri"),
            ("attrezzi", "Attrezzi"), ("tempi", "Tempi"), ("errori", "Errori da evitare"), ("trucchi", "Trucchi"),
            ("verifica", "Come si verifica"))


def _name(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", title).strip()[:120] or "scheda"


def note(card: dict) -> str:
    out = ["---", "heritage: scheda", f"stato: {card['stato']}", "---", f"# {card['titolo']}", ""]
    if card.get("autore"):
        out.append(f"Insegnata da [[{card['autore']}]]" + (f" · sapere: [[{card['sapere']}]]" if card.get("sapere") else ""))
        out.append("")
    for key, label in SECTIONS:
        v = card.get(key)
        if not v:
            continue
        out.append(f"## {label}")
        if isinstance(v, str):
            out.append(v)
        else:
            for i, x in enumerate(v, 1):
                out.append(f"- **{x['nome']}**: {x['valore']}" if isinstance(x, dict) else f"{i}. {x}" if key == "passi" else f"- {x}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


async def export(heritage: Heritage, vault: str | Path) -> dict:
    root = Path(vault)
    if not root.is_dir():
        raise FileNotFoundError(f"il vault non c'è: {root}")
    cards = [c for c in (await heritage.map()).get("schede", []) if c.get("stato") == "confermata"]
    folder = root / "Heritage"
    folder.mkdir(exist_ok=True)
    for c in cards:
        (folder / f"{_name(c['titolo'])}.md").write_text(note(c), encoding="utf-8")
    return {"scritte": len(cards), "cartella": str(folder)}
