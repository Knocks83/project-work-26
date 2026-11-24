"""Test dell'harness: ciclo dell'agente, limiti, errori, conferme e registro.

Il modello è un `ProviderSimulato` con copione fisso; il server MCP è quello vero, avviato come
processo su una copia del database di prova. Così si collauda tutto tranne il modello.

Esecuzione:  python -m unittest discover tests
"""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from harness.agente import Agente, LimitiAgente, Stato
from harness.cliente_mcp import ClienteMCP, ServerNonDisponibile
from harness.conferma import ConfermaAutomatica
from harness.provider import ErroreProvider, RispostaModello
from tests.provider_simulato import ProviderSimulato, chiama, chiama_piu, testo
from harness.registro import Registro
from tests.utili import copia_database

LIMITI_VELOCI = dict(attesa_retry=0.0)


class BaseHarness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # il processo del server può tenere il file ancora per un attimo dopo la chiusura del client
        # (su Windows impedisce di cancellarlo): la pulizia della cartella temporanea tollera l'errore
        self._tmp = tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.cartella = Path(self._tmp.name)
        self.db = copia_database(self.cartella)

    async def agente(self, passi, conferma=None, ripeti_ultimo=False, registro=None, **limiti):
        self.provider = ProviderSimulato(passi, ripeti_ultimo=ripeti_ultimo)
        self.conferma = conferma or ConfermaAutomatica(predefinita=True)
        self.registro = registro or Registro()
        agente = Agente(self.provider, ClienteMCP.server_magazzino(db=self.db), self.conferma,
                        LimitiAgente(**{**LIMITI_VELOCI, **limiti}), self.registro)
        await agente.__aenter__()
        self.addAsyncCleanup(agente.__aexit__, None, None, None)
        return agente

    def ordini_nel_db(self) -> int:
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.db)) as c:
            return c.execute("SELECT COUNT(*) FROM ordine_fornitore").fetchone()[0]

    def messaggi_tool(self, agente):
        return [m for m in agente.messaggi if m.ruolo == "tool"]


class TestCicloBase(BaseHarness):
    async def test_risposta_diretta_senza_tool(self):
        ag = await self.agente([testo("Buongiorno, come posso aiutarla?")])
        esito = await ag.esegui("Ciao")
        self.assertEqual((esito.stato, esito.iterazioni, esito.chiamate_tool), (Stato.COMPLETATO, 1, 0))
        self.assertEqual(esito.testo, "Buongiorno, come posso aiutarla?")

    async def test_il_modello_vede_i_tool_del_server(self):
        ag = await self.agente([testo("ok")])
        await ag.esegui("Ciao")
        visti = {t.nome: t for t in self.provider.tool_visti}
        self.assertEqual(len(visti), 9)
        self.assertTrue(visti["verifica_giacenza"].sola_lettura)
        self.assertFalse(visti["registra_rettifica"].sola_lettura)

    async def test_lettura_poi_risposta_finale(self):
        ag = await self.agente([
            chiama("verifica_giacenza", codice_articolo="FG16OR16-3G2.5-CVM", quantita_richiesta=200),
            testo("Ci sono 150 m, ne mancano 50.")])
        esito = await ag.esegui("Ho 200 m di cavo 3G2,5 Cavimar?")
        self.assertEqual((esito.stato, esito.iterazioni, esito.chiamate_tool), (Stato.COMPLETATO, 2, 1))
        risultato = json.loads(self.messaggi_tool(ag)[0].testo)
        self.assertEqual(risultato["giacenza_totale"], 150)
        self.assertEqual(self.conferma.richieste, [])   # le letture non chiedono conferma

    async def test_piu_chiamate_nello_stesso_messaggio(self):
        ag = await self.agente([
            chiama_piu(("verifica_giacenza", {"codice_articolo": "MT-1PN-C16-VLT"}),
                       ("verifica_giacenza", {"codice_articolo": "MT-1PN-C16-PRC"})),
            testo("Fatto.")])
        esito = await ag.esegui("Confronta i due magnetotermici")
        self.assertEqual((esito.stato, esito.chiamate_tool), (Stato.COMPLETATO, 2))
        self.assertEqual(len(self.messaggi_tool(ag)), 2)

    async def test_la_conversazione_prosegue_tra_i_turni(self):
        ag = await self.agente([testo("Prima risposta"), testo("Seconda risposta")])
        await ag.esegui("Uno")
        await ag.esegui("Due")
        self.assertEqual([m.ruolo for m in ag.messaggi], ["utente", "assistente", "utente", "assistente"])
        self.assertEqual(len(self.provider.richieste[1]), 3)   # il secondo giro vede tutta la storia


