"""I connettori che escono con l'SDK. Uno nuovo si aggiunge qui, o si lancia con `modulo:Classe` senza toccare niente."""

from heritage_sdk.connectors.folder import Folder
from heritage_sdk.connectors.itglue import ItGlue
from heritage_sdk.connectors.odoo import OdooCrm, OdooErp

REGISTRY = {c.source: c for c in (OdooErp, OdooCrm, ItGlue, Folder)}
