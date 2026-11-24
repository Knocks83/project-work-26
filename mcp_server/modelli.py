"""Modelli dei dati scambiati con l'agente (ingresso e uscita dei tool).

Le classi derivano da Pydantic: il server MCP ne ricava automaticamente gli schemi JSON
di ingresso e di uscita che documentano ciascun tool.
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_serializer



class Compatto(BaseModel):
    """Base dei modelli di uscita: i campi senza valore (null) non compaiono nel JSON.

    Ogni carattere inviato al modello costa token a ogni passo del turno; un campo assente
    vuol dire "nessun valore" (es. nessuna quantità suggerita, nessuna nota).
    """

    @model_serializer(mode="wrap")
    def _senza_null(self, gestore):
        dati = gestore(self)
        return {k: v for k, v in dati.items() if v is not None}


StatoScorta = Literal["OK", "SOTTO_SCORTA", "ESAURITO"]
StatoOrdine = Literal["BOZZA", "INVIATO", "PARZIALE", "RICEVUTO", "ANNULLATO"]


# ---------------------------------------------------------------------------
# Ingresso
# ---------------------------------------------------------------------------
class RigaRichiesta(BaseModel):
    """Una riga di ordine o di carico: articolo e quantità."""

    codice_articolo: str = Field(description="Codice dell'articolo, es. 'MT-1PN-C16-VLT'.")
    quantita: int = Field(description="Quantità nell'unità di misura dell'articolo (pezzi, metri, confezioni).")


# ---------------------------------------------------------------------------
# cerca_articoli
# ---------------------------------------------------------------------------
class ArticoloTrovato(Compatto):
    codice: str
    descrizione: str
    categoria: str
    unita_misura: str = Field(description="PZ = pezzi, M = metri, CF = confezioni.")
    giacenza: int = Field(description="Quantità totale a magazzino, somma delle ubicazioni.")
    stato_scorta: StatoScorta


class RisultatoRicerca(Compatto):
    totale_trovati: int
    mostrati: int
    articoli: list[ArticoloTrovato]
    suggerimento: Optional[str] = Field(default=None, description="Indicazioni se i risultati sono troppi o nulli.")


# ---------------------------------------------------------------------------
# verifica_giacenza
# ---------------------------------------------------------------------------
class UbicazioneGiacenza(Compatto):
    ubicazione: str = Field(description="Formato zona-scaffale-ripiano; la zona R è la riserva.")
    quantita: int


class OrdineInArrivo(Compatto):
    numero: str
    fornitore: str
    stato: StatoOrdine
    quantita_residua: int = Field(description="Quantità ordinata e non ancora ricevuta.")
    data_consegna_prevista: str = Field(description="Data ISO AAAA-MM-GG.")
    in_ritardo: bool = Field(description="True se la data prevista è già passata.")


class Disponibilita(Compatto):
    quantita_richiesta: int
    disponibile: bool
    mancante: int = Field(description="Quantità che manca per coprire la richiesta (0 se disponibile).")


class Giacenza(Compatto):
    codice: str
    descrizione: str
    unita_misura: str
    giacenza_totale: int
    ubicazioni: list[UbicazioneGiacenza]
    scorta_minima: int
    stato_scorta: StatoScorta
    in_arrivo_totale: int = Field(description="Somma delle quantità residue sugli ordini inviati o parziali.")
    ordini_in_arrivo: list[OrdineInArrivo]
    fornitore_abituale: str = Field(description="Fornitore da cui l'articolo si riordina di norma.")
    lotto_riordino: int = Field(description="L'articolo si ordina solo in multipli di questa quantità.")
    quantita_suggerita: Optional[int] = Field(
        default=None, description="Quantità di riordino consigliata (multiplo del lotto). Presente solo se l'articolo è "
                                  "sotto scorta anche contando la merce già in arrivo.")
    richiesta: Optional[Disponibilita] = Field(default=None, description="Presente solo se è stata indicata una quantità.")


# ---------------------------------------------------------------------------
# trova_alternative
# ---------------------------------------------------------------------------
class Alternativa(Compatto):
    codice: str
    descrizione: str
    produttore: str
    unita_misura: str
    giacenza: int
    in_arrivo: int
    prezzo_acquisto: float = Field(description="Euro per unità di misura.")
    copre_richiesta: Optional[bool] = Field(default=None, description="Solo se è stata indicata una quantità.")


class RisultatoAlternative(Compatto):
    articolo: str = Field(description="Codice dell'articolo di partenza.")
    giacenza_articolo: int
    alternative: list[Alternativa] = Field(description="Equivalenti tecnici, i più disponibili per primi.")
    nota: str


# ---------------------------------------------------------------------------
# articoli_sotto_scorta
# ---------------------------------------------------------------------------
class ArticoloDaRiordinare(Compatto):
    codice: str
    descrizione: str
    unita_misura: str
    giacenza: int = Field(description="0 = esaurito.")
    scorta_minima: int
    in_arrivo: Optional[int] = Field(default=None, description="Merce già ordinata e in arrivo. Assente = nessuna.")
    quantita_suggerita: int = Field(description="Multiplo del lotto che riporta la posizione a circa il doppio della scorta minima.")


class GruppoFornitore(Compatto):
    fornitore: str
    lead_time_giorni: int
    articoli: list[ArticoloDaRiordinare]


class RiepilogoSottoScorta(Compatto):
    totale_articoli: int = Field(description="Quanti articoli rispondono ai filtri (anche oltre quelli mostrati).")
    mostrati: int
    nota: Optional[str] = Field(default=None, description="Presente solo se l'elenco è stato limitato.")
    per_fornitore: list[GruppoFornitore]


# ---------------------------------------------------------------------------
# ordini fornitore
# ---------------------------------------------------------------------------
class RigaOrdine(Compatto):
    codice_articolo: str
    descrizione: str
    unita_misura: str
    quantita_ordinata: int
    quantita_ricevuta: int
    prezzo_unitario: float


class Ordine(Compatto):
    numero: str
    fornitore: str
    data_emissione: str
    data_consegna_prevista: str
    stato: StatoOrdine
    in_ritardo: bool
    note: Optional[str] = None
    origine: str = Field(description="SEED, OPERATORE o AGENTE: chi ha creato l'ordine.")
    righe: list[RigaOrdine]


class ElencoOrdini(Compatto):
    totale: int
    ordini: list[Ordine]


# ---------------------------------------------------------------------------
# registra_carico_merce
# ---------------------------------------------------------------------------
class RigaCaricata(Compatto):
    codice_articolo: str
    descrizione: str
    unita_misura: str
    quantita_caricata: int
    quantita_residua: int = Field(description="Ancora da ricevere su questa riga dopo il carico.")
    ubicazione: str
    giacenza_totale_dopo: int


class RisultatoCarico(Compatto):
    numero_ordine: str
    stato_ordine: StatoOrdine
    ordine_completo: bool
    righe_caricate: list[RigaCaricata]


# ---------------------------------------------------------------------------
# registra_rettifica
# ---------------------------------------------------------------------------
class RisultatoRettifica(Compatto):
    codice_articolo: str
    descrizione: str
    ubicazione: str
    quantita_rettifica: int
    giacenza_ubicazione_dopo: int
    giacenza_totale_dopo: int
    stato_scorta: StatoScorta
    causale: str


# ---------------------------------------------------------------------------
# registra_vendita_banco
# ---------------------------------------------------------------------------
class RigaVenduta(Compatto):
    codice_articolo: str
    descrizione: str
    quantita: int
    unita_misura: str
    prelevata_da: str = Field(description="Ubicazioni di prelievo con le quantità, es. 'A-01-2: 5, R-03-1: 2'.")
    giacenza_dopo: int
    stato_scorta: StatoScorta


class RisultatoVendita(Compatto):
    riferimento: str
    righe: list[RigaVenduta]
    articoli_sotto_scorta: Optional[list[str]] = Field(
        default=None, description="Codici degli articoli che dopo la vendita risultano sotto scorta o esauriti.")
