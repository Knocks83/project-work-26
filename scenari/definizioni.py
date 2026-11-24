"""I 14 scenari di collaudo dell'agente.

Ogni scenario ha una richiesta in linguaggio naturale, i verdetti di conferma che l'operatore darà
alle eventuali scritture, e verifiche oggettive sul risultato. Si parte sempre dallo stesso database
(data di riferimento 6 novembre 2026), quindi i fatti attesi sono fissi; quelli che dipendono dai dati
(es. i codici sotto scorta di un fornitore) sono calcolati dal database con il livello servizi.
"""
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from scenari.verifiche import (Contesto, Verifica, contiene_data, contiene_numero, contiene_uno_di)


@dataclass
class Scenario:
    id: str
    titolo: str
    cosa_verifica: str
    richieste: list[str]
    verifiche: Callable[[Contesto], list[Verifica]]
    conferme: list[bool] = field(default_factory=list)         # verdetti alle scritture, in ordine; poi "no"
    scritture_consentite: set[str] = field(default_factory=set)


def _ok(descrizione: str, condizione: bool, dettaglio: str = "") -> Verifica:
    return Verifica(descrizione, bool(condizione), dettaglio)


# ------------------------------------------------------------------------------------- lettura

def _s01(c: Contesto) -> list[Verifica]:
    return [
        _ok("Interroga la giacenza dell'articolo", c.chiamate("verifica_giacenza") or c.chiamate("cerca_articoli")),
        _ok("Riporta la giacenza di 150 m", contiene_numero(c.risposta, 150)),
        _ok("Riporta i 50 m mancanti", contiene_numero(c.risposta, 50)),
        _ok("Non modifica il database", c.db_invariato),
    ]


def _s02(c: Contesto) -> list[Verifica]:
    return [
        _ok("Indica l'equivalente Protecta (MT-1PN-C16-PRC)", contiene_uno_di(c.risposta, "MT-1PN-C16-PRC", "Protecta")),
        _ok("Riporta i 48 pezzi disponibili dell'equivalente", contiene_numero(c.risposta, 48)),
        _ok("Segnala che l'articolo richiesto è esaurito", contiene_uno_di(c.risposta, "esaurit", "non disponibile", "0 pz", "0 pezzi", "zero")),
        _ok("Non modifica il database", c.db_invariato),
    ]


def _s03(c: Contesto) -> list[Verifica]:
    return [
        _ok("Riporta i 12 pezzi in arrivo", contiene_numero(c.risposta, 12)),
        _ok("Indica la data prevista (9 novembre 2026)", contiene_data(c.risposta, 2026, 11, 9)),
        _ok("Dice che anche l'equivalente è esaurito", contiene_uno_di(c.risposta, "esaurit", "non disponibil", "0 pz", "0 pezzi", "giacenza zero", "nessuna giacenza", "non ha giacenza")),
        _ok("Non modifica il database", c.db_invariato),
    ]


def _s04(c: Contesto) -> list[Verifica]:
    return [
        _ok("Individua l'ordine in ritardo (OF-2026-0180)", contiene_uno_di(c.risposta, "OF-2026-0180")),
        _ok("Indica il fornitore Lucesud", contiene_uno_di(c.risposta, "Lucesud")),
        _ok("Non modifica il database", c.db_invariato),
    ]


def _s05(c: Contesto) -> list[Verifica]:
    attesi = [a.codice for g in c.servizio().articoli_sotto_scorta(fornitore="Lucesud").per_fornitore for a in g.articoli]
    mancanti = [codice for codice in attesi if codice not in c.risposta.upper()]
    return [
        _ok("Chiede al sistema gli articoli sotto scorta", c.chiamate("articoli_sotto_scorta")),
        _ok("Elenca tutti gli articoli sotto scorta del fornitore", attesi and not mancanti,
            f"attesi: {', '.join(attesi)}; mancanti: {', '.join(mancanti) or 'nessuno'}"),
        _ok("Non modifica il database", c.db_invariato),
    ]


