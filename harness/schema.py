"""Semplificazione degli schemi JSON dei tool prima di mandarli al modello.

Gli schemi generati da pydantic usano `$defs`/`$ref`, `anyOf` con `null` e `title` ovunque. Sono
corretti ma lunghi (costano token a ogni richiesta) e i modelli piccoli, o alcuni fornitori, gestiscono
male i riferimenti. Qui si producono schemi equivalenti e più compatti:
  - i `$ref` sono sostituiti dal contenuto della definizione;
  - `anyOf: [X, null]` diventa `X` (l'opzionalità è già espressa dall'assenza in `required`);
  - i `title` automatici e i `default: null` sono eliminati.
  - con `ammetti_null=True` i parametri opzionali restano nullabili (`"type": ["string", "null"]`).
    Serve ai fornitori che convalidano le chiamate sul proprio server contro lo schema inviato (Groq):
    molti modelli scrivono `null` per un filtro che non vogliono usare, e senza questo la chiamata
    verrebbe respinta con un errore 400 prima ancora di arrivare all'harness.
La validazione dell'harness usa sempre lo schema originale: questo è solo ciò che vede il modello.
"""


def semplifica_schema(schema: dict, ammetti_null: bool = False) -> dict:
    definizioni = schema.get("$defs", {})

    def risolvi(nodo, visitati: tuple = ()):
        if isinstance(nodo, list):
            return [risolvi(x, visitati) for x in nodo]
        if not isinstance(nodo, dict):
            return nodo
        if "$ref" in nodo:
            nome = nodo["$ref"].split("/")[-1]
            if nome in visitati or nome not in definizioni:   # ricorsione o riferimento ignoto: non espandibile
                return {k: v for k, v in nodo.items() if k != "$ref"}
            resto = {k: v for k, v in nodo.items() if k != "$ref"}
            return risolvi({**definizioni[nome], **resto}, visitati + (nome,))
        if "anyOf" in nodo:
            non_null = [x for x in nodo["anyOf"] if x.get("type") != "null"]
            if len(non_null) == 1 and len(non_null) < len(nodo["anyOf"]):
                resto = {k: v for k, v in nodo.items() if k != "anyOf"}
                interno = risolvi({**non_null[0], **resto}, visitati)
                if ammetti_null and isinstance(interno.get("type"), str):
                    interno = {**interno, "type": [interno["type"], "null"]}
                return interno
        risultato = {}
        for chiave, valore in nodo.items():
            if chiave in ("$defs", "title") or (chiave == "default" and valore is None):
                continue
            if chiave == "properties":   # qui le chiavi sono nomi di parametri, anche se si chiamano "title"
                risultato[chiave] = {nome: risolvi(v, visitati) for nome, v in valore.items()}
            else:
                risultato[chiave] = risolvi(valore, visitati)
        return risultato

    return risolvi(schema)
