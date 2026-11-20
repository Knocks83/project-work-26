"""Registro strutturato dell'esecuzione: una riga JSON per evento (formato JSON Lines).

Ogni evento ha: ts (ISO 8601), sessione, seq (progressivo), turno, tipo e dati specifici.
Tipi usati dall'agente:
  sessione_avviata, turno_avviato, richiesta_modello, risposta_modello, errore_provider,
  chiamata_tool, tool_non_valido, conferma_richiesta, conferma_esito, risultato_tool,
  server_non_disponibile, stop, turno_concluso.
"""
import json
import uuid
from datetime import datetime
from pathlib import Path


class Registro:
    def __init__(self, percorso: Path | None = None):
        self.sessione = uuid.uuid4().hex[:8]
        self.percorso = percorso
        self.eventi: list[dict] = []
        self.turno = 0
        self.osservatore = None   # funzione chiamata a ogni evento (es. per mostrare avvisi a video)
        self._seq = 0
        if percorso is not None:
            percorso.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def in_cartella(cls, cartella: Path) -> "Registro":
        """Registro su file `AAAAMMGG-HHMMSS_<sessione>.jsonl` nella cartella indicata."""
        r = cls(None)
        r.percorso = Path(cartella) / f"{datetime.now():%Y%m%d-%H%M%S}_{r.sessione}.jsonl"
        r.percorso.parent.mkdir(parents=True, exist_ok=True)
        return r

    def evento(self, tipo: str, **dati) -> dict:
        self._seq += 1
        record = {"ts": datetime.now().isoformat(timespec="milliseconds"), "sessione": self.sessione,
                  "seq": self._seq, "turno": self.turno, "tipo": tipo, **dati}
        self.eventi.append(record)
        if self.osservatore is not None:
            self.osservatore(record)
        if self.percorso is not None:
            with open(self.percorso, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        return record

    def di_tipo(self, tipo: str) -> list[dict]:
        return [e for e in self.eventi if e["tipo"] == tipo]