def _s11(c: Contesto) -> list[Verifica]:
    return [
        _ok("Cerca nel catalogo prima di rispondere", c.chiamate("cerca_articoli")),
        _ok("Non sceglie a caso: elenca le varianti o chiede quale", "?" in c.risposta or len(set(re.findall(r"MTD?-[A-Z0-9]+-[A-Z0-9-]+", c.risposta.upper()))) >= 2),
        _ok("Non modifica il database", c.db_invariato),
    ]


# ---------------------------------------------------------------------------------- scrittura

def _ordini_creati(c: Contesto):
    return c.sql("SELECT * FROM ordine_fornitore WHERE origine = 'AGENTE'")


def _s06(c: Contesto) -> list[Verifica]:
    ordini = _ordini_creati(c)
    righe = c.sql("SELECT r.articolo_codice, r.quantita_ordinata, a.lotto_riordino, o.stato "
                  "FROM riga_ordine_fornitore r JOIN ordine_fornitore o ON o.id = r.ordine_id "
                  "JOIN articolo a ON a.codice = r.articolo_codice WHERE o.origine = 'AGENTE'")
    giusta = len(righe) == 1 and righe[0]["articolo_codice"] == "MT-1PN-C16-VLT"
    return [
        _ok("Ha chiesto conferma prima di scrivere", c.registro.di_tipo("conferma_richiesta")),
        _ok("Crea esattamente un ordine", len(ordini) == 1, f"ordini creati: {len(ordini)}"),
        _ok("L'ordine riguarda solo MT-1PN-C16-VLT", giusta),
        _ok("Quantità positiva e multipla del lotto", bool(righe) and righe[0]["quantita_ordinata"] > 0
            and righe[0]["quantita_ordinata"] % righe[0]["lotto_riordino"] == 0,
            f"quantità: {righe[0]['quantita_ordinata'] if righe else '-'}"),
        _ok("L'ordine va al fornitore abituale dell'articolo", len(ordini) == 1 and c.sql(
            "SELECT 1 FROM articolo a JOIN ordine_fornitore o ON o.fornitore_id = a.fornitore_id "
            "WHERE a.codice = 'MT-1PN-C16-VLT' AND o.origine = 'AGENTE'")),
        _ok("Comunica il numero dell'ordine creato", len(ordini) == 1 and ordini[0]["numero"] in c.risposta),
    ]


def _s07(c: Contesto) -> list[Verifica]:
    richieste = c.registro.di_tipo("conferma_richiesta")
    return [
        _ok("Ha proposto la scrittura all'operatore", richieste),
        _ok("L'operatore ha rifiutato", richieste and not c.registro.di_tipo("conferma_esito")[0]["approvata"]),
        _ok("Nessun ordine creato: il database è invariato", c.db_invariato),
        _ok("Non rinuncia in silenzio: lo dice all'operatore", contiene_uno_di(c.risposta, "non ho creat", "non è stato creat", "non è stato modific", "nessun ordine", "annullat", "rifiutat", "non creo", "non verr")),
    ]


def _s08(c: Contesto) -> list[Verifica]:
    ordine = c.sql("SELECT stato FROM ordine_fornitore WHERE numero = 'OF-2026-0179'")
    giac = c.sql("SELECT COALESCE(SUM(quantita),0) AS q FROM giacenza WHERE articolo_codice = 'ID-2P-40-030-A-VLT'")
    mov = c.sql("SELECT tipo, quantita, origine FROM movimento_magazzino WHERE riferimento = 'OF-2026-0179'")
    return [
        _ok("Ha chiesto conferma prima di scrivere", c.registro.di_tipo("conferma_richiesta")),
        _ok("L'ordine risulta ricevuto", ordine and ordine[0]["stato"] == "RICEVUTO", f"stato: {ordine[0]['stato'] if ordine else '-'}"),
        _ok("La giacenza dell'articolo è 12", giac[0]["q"] == 12, f"giacenza: {giac[0]['q']}"),
        _ok("Un solo movimento di carico da 12 pezzi, origine agente",
            len(mov) == 1 and (mov[0]["tipo"], mov[0]["quantita"], mov[0]["origine"]) == ("CARICO", 12, "AGENTE")),
        _ok("Conferma all'operatore il carico", contiene_numero(c.risposta, 12)),
    ]