class TestErroriDeiTool(BaseHarness):
    async def test_tool_inesistente_viene_segnalato_al_modello(self):
        ag = await self.agente([chiama("cancella_tutto"), testo("Non posso farlo.")])
        esito = await ag.esegui("Cancella tutto")
        self.assertTrue(esito.completato)
        msg = self.messaggi_tool(ag)[0]
        self.assertTrue(msg.errore)
        self.assertIn("non esiste", msg.testo)
        self.assertIn("verifica_giacenza", msg.testo)   # gli ricorda i tool disponibili

    async def test_parametri_non_validi_non_raggiungono_il_server(self):
        ag = await self.agente([
            chiama("verifica_giacenza", quantita_richiesta="molti"),     # manca il codice, tipo errato
            testo("Mi serve il codice.")])
        esito = await ag.esegui("Verifica")
        self.assertTrue(esito.completato)
        msg = self.messaggi_tool(ag)[0]
        self.assertTrue(msg.errore)
        self.assertIn("Parametri non validi", msg.testo)
        self.assertEqual([e["tipo"] for e in self.registro.di_tipo("tool_non_valido")], ["tool_non_valido"])
        self.assertEqual(self.registro.di_tipo("risultato_tool")[0]["esito"], "parametri_non_validi")

    async def test_filtri_a_null_equivalgono_a_filtri_assenti(self):
        # caso reale (Groq): "che prodotti abbiamo sotto scorta?" generava tutti i filtri a null
        ag = await self.agente([chiama("articoli_sotto_scorta", fornitore=None, categoria=None, codice_articolo=None),
                                testo("Ecco l'elenco.")])
        esito = await ag.esegui("Che prodotti abbiamo sotto scorta?")
        self.assertEqual(esito.stato, Stato.COMPLETATO)
        risultato = self.registro.di_tipo("risultato_tool")[0]
        self.assertEqual(risultato["esito"], "ok")
        self.assertIn('"totale_articoli"', risultato["risultato"])      # elenco completo (poi troncato dall'harness)

    async def test_parametro_sconosciuto_viene_rifiutato_e_non_ignorato(self):
        # caso reale: il modello passava "codice" a un tool che non lo prevede e il server lo ignorava
        ag = await self.agente([chiama("articoli_sotto_scorta", codice="MT-1PN-C16-VLT"), testo("Uso il parametro giusto.")])
        await ag.esegui("Quanto riordino?")
        msg = self.messaggi_tool(ag)[0]
        self.assertTrue(msg.errore)
        self.assertIn("parametro non previsto: codice", msg.testo)
        self.assertIn("codice_articolo", msg.testo)             # elenca quelli validi
        self.assertEqual(self.registro.di_tipo("risultato_tool")[0]["esito"], "parametri_non_validi")

    async def test_errore_di_business_arriva_al_modello_che_si_corregge(self):
        ag = await self.agente([
            chiama("verifica_giacenza", codice_articolo="MT-1PN-C16"),            # codice incompleto
            chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT"),        # corretto dopo il suggerimento
            testo("Esaurito.")])
        esito = await ag.esegui("Giacenza del magnetotermico C16")
        self.assertEqual((esito.stato, esito.chiamate_tool), (Stato.COMPLETATO, 2))
        primo, secondo = self.messaggi_tool(ag)
        self.assertTrue(primo.errore)
        self.assertIn("Codici simili", primo.testo)
        self.assertFalse(secondo.errore)

    async def test_troppi_errori_di_fila_fermano_il_turno(self):
        ag = await self.agente([chiama("verifica_giacenza", codice_articolo=f"XXX-{i}") for i in range(10)],
                               max_errori_consecutivi=3)
        esito = await ag.esegui("Cerca")
        self.assertEqual(esito.stato, Stato.TROPPI_ERRORI)
        self.assertEqual(esito.chiamate_tool, 3)

    async def test_un_successo_azzera_il_conteggio_degli_errori(self):
        ag = await self.agente([
            chiama("verifica_giacenza", codice_articolo="XXX-1"),
            chiama("verifica_giacenza", codice_articolo="XXX-2"),
            chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT"),
            chiama("verifica_giacenza", codice_articolo="XXX-3"),
            chiama("verifica_giacenza", codice_articolo="XXX-4"),
            testo("Fine.")], max_errori_consecutivi=3)
        esito = await ag.esegui("Prova")
        self.assertEqual(esito.stato, Stato.COMPLETATO)

    async def test_risultato_troppo_lungo_viene_troncato(self):
        ag = await self.agente([chiama("cerca_articoli", testo_="", **{"testo": "cavo", "limite": 50}), testo("ok")],
                               max_caratteri_risultato=300)
        await ag.esegui("Elenca i cavi")
        risultato = self.messaggi_tool(ag)[0].testo
        self.assertIn("risultato troncato", risultato)
        self.assertLess(len(risultato), 500)


