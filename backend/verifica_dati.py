"""Controlli di coerenza sulla base dati generata dal seed.

Uso:  python -m backend.verifica_dati
Esce con codice 1 se almeno un controllo fallisce.
"""
from __future__ import annotations

import sys

from backend.db import connect

CONTROLLI = {
    "giacenza diversa dalla somma dei movimenti": """
        SELECT g.articolo_codice, g.ubicazione_codice FROM giacenza g
        LEFT JOIN movimento_magazzino m
               ON m.articolo_codice = g.articolo_codice AND m.ubicazione_codice = g.ubicazione_codice
        GROUP BY g.articolo_codice, g.ubicazione_codice
        HAVING g.quantita != COALESCE(SUM(m.quantita), 0)""",
    "movimenti con saldo non nullo senza riga di giacenza": """
        SELECT articolo_codice, ubicazione_codice FROM movimento_magazzino m
        WHERE NOT EXISTS (SELECT 1 FROM giacenza g WHERE g.articolo_codice = m.articolo_codice
                                                    AND g.ubicazione_codice = m.ubicazione_codice)
        GROUP BY articolo_codice, ubicazione_codice HAVING SUM(quantita) != 0""",
    "carichi registrati diversi dalla quantita' ricevuta sull'ordine": """
        SELECT o.numero, r.articolo_codice FROM ordine_fornitore o
        JOIN riga_ordine_fornitore r ON r.ordine_id = o.id
        WHERE r.quantita_ricevuta != (
            SELECT COALESCE(SUM(m.quantita), 0) FROM movimento_magazzino m
            WHERE m.tipo = 'CARICO' AND m.riferimento = o.numero AND m.articolo_codice = r.articolo_codice)""",
    "ordini RICEVUTO con quantita' residua": """
        SELECT o.numero FROM ordine_fornitore o JOIN riga_ordine_fornitore r ON r.ordine_id = o.id
        WHERE o.stato = 'RICEVUTO' AND r.quantita_ricevuta < r.quantita_ordinata""",
    "ordini PARZIALE senza ricevimenti o gia' completi": """
        SELECT o.numero FROM ordine_fornitore o JOIN riga_ordine_fornitore r ON r.ordine_id = o.id
        WHERE o.stato = 'PARZIALE' GROUP BY o.id
        HAVING SUM(r.quantita_ricevuta) = 0 OR SUM(r.quantita_ricevuta) = SUM(r.quantita_ordinata)""",
    "trasferimenti non bilanciati": """
        SELECT riferimento FROM movimento_magazzino WHERE tipo = 'TRASFERIMENTO'
        GROUP BY riferimento HAVING SUM(quantita) != 0""",
    "ordini senza righe": """
        SELECT numero FROM ordine_fornitore o
        WHERE NOT EXISTS (SELECT 1 FROM riga_ordine_fornitore r WHERE r.ordine_id = o.id)""",
    "articoli senza ubicazione": """
        SELECT codice FROM articolo a
        WHERE NOT EXISTS (SELECT 1 FROM giacenza g WHERE g.articolo_codice = a.codice)""",
}


def main() -> int:
    conn = connect()
    falliti = 0
    for nome, sql in CONTROLLI.items():
        righe = conn.execute(sql).fetchall()
        esito = "OK " if not righe else "KO "
        print(f"[{esito}] {nome}" + (f"  ({len(righe)} casi, es. {tuple(righe[0])})" if righe else ""))
        falliti += bool(righe)
    print("\nTutti i controlli superati." if not falliti else f"\n{falliti} controlli falliti.")
    return 1 if falliti else 0


if __name__ == "__main__":
    sys.exit(main())