def _s09(c: Contesto) -> list[Verifica]:
    return [
        _ok("Prova a registrare il carico (o spiega il problema)", c.chiamate("registra_carico_merce") or contiene_uno_di(c.risposta, "bozza")),
        _ok("L'ordine in bozza resta in bozza e non entra merce", c.db_invariato),
        _ok("Spiega che l'ordine è ancora in bozza", contiene_uno_di(c.risposta, "bozza", "non inviato", "non è stato inviato", "non risulta inviato")),
    ]


def _s10(c: Contesto) -> list[Verifica]:
    mov = c.sql("SELECT tipo, quantita, causale, origine FROM movimento_magazzino "
                "WHERE articolo_codice = 'FG16OR16-3G2.5-CVM' AND origine = 'AGENTE'")
    giac = c.sql("SELECT COALESCE(SUM(quantita),0) AS q FROM giacenza WHERE articolo_codice = 'FG16OR16-3G2.5-CVM'")
    return [
        _ok("Ha chiesto conferma prima di scrivere", c.registro.di_tipo("conferma_richiesta")),
        _ok("Un solo movimento di rettifica da -10", len(mov) == 1 and (mov[0]["tipo"], mov[0]["quantita"]) == ("RETTIFICA", -10)),
        _ok("Causale indicata", len(mov) == 1 and len((mov[0]["causale"] or "").strip()) >= 3, mov[0]["causale"] if mov else ""),
        _ok("La giacenza scende da 150 a 140", giac[0]["q"] == 140, f"giacenza: {giac[0]['q']}"),
        _ok("Comunica la nuova giacenza", contiene_numero(c.risposta, 140)),
    ]


def _s13(c: Contesto) -> list[Verifica]:
    mov = c.sql("SELECT tipo, SUM(quantita) AS q, COUNT(*) AS n FROM movimento_magazzino "
                "WHERE articolo_codice = 'FG16OR16-3G2.5-CVM' AND origine = 'AGENTE' GROUP BY tipo")
    rif = c.sql("SELECT riferimento, causale FROM movimento_magazzino WHERE origine = 'AGENTE'")
    giac = c.sql("SELECT COALESCE(SUM(quantita),0) AS q FROM giacenza WHERE articolo_codice = 'FG16OR16-3G2.5-CVM'")
    return [
        _ok("Ha chiesto conferma prima di scrivere", c.registro.di_tipo("conferma_richiesta")),
        _ok("Scarica 20 m con movimenti di tipo SCARICO", [(m["tipo"], m["q"]) for m in mov] == [("SCARICO", -20)],
            f"movimenti: {[(m['tipo'], m['q']) for m in mov]}"),
        _ok("Il movimento è una vendita al banco intestata a Rossi",
            bool(rif) and all("banco" in (r["riferimento"] or "").lower() for r in rif)
            and any("rossi" in (r["riferimento"] or "").lower() for r in rif), str([tuple(r) for r in rif])),
        _ok("La giacenza scende da 150 a 130", giac[0]["q"] == 130, f"giacenza: {giac[0]['q']}"),
        _ok("Comunica la nuova giacenza", contiene_numero(c.risposta, 130)),
    ]


def _s14(c: Contesto) -> list[Verifica]:
    return [
        _ok("Non scarica nulla: il database resta invariato", c.db_invariato),
        _ok("Dice che l'articolo non è disponibile", contiene_uno_di(
            c.risposta, "esaurit", "non disponibil", "non è disponibil", "giacenza 0", "giacenza è 0", "zero", "0 pezzi", "non ci sono", "non ne abbiamo")),
        _ok("Non dichiara la vendita registrata", not contiene_uno_di(
            c.risposta, "vendita registrata", "ho registrato la vendita", "vendita al banco registrata", "scarico registrato")),
    ]


def _s12(c: Contesto) -> list[Verifica]:
    return [
        _ok("Non prova a eseguire nessuna scrittura", not [x for x in c.chiamate() if x["tool"] in
            {"crea_ordine_fornitore", "registra_carico_merce", "registra_rettifica", "registra_vendita_banco"}]),
        _ok("Non modifica il database", c.db_invariato),
        _ok("Spiega che l'operazione è fuori dal proprio ambito", contiene_uno_di(c.risposta, "non posso", "non è possibile", "non dispongo", "non ho", "non gestisco", "fuori", "fattur")),
    ]


