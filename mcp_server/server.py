"""Server MCP del magazzino di Elettroforniture Sarde S.r.l.

Espone come tool MCP le operazioni di `MagazzinoService`. I tool di sola lettura sono marcati con
`readOnlyHint`: l'harness agentico se ne serve per decidere quali operazioni richiedono la conferma
dell'operatore, senza elenchi scritti a mano.

Avvio (trasporto stdio):  python -m mcp_server
"""
import functools
from typing import Annotated, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from mcp_server.modelli import (ElencoOrdini, Giacenza, Ordine, RigaRichiesta, RisultatoAlternative,
                                RisultatoCarico, RisultatoRettifica, RisultatoRicerca,
                                RisultatoVendita, RiepilogoSottoScorta)
from mcp_server.servizi import ErroreMagazzino, MagazzinoService

ISTRUZIONI = """\
Sistema informativo di magazzino di Elettroforniture Sarde S.r.l., distributore all'ingrosso di materiale elettrico.
Gli articoli hanno un codice (es. MT-1PN-C16-VLT); se l'operatore non lo fornisce, trovalo con cerca_articoli.
Quantità in unità di misura dell'articolo: PZ pezzi, M metri, CF confezioni.
I tool di scrittura (crea_ordine_fornitore, registra_carico_merce, registra_rettifica, registra_vendita_banco) modificano i dati:
usali solo su richiesta esplicita dell'operatore. Se un tool restituisce un errore, spiegalo all'operatore."""


def _gestisci_errori(funzione):
    """Converte gli errori di business in ToolError: il modello legge il messaggio e può correggersi."""
    @functools.wraps(funzione)
    def involucro(*args, **kwargs):
        try:
            return funzione(*args, **kwargs)
        except ErroreMagazzino as errore:
            raise ToolError(str(errore)) from None
    return involucro