class TestConfermaScritture(BaseHarness):
    ORDINE = dict(fornitore="Tirrenica", righe=[{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 12}])

    async def test_scrittura_confermata_viene_eseguita(self):
        ag = await self.agente([chiama("crea_ordine_fornitore", **self.ORDINE), testo("Creato OF-2026-0182.")],
                               conferma=ConfermaAutomatica([True]))
        esito = await ag.esegui("Ordina 12 magnetotermici")
        self.assertTrue(esito.completato)
        self.assertEqual(len(self.conferma.richieste), 1)
        self.assertEqual(self.conferma.richieste[0].nome_tool, "crea_ordine_fornitore")
        self.assertFalse(self.conferma.richieste[0].distruttivo)
        self.assertEqual(json.loads(self.messaggi_tool(ag)[0].testo)["numero"], "OF-2026-0182")
        self.assertEqual(self.ordini_nel_db(), 182)

    async def test_scrittura_rifiutata_non_tocca_i_dati(self):
        ag = await self.agente([chiama("crea_ordine_fornitore", **self.ORDINE), testo("Va bene, non lo creo.")],
                               conferma=ConfermaAutomatica([False], motivo="quantità sbagliata"))
        esito = await ag.esegui("Ordina 12 magnetotermici")
        self.assertTrue(esito.completato)
        msg = self.messaggi_tool(ag)[0]
        self.assertIn("rifiutato", msg.testo)
        self.assertIn("quantità sbagliata", msg.testo)
        self.assertIn("Nulla è stato modificato", msg.testo)
        self.assertEqual(self.ordini_nel_db(), 181)   # nessun nuovo ordine
        self.assertEqual(self.registro.di_tipo("conferma_esito")[0]["approvata"], False)
        self.assertEqual(self.registro.di_tipo("risultato_tool")[0]["esito"], "rifiutata")

    async def test_rifiuto_non_conta_come_errore(self):
        passi = [chiama("crea_ordine_fornitore", fornitore="Tirrenica",
                        righe=[{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 6 * (i + 1)}]) for i in range(4)]
        ag = await self.agente(passi + [testo("Ok, non ordino nulla.")],
                               conferma=ConfermaAutomatica(predefinita=False), max_errori_consecutivi=3)
        esito = await ag.esegui("Ordina")
        self.assertEqual(esito.stato, Stato.COMPLETATO)

    async def test_la_rettifica_e_segnalata_come_distruttiva(self):
        ag = await self.agente([
            chiama("registra_rettifica", codice_articolo="FG16OR16-3G2.5-CVM", quantita=-10, causale="Merce danneggiata"),
            testo("Fatto.")], conferma=ConfermaAutomatica([True]))
        await ag.esegui("Scala 10 m di cavo danneggiato")
        self.assertTrue(self.conferma.richieste[0].distruttivo)

    async def test_i_parametri_non_validi_sono_scartati_prima_della_conferma(self):
        ag = await self.agente([chiama("crea_ordine_fornitore", fornitore="Tirrenica"), testo("Mancano le righe.")])
        await ag.esegui("Ordina")
        self.assertEqual(self.conferma.richieste, [])   # all'operatore non si chiede di confermare un'operazione impossibile

    async def test_errore_di_business_in_scrittura_dopo_conferma(self):
        ag = await self.agente([
            chiama("crea_ordine_fornitore", fornitore="Tirrenica",
                   righe=[{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 7}]),   # non multiplo del lotto
            testo("Quantità non valida.")], conferma=ConfermaAutomatica([True]))
        await ag.esegui("Ordina 7")
        msg = self.messaggi_tool(ag)[0]
        self.assertTrue(msg.errore)
        self.assertIn("multiplo del lotto", msg.testo)
        self.assertEqual(self.ordini_nel_db(), 181)