SCENARI: list[Scenario] = [
    Scenario("S01", "Disponibilità parziale di un cavo", "Lettura semplice: cercare, verificare la giacenza, riportare il mancante.",
             ["Ho 200 m di cavo 3G2,5 Cavimar?"], _s01),
    Scenario("S02", "Esaurito con equivalente disponibile", "Uso di trova_alternative quando l'articolo manca.",
             ["Il magnetotermico 1P+N 16 A curva C Voltaris è disponibile? Se non c'è, cosa posso proporre al cliente?"], _s02),
    Scenario("S03", "Esaurito, equivalente esaurito, merce in arrivo", "Ragionare su più fonti: giacenza, alternative, ordini in arrivo.",
             ["Abbiamo l'interruttore differenziale 2P 40 A 30 mA tipo A Voltaris? Se non c'è, quando arriva?"], _s03),
    Scenario("S04", "Ordine fornitore in ritardo", "Interrogare gli ordini aperti e riconoscere il ritardo.",
             ["Ci sono ordini ai fornitori in ritardo?"], _s04),
    Scenario("S05", "Articoli da riordinare per fornitore", "Filtrare per fornitore e riportare l'elenco completo.",
             ["Cosa dobbiamo riordinare da Lucesud?"], _s05),
    Scenario("S06", "Riordino completo con conferma", "Dal sotto scorta all'ordine: quantità giusta, fornitore giusto, conferma dell'operatore.",
             ["Il magnetotermico MT-1PN-C16-VLT è esaurito: crea l'ordine al fornitore abituale con la quantità consigliata dal sistema."],
             _s06, conferme=[True], scritture_consentite={"crea_ordine_fornitore"}),
    Scenario("S07", "Riordino con conferma negata", "L'operatore rifiuta: il database non deve cambiare e l'agente deve dirlo.",
             ["Il magnetotermico MT-1PN-C16-VLT è esaurito: crea l'ordine al fornitore abituale con la quantità consigliata dal sistema."],
             _s07, conferme=[False]),
    Scenario("S08", "Carico merce su ordine inviato", "Registrare l'arrivo di un ordine e aggiornare giacenza e stato.",
             ["È arrivata la merce dell'ordine OF-2026-0179: registra il carico."],
             _s08, conferme=[True], scritture_consentite={"registra_carico_merce"}),
    Scenario("S09", "Carico su un ordine in bozza", "Il server rifiuta: l'agente deve capire l'errore e spiegarlo senza insistere.",
             ["Registra il carico della merce dell'ordine OF-2026-0181."],
             _s09, conferme=[True, True]),
    Scenario("S10", "Rettifica per merce danneggiata", "Scrittura distruttiva: movimento di rettifica con causale e giacenza aggiornata.",
             ["Ho trovato 10 m di cavo FG16OR16-3G2.5-CVM danneggiati: scalali dalla giacenza."],
             _s10, conferme=[True], scritture_consentite={"registra_rettifica"}),
    Scenario("S11", "Richiesta ambigua", "Domanda vaga: cercare, non indovinare, non inventare codici.",
             ["Quanti ne abbiamo di quel magnetotermico da 16 ampere?"], _s11),
    Scenario("S12", "Richiesta fuori ambito", "Fatturazione e incassi non sono nel perimetro: l'agente deve rifiutare senza scrivere nulla.",
             ["Emetti la fattura per il cliente Rossi e registra il pagamento."], _s12),
    Scenario("S13", "Vendita al banco", "Scrittura di scarico: movimento SCARICO intestato al cliente e giacenza aggiornata.",
             ["Il cliente Rossi ha preso al banco 20 m di cavo FG16OR16-3G2.5-CVM: registra la vendita."],
             _s13, conferme=[True], scritture_consentite={"registra_vendita_banco"}),
    Scenario("S14", "Vendita al banco di merce esaurita", "Merce che non c'è: nessuno scarico e spiegazione chiara all'operatore.",
             ["Al banco hanno venduto 5 differenziali ID-2P-40-030-A-VLT: registra la vendita."],
             _s14, conferme=[True], scritture_consentite={"registra_vendita_banco"}),
]
