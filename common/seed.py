"""Load the synthetic seed fixtures (data/seed/*.json) a service uses to initialise its OWN database."""
import json

from .config import ROOT


def load_seed(name: str):
    p = ROOT / "data" / "seed" / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else []