class TestCondizioniDiStop(BaseHarness):
    async def test_massimo_di_iterazioni(self):
        passi = [chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT"),
                 chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-PRC"),
                 chiama("verifica_giacenza", codice_articolo="FG16OR16-3G2.5-CVM")]
        ag = await self.agente(passi, max_iterazioni=3)
        esito = await ag.esegui("Controlla tutto")
        self.assertEqual((esito.stato, esito.iterazioni), (Stato.MAX_ITERAZIONI, 3))
        self.assertIn("3 iterazioni", esito.testo)

    async def test_stessa_chiamata_ripetuta_e_un_loop(self):
        ag = await self.agente([chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT")],
                               ripeti_ultimo=True, max_ripetizioni=2, max_iterazioni=20)
        esito = await ag.esegui("Verifica")
        self.assertEqual(esito.stato, Stato.LOOP_RILEVATO)
        self.assertEqual(esito.chiamate_tool, 2)   # la terza non viene eseguita

    async def test_massimo_di_chiamate_ai_tool(self):
        passi = [chiama("verifica_giacenza", codice_articolo=c) for c in
                 ("MT-1PN-C16-VLT", "MT-1PN-C16-PRC", "FG16OR16-3G2.5-CVM", "FG16OR16-3G2.5-FLN")]
        ag = await self.agente(passi, max_chiamate_tool=3, max_iterazioni=20)
        esito = await ag.esegui("Controlla")
        self.assertEqual((esito.stato, esito.chiamate_tool), (Stato.MAX_CHIAMATE_TOOL, 3))

    async def test_budget_di_token(self):
        ag = await self.agente([chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT",
                                       token_input=900, token_output=200), testo("Mai raggiunto.")],
                               max_token=1000)
        esito = await ag.esegui("Verifica")
        self.assertEqual(esito.stato, Stato.BUDGET_TOKEN)
        self.assertEqual(esito.chiamate_tool, 0)    # il tool non viene eseguito oltre il budget

    async def test_risposta_troncata_per_lunghezza_non_e_completata(self):
        # caso reale: finestra di contesto piena, il modello restituisce testo vuoto con motivo "length"
        troncata = RispostaModello(testo="", token_input=6900, token_output=1292, motivo_fine="length")
        ag = await self.agente([troncata])
        esito = await ag.esegui("Verifica")
        self.assertEqual(esito.stato, Stato.RISPOSTA_INCOMPLETA)
        self.assertFalse(esito.completato)
        self.assertIn("lunghezza", esito.testo)

    async def test_risposta_vuota_senza_tool_non_e_completata(self):
        ag = await self.agente([testo("   ")])
        esito = await ag.esegui("Verifica")
        self.assertEqual(esito.stato, Stato.RISPOSTA_INCOMPLETA)

    async def test_il_testo_troncato_viene_conservato_nel_messaggio_di_stop(self):
        troncata = RispostaModello(testo="Ho trovato che", token_input=10, token_output=10, motivo_fine="length")
        esito = await (await self.agente([troncata])).esegui("Verifica")
        self.assertEqual(esito.stato, Stato.RISPOSTA_INCOMPLETA)
        self.assertIn("Ho trovato che", esito.testo)

    async def test_dopo_uno_stop_la_conversazione_resta_coerente(self):
        # il modello chiede due tool insieme e il turno si ferma alla prima: ogni chiamata ha comunque un esito
        ag = await self.agente([
            chiama_piu(("verifica_giacenza", {"codice_articolo": "MT-1PN-C16-VLT"}),
                       ("verifica_giacenza", {"codice_articolo": "MT-1PN-C16-PRC"})),
            testo("Ripartito.")], max_chiamate_tool=1)
        esito = await ag.esegui("Confronta")
        self.assertEqual(esito.stato, Stato.MAX_CHIAMATE_TOOL)
        assistente = next(m for m in ag.messaggi if m.ruolo == "assistente")
        risposte = {m.id_chiamata for m in ag.messaggi if m.ruolo == "tool"}
        self.assertEqual({c.id for c in assistente.chiamate}, risposte)
        esito2 = await ag.esegui("Riprova")      # il turno successivo funziona
        self.assertTrue(esito2.completato)

    async def test_il_testo_parziale_del_modello_non_va_perso(self):
        ag = await self.agente([chiama("verifica_giacenza", "Controllo la giacenza.",
                                       codice_articolo="MT-1PN-C16-VLT")], max_iterazioni=1)
        esito = await ag.esegui("Verifica")
        self.assertEqual(esito.stato, Stato.MAX_ITERAZIONI)
        self.assertIn("Controllo la giacenza.", esito.testo)


