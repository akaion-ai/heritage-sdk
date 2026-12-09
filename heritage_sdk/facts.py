"""I sei fatti che entrano in Heritage. `ref` è l'id nel sistema d'origine: rimandare lo stesso `ref` aggiorna,
non duplica. Le stringhe troppo lunghe si tagliano qui, così un campo sporco non fa rifiutare un lotto intero."""

from dataclasses import asdict, dataclass, field


@dataclass
class Fact:
    ref: str
    type = ""
    _max = {}

    def wire(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if v not in (None, "")}
        for k, n in ({"ref": 200} | self._max).items():
            if isinstance(d.get(k), str):
                d[k] = d[k][:n]
        return {"type": self.type} | d


@dataclass
class Document(Fact):
    """Una procedura, una pagina, un appunto. Heritage lo conserva; letto dal modello diventa saperi proposti."""
    title: str = ""
    text: str = ""
    url: str = ""
    folder: str = ""
    updated_at: str = ""
    type = "document"
    _max = {"title": 300, "text": 200_000, "url": 1000, "folder": 300, "updated_at": 40}


@dataclass
class Person(Fact):
    name: str = ""
    role: str = ""
    years_in_company: float | None = None
    retire_in_years: float | None = None
    retire_on: str | None = None  # AAAA-MM-GG
    badge: str = ""
    type = "person"
    _max = {"name": 120, "role": 160, "badge": 80}


@dataclass
class Work(Fact):
    """Un lavoro svolto. `name` è la lavorazione: è il nome che Heritage abbina ai saperi."""
    name: str = ""
    date: str = ""  # AAAA-MM-GG
    hours: float | None = None
    order: str = ""
    person: str = ""
    place: str = ""
    type = "work"
    _max = {"name": 300, "order": 120, "person": 120, "place": 120}


@dataclass
class Customer(Fact):
    name: str = ""
    sector: str = ""
    city: str = ""
    type = "customer"
    _max = {"name": 200, "sector": 120, "city": 120}


@dataclass
class MachineEvent(Fact):
    machine: str = ""
    values: dict[str, float] = field(default_factory=dict)
    message: str = ""
    type = "machine_event"
    _max = {"machine": 80, "message": 300}


@dataclass
class Metric(Fact):
    """Un numero dell'azienda in un periodo (fatturato del mese, clienti acquisiti…). Heritage ne tiene la serie nel
    tempo. `period` è AAAA, AAAA-MM o AAAA-MM-GG; rimandare lo stesso `ref` corregge il valore."""
    name: str = ""
    value: float = 0.0
    unit: str = ""
    period: str = ""
    type = "metric"
    _max = {"name": 120, "unit": 20}

    def wire(self) -> dict:
        return super().wire() | {"value": self.value}  # zero è un valore, non un campo vuoto