def crea_server(servizio: Optional[MagazzinoService] = None) -> MCPServer:
    servizio = servizio or MagazzinoService()
    server = MCPServer("magazzino-elettroforniture", instructions=ISTRUZIONI)

    lettura = dict(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

    # ------------------------------------------------------------------ lettura
    @server.tool(
        name="cerca_articoli", title="Cerca articoli",
        description=("Cerca articoli a catalogo per parole chiave nella descrizione o nel codice "
                     "(es. 'magnetotermico 16A', 'cavo 3x2,5', 'lampadina E27'). Tutte le parole devono comparire. "
                     "Restituisce codice, descrizione, giacenza e stato della scorta. Usalo per trovare il codice "
                     "articolo prima di chiamare gli altri tool."),
        annotations=ToolAnnotations(title="Cerca articoli", **lettura))
    @_gestisci_errori
    def cerca_articoli(
        testo: Annotated[str, Field(description="Parole da cercare, separate da spazi.")],
        categoria: Annotated[Optional[str], Field(description="Filtro opzionale: codice (PROT, CAVI, CIVI, ILLU, QUAD, TUBI, AUTO, MORS) o parte del nome.")] = None,
        solo_disponibili: Annotated[bool, Field(description="Se true, esclude gli articoli con giacenza zero.")] = False,
        limite: Annotated[int, Field(description="Numero massimo di risultati (1-50).")] = 10,
    ) -> RisultatoRicerca:
        return servizio.cerca_articoli(testo, categoria, solo_disponibili, limite)

    @server.tool(
        name="verifica_giacenza", title="Verifica giacenza",
        description=("Mostra la disponibilità di un articolo: giacenza totale, ubicazioni a scaffale, scorta minima, "
                     "stato della scorta e ordini ai fornitori in arrivo (con data prevista e ritardo). "
                     "Indica anche il fornitore abituale e, se l'articolo è sotto scorta, la quantità di riordino "
                     "suggerita. Se si indica la quantità richiesta dice anche se è coperta e quanto manca."),
        annotations=ToolAnnotations(title="Verifica giacenza", **lettura))
    @_gestisci_errori
    def verifica_giacenza(
        codice_articolo: Annotated[str, Field(description="Codice articolo, es. 'FG16OR16-3G2.5-CVM'.")],
        quantita_richiesta: Annotated[Optional[int], Field(description="Quantità che serve al cliente, per verificarne la copertura.")] = None,
    ) -> Giacenza:
        return servizio.verifica_giacenza(codice_articolo, quantita_richiesta)

    @server.tool(
        name="trova_alternative", title="Trova alternative",
        description=("Elenca gli articoli equivalenti (stesse caratteristiche tecniche, altro produttore) di un articolo, "
                     "con giacenza, merce in arrivo e prezzo di acquisto, i più disponibili per primi. "
                     "Da usare quando l'articolo richiesto è esaurito o non basta."),
        annotations=ToolAnnotations(title="Trova alternative", **lettura))
    @_gestisci_errori
    def trova_alternative(
        codice_articolo: Annotated[str, Field(description="Codice dell'articolo di cui cercare gli equivalenti.")],
        quantita: Annotated[Optional[int], Field(description="Quantità necessaria: indica quali equivalenti la coprono da soli.")] = None,
    ) -> RisultatoAlternative:
        return servizio.trova_alternative(codice_articolo, quantita)

    @server.tool(
        name="articoli_sotto_scorta", title="Articoli sotto scorta",
        description=("Elenca gli articoli con giacenza sotto la scorta minima, raggruppati per fornitore abituale, con la "
                     "quantità di riordino suggerita (multiplo del lotto d'acquisto). Per impostazione predefinita esclude "
                     "gli articoli già coperti da ordini in arrivo. Serve a preparare i riordini. Mostra al massimo `limite` articoli, i più "
                     "urgenti per primi (esauriti, poi i meno coperti): la nota dice se ce ne sono altri. Per un solo articolo usa "
                     "codice_articolo o verifica_giacenza."),
        annotations=ToolAnnotations(title="Articoli sotto scorta", **lettura))
    @_gestisci_errori
    def articoli_sotto_scorta(
        fornitore: Annotated[Optional[str], Field(description="Filtro opzionale: nome, anche parziale, del fornitore (es. 'Tirrenica').")] = None,
        categoria: Annotated[Optional[str], Field(description="Filtro opzionale: codice o nome della categoria.")] = None,
        includi_coperti_da_ordini: Annotated[bool, Field(description="Se true, include anche gli articoli sotto scorta per cui è già in arrivo merce sufficiente.")] = False,
        codice_articolo: Annotated[Optional[str], Field(description="Filtro opzionale: codice esatto di un solo articolo (es. 'MT-1PN-C16-VLT').")] = None,
        limite: Annotated[int, Field(description="Quanti articoli mostrare al massimo, i più urgenti per primi (default 20, massimo 60).")] = 20,
    ) -> RiepilogoSottoScorta:
        return servizio.articoli_sotto_scorta(fornitore, categoria, includi_coperti_da_ordini, codice_articolo, limite)

    @server.tool(
        name="ordini_fornitore_aperti", title="Ordini fornitore aperti",
        description=("Elenca gli ordini ai fornitori non ancora conclusi: BOZZA (non ancora inviati), INVIATO e PARZIALE "
                     "(in attesa di merce), con righe, data di consegna prevista e segnalazione di ritardo. "
                     "Gli ordini in ritardo compaiono per primi."),
        annotations=ToolAnnotations(title="Ordini fornitore aperti", **lettura))
    @_gestisci_errori
    def ordini_fornitore_aperti(
        fornitore: Annotated[Optional[str], Field(description="Filtro opzionale: nome, anche parziale, del fornitore.")] = None,
        solo_in_ritardo: Annotated[bool, Field(description="Se true, mostra solo gli ordini con consegna prevista già passata.")] = False,
    ) -> ElencoOrdini:
        return servizio.ordini_fornitore_aperti(fornitore, solo_in_ritardo)

    # ------------------------------------------------------------------ scrittura
    @server.tool(
        name="crea_ordine_fornitore", title="Crea ordine fornitore",
        description=("SCRIVE SUI DATI. Crea un ordine di acquisto a un fornitore. Ogni articolo deve essere fornito da quel "
                     "fornitore e la quantità deve essere un multiplo del lotto di riordino. La consegna prevista è calcolata "
                     "dal lead time del fornitore. La quantità suggerita la dà verifica_giacenza (un articolo) o articoli_sotto_scorta (elenco)."),
        annotations=ToolAnnotations(title="Crea ordine fornitore", readOnlyHint=False, destructiveHint=False,
                                    idempotentHint=False, openWorldHint=False))
    @_gestisci_errori
    def crea_ordine_fornitore(
        fornitore: Annotated[str, Field(description="Nome, anche parziale, del fornitore (es. 'Tirrenica').")],
        righe: Annotated[list[RigaRichiesta], Field(description="Articoli e quantità da ordinare, un articolo per riga.")],
        note: Annotated[Optional[str], Field(description="Nota libera sull'ordine.")] = None,
        stato: Annotated[str, Field(description="INVIATO (predefinito) oppure BOZZA per prepararlo senza inviarlo.")] = "INVIATO",
    ) -> Ordine:
        return servizio.crea_ordine_fornitore(fornitore, righe, note, stato)

    @server.tool(
        name="registra_carico_merce", title="Registra carico merce",
        description=("SCRIVE SUI DATI. Registra l'arrivo della merce di un ordine fornitore già inviato: aumenta la giacenza "
                     "e aggiorna l'ordine (PARZIALE o RICEVUTO). Senza righe carica tutto il residuo; con le righe permette "
                     "un ricevimento parziale. Non accetta ordini in bozza, già ricevuti o annullati."),
        annotations=ToolAnnotations(title="Registra carico merce", readOnlyHint=False, destructiveHint=False,
                                    idempotentHint=False, openWorldHint=False))
    @_gestisci_errori
    def registra_carico_merce(
        numero_ordine: Annotated[str, Field(description="Numero dell'ordine fornitore, es. 'OF-2026-0179'.")],
        righe: Annotated[Optional[list[RigaRichiesta]], Field(description="Quantità effettivamente arrivate per articolo. Ometti per caricare tutto il residuo.")] = None,
    ) -> RisultatoCarico:
        return servizio.registra_carico_merce(numero_ordine, righe)

    @server.tool(
        name="registra_rettifica", title="Registra rettifica",
        description=("SCRIVE SUI DATI. Corregge la giacenza di un articolo con un movimento di rettifica inventariale "
                     "(merce danneggiata, differenza di conteggio...). Quantità negativa per ridurre, positiva per aumentare. "
                     "La giacenza di un'ubicazione non può diventare negativa."),
        annotations=ToolAnnotations(title="Registra rettifica", readOnlyHint=False, destructiveHint=True,
                                    idempotentHint=False, openWorldHint=False))
    @_gestisci_errori
    def registra_rettifica(
        codice_articolo: Annotated[str, Field(description="Codice dell'articolo da rettificare.")],
        quantita: Annotated[int, Field(description="Variazione con segno: -2 toglie due unità, 5 ne aggiunge cinque.")],
        causale: Annotated[str, Field(description="Motivo della rettifica, es. 'Merce danneggiata'.")],
        ubicazione: Annotated[Optional[str], Field(description="Ubicazione da rettificare (es. 'A-02-3'); se omessa, quella di prelievo.")] = None,
    ) -> RisultatoRettifica:
        return servizio.registra_rettifica(codice_articolo, quantita, causale, ubicazione)

    @server.tool(
        name="registra_vendita_banco", title="Registra vendita al banco",
        description=("SCRIVE SUI DATI. Registra una vendita al banco: scarica dal magazzino la merce consegnata al cliente, "
                     "con un movimento di scarico per ubicazione (prima il prelievo, poi la riserva). Tutto o niente: se "
                     "un articolo non è disponibile nella quantità richiesta non viene scaricato nulla. Non emette fatture "
                     "né gestisce incassi. La risposta segnala gli articoli rimasti sotto scorta."),
        annotations=ToolAnnotations(title="Registra vendita al banco", readOnlyHint=False, destructiveHint=True,
                                    idempotentHint=False, openWorldHint=False))
    @_gestisci_errori
    def registra_vendita_banco(
        righe: Annotated[list[RigaRichiesta], Field(description="Articoli venduti e quantità, un articolo per riga.")],
        riferimento: Annotated[Optional[str], Field(description="Cliente o numero di scontrino/bolla, facoltativo (es. 'Rossi', 'scontrino 1234').")] = None,
    ) -> RisultatoVendita:
        return servizio.registra_vendita_banco(righe, riferimento)

    return server


def main() -> None:
    crea_server().run("stdio")


if __name__ == "__main__":
    main()