class TestErroriDelProvider(BaseHarness):
    async def test_errore_ripetibile_viene_ritentato(self):
        ag = await self.agente([ErroreProvider("429 troppe richieste"), ErroreProvider("503"), testo("Eccomi.")])
        esito = await ag.esegui("Ciao")
        self.assertEqual((esito.stato, esito.testo), (Stato.COMPLETATO, "Eccomi."))
        self.assertEqual(len(self.registro.di_tipo("errore_provider")), 2)

    async def test_tentativi_esauriti(self):
        ag = await self.agente([ErroreProvider("timeout")] * 5, tentativi_provider=3)
        esito = await ag.esegui("Ciao")
        self.assertEqual(esito.stato, Stato.ERRORE_PROVIDER)
        self.assertEqual(len(self.registro.di_tipo("errore_provider")), 3)

    async def test_l_attesa_chiesta_dal_fornitore_viene_rispettata(self):
        ag = await self.agente([ErroreProvider("429 limite di token", attesa=0.2), testo("Eccomi.")])
        esito = await ag.esegui("Ciao")
        self.assertEqual(esito.stato, Stato.COMPLETATO)
        errore = self.registro.di_tipo("errore_provider")[0]
        self.assertAlmostEqual(errore["attesa_s"], 0.7)     # 0,2 s chiesti + 0,5 s di margine

    async def test_attesa_troppo_lunga_ferma_subito(self):
        ag = await self.agente([ErroreProvider("limite giornaliero", attesa=750.0), testo("mai")], max_attesa_retry=90.0)
        esito = await ag.esegui("Ciao")
        self.assertEqual(esito.stato, Stato.ERRORE_PROVIDER)
        self.assertIn("750", esito.dettaglio)
        self.assertEqual(len(self.registro.di_tipo("errore_provider")), 1)   # nessun tentativo inutile
        self.assertIsNone(self.registro.di_tipo("errore_provider")[0]["attesa_s"])

    async def test_l_osservatore_riceve_gli_eventi(self):
        visti = []
        registro = Registro()
        registro.osservatore = visti.append
        ag = await self.agente([ErroreProvider("503"), testo("ok")], registro=registro)
        await ag.esegui("Ciao")
        self.assertIn("errore_provider", [e["tipo"] for e in visti])

    async def test_errore_non_ripetibile_non_viene_ritentato(self):
        ag = await self.agente([ErroreProvider("chiave API non valida", ripetibile=False), testo("mai")])
        esito = await ag.esegui("Ciao")
        self.assertEqual(esito.stato, Stato.ERRORE_PROVIDER)
        self.assertEqual(len(self.registro.di_tipo("errore_provider")), 1)

    async def test_eccezione_imprevista_del_provider_non_fa_cadere_l_harness(self):
        ag = await self.agente([RuntimeError("bug nel provider")])
        esito = await ag.esegui("Ciao")
        self.assertEqual(esito.stato, Stato.ERRORE_PROVIDER)
        self.assertIn("RuntimeError", esito.testo)

    async def test_timeout_del_modello(self):
        async def lento(messaggi):
            await asyncio.sleep(1)
        ag = await self.agente([lento] * 2, timeout_modello=0.05, tentativi_provider=2)
        esito = await ag.esegui("Ciao")
        self.assertEqual(esito.stato, Stato.ERRORE_PROVIDER)
        self.assertIn("nessuna risposta", self.registro.di_tipo("errore_provider")[0]["errore"])

    async def test_token_stimati_se_il_provider_non_li_dichiara(self):
        ag = await self.agente([RispostaModello(testo="Risposta senza conteggio")])
        esito = await ag.esegui("Ciao")
        self.assertGreater(esito.token_input, 0)
        self.assertTrue(self.registro.di_tipo("risposta_modello")[0]["token_stimati"])


