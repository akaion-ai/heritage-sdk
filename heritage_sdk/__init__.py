"""SDK di Heritage: tutto quello che serve per attaccare un sistema alla porta pubblica."""

from heritage_sdk.client import Heritage, HeritageError, verify_signature
from heritage_sdk.connector import Checkpoint, Connector, run
from heritage_sdk.facts import Customer, Document, Fact, MachineEvent, Person, Work

__all__ = ["Heritage", "HeritageError", "verify_signature", "Checkpoint", "Connector", "run",
           "Customer", "Document", "Fact", "MachineEvent", "Person", "Work"]
__version__ = "0.1.0"