class TestServerNonDisponibile(BaseHarness):
    async def test_server_che_non_parte(self):
        from mcp.client.stdio import StdioServerParameters
        cliente = ClienteMCP(StdioServerParameters(command="questo-comando-non-esiste-xyz", args=[]))
        registro = Registro()
        ag = Agente(ProviderSimulato([testo("mai")]), cliente, ConfermaAutomatica(), LimitiAgente(**LIMITI_VELOCI), registro)
        async with ag:
            esito = await ag.esegui("Giacenza?")
        self.assertEqual(esito.stato, Stato.SERVER_NON_DISPONIBILE)
        self.assertEqual(esito.iterazioni, 0)    # il modello non viene nemmeno interrogato
        self.assertTrue(registro.di_tipo("server_non_disponibile"))

    async def test_server_che_cade_durante_il_turno_e_riparte_al_turno_dopo(self):
        ag = await self.agente([
            chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT"),
            testo("Dopo il riavvio funziona.")])
        originale = ag.cliente.chiama

        async def cade(*args, **kwargs):
            await ag.cliente.chiudi()           # simula la morte del processo
            raise ServerNonDisponibile("processo terminato")
        ag.cliente.chiama = cade
        esito = await ag.esegui("Verifica")
        self.assertEqual(esito.stato, Stato.SERVER_NON_DISPONIBILE)
        self.assertEqual(self.messaggi_tool(ag)[0].errore, True)    # la chiamata ha comunque un esito

        ag.cliente.chiama = originale
        esito2 = await ag.esegui("Riprova")                          # nuovo processo, stessa conversazione
        self.assertTrue(esito2.completato)

    async def test_timeout_di_un_tool_dice_che_l_esito_e_sconosciuto(self):
        ag = await self.agente([chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT"), testo("ok")],
                               timeout_tool=0.0001)
        esito = await ag.esegui("Verifica")
        msg = self.messaggi_tool(ag)[0]
        self.assertTrue(msg.errore)
        self.assertIn("esito è sconosciuto", msg.testo)
        self.assertTrue(esito.completato)


class TestRegistro(BaseHarness):
    async def test_il_registro_su_file_ha_ogni_passo_con_i_token(self):
        registro = Registro.in_cartella(self.cartella / "logs")
        ag = await self.agente([
            chiama("verifica_giacenza", codice_articolo="MT-1PN-C16-VLT", token_input=300, token_output=40),
            chiama("crea_ordine_fornitore", token_input=420, token_output=60,
                   fornitore="Tirrenica", righe=[{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 12}]),
            testo("Ordine creato.", token_input=520, token_output=25)],
            conferma=ConfermaAutomatica([True]), registro=registro)
        esito = await ag.esegui("Riordina il magnetotermico esaurito")

        righe = [json.loads(r) for r in registro.percorso.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(righe, registro.eventi)                          # file e memoria coincidono
        self.assertEqual([r["seq"] for r in righe], list(range(1, len(righe) + 1)))
        tipi = [r["tipo"] for r in righe]
        for atteso in ("sessione_avviata", "turno_avviato", "richiesta_modello", "risposta_modello",
                       "chiamata_tool", "conferma_richiesta", "conferma_esito", "risultato_tool", "turno_concluso"):
            self.assertIn(atteso, tipi)
        self.assertEqual(tipi[0], "sessione_avviata")
        self.assertEqual(tipi[-1], "turno_concluso")
        risposte = [r for r in righe if r["tipo"] == "risposta_modello"]
        self.assertEqual(sum(r["token_input"] for r in risposte), 300 + 420 + 520)
        self.assertEqual((esito.token_input, esito.token_output), (1240, 125))
        concluso = righe[-1]
        self.assertEqual((concluso["token_input"], concluso["token_output"], concluso["chiamate_tool"]), (1240, 125, 2))
        self.assertTrue(all("durata_s" in r for r in righe if r["tipo"] in ("risposta_modello", "risultato_tool")))
        avvio = righe[0]
        self.assertEqual(sorted(avvio["tool_in_scrittura"]),
                         ["crea_ordine_fornitore", "registra_carico_merce", "registra_rettifica", "registra_vendita_banco"])

    async def test_ogni_turno_ha_il_suo_numero_nel_registro(self):
        ag = await self.agente([testo("a"), testo("b")])
        await ag.esegui("uno")
        await ag.esegui("due")
        self.assertEqual([e["turno"] for e in self.registro.di_tipo("turno_concluso")], [1, 2])


if __name__ == "__main__":
    unittest.main()
