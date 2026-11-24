"""Test del livello servizi sugli scenari noti (S1-S5), sugli errori e sulle scritture.

Esecuzione:  python -m unittest discover tests
"""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from backend.db import connect
from mcp_server.modelli import RigaRichiesta
from mcp_server.servizi import ErroreMagazzino, MagazzinoService
from tests.utili import copia_database


class BaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="magazzino_test_")
        self.addCleanup(self._tmp.cleanup)
        self.db = copia_database(Path(self._tmp.name))
        self.servizio = MagazzinoService(db_file=self.db)

    def righe(self, **kv):
        return [RigaRichiesta(codice_articolo=k.replace("_", "-"), quantita=v) for k, v in kv.items()]

    def sql(self, query: str, params: tuple = ()) -> list[sqlite3.Row]:
        """Esegue una query di controllo e chiude subito la connessione (su Windows un file
        di database con una connessione aperta non si può cancellare)."""
        with closing(connect(self.db)) as conn:
            return conn.execute(query, params).fetchall()

    def giacenza_coerente(self):
        """Invariante del registro: giacenza = somma dei movimenti, per ogni articolo e ubicazione."""
        errati = self.sql(
            "SELECT g.articolo_codice FROM giacenza g LEFT JOIN movimento_magazzino m "
            "ON m.articolo_codice = g.articolo_codice AND m.ubicazione_codice = g.ubicazione_codice "
            "GROUP BY g.articolo_codice, g.ubicazione_codice HAVING g.quantita != COALESCE(SUM(m.quantita), 0)")
        self.assertEqual(errati, [])


class TestLettura(BaseTest):
    def test_data_di_riferimento_dal_database(self):
        self.assertEqual(self.servizio.oggi(), date(2026, 11, 6))

    def test_cerca_articoli_trova_per_parole(self):
        r = self.servizio.cerca_articoli("magnetotermico C16 1P+N")
        codici = {a.codice for a in r.articoli}
        self.assertIn("MT-1PN-C16-VLT", codici)
        self.assertIn("MT-1PN-C16-PRC", codici)

    def test_cerca_articoli_tollera_formati_diversi_di_sezione(self):
        # '3x2,5' e 'FG16OR16 3G2.5' devono trovare gli stessi cavi
        a = {x.codice for x in self.servizio.cerca_articoli("cavo 3x2,5").articoli}
        b = {x.codice for x in self.servizio.cerca_articoli("FG16OR16 3G2.5").articoli}
        self.assertEqual(a, {"FG16OR16-3G2.5-CVM", "FG16OR16-3G2.5-FLN"})
        self.assertEqual(a, b)

    def test_cerca_articoli_capisce_curva_e_ampere(self):
        # caso reale: "16A curva C" non trovava nulla perché la descrizione dice "C16"
        for domanda in ("magnetotermico 1P+N 16A curva C Voltaris", "magnetotermico 1P+N 16 A curva C Voltaris"):
            codici = [a.codice for a in self.servizio.cerca_articoli(domanda).articoli]
            self.assertIn("MT-1PN-C16-VLT", codici, domanda)
            self.assertFalse([c for c in codici if "B16" in c or "D16" in c], domanda)

    def test_cerca_articoli_senza_curva_propone_tutte_le_curve(self):
        codici = {a.codice for a in self.servizio.cerca_articoli("magnetotermico 1P+N 16A Voltaris").articoli}
        self.assertTrue({"MT-1PN-B16-VLT", "MT-1PN-C16-VLT"} <= codici)

    def test_cerca_articoli_ignora_parole_vuote(self):
        self.assertEqual(self.servizio.cerca_articoli("tipo magnetotermico").totale_trovati,
                         self.servizio.cerca_articoli("magnetotermico").totale_trovati)
        with self.assertRaises(ErroreMagazzino):
            self.servizio.cerca_articoli("curva")

    def test_verifica_giacenza_da_fornitore_e_quantita_suggerita(self):
        g = self.servizio.verifica_giacenza("MT-1PN-C16-VLT")        # esaurito: scorta minima 14, lotto 6
        self.assertEqual((g.giacenza_totale, g.lotto_riordino, g.quantita_suggerita), (0, 6, 30))
        self.assertIn("Tirrenica", g.fornitore_abituale)
        # coincide con quanto consiglia l'elenco sotto scorta
        elenco = self.servizio.articoli_sotto_scorta(codice_articolo="MT-1PN-C16-VLT")
        self.assertEqual(elenco.per_fornitore[0].articoli[0].quantita_suggerita, g.quantita_suggerita)

    def test_verifica_giacenza_senza_suggerimento_se_la_scorta_basta(self):
        g = self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM")
        self.assertIsNone(g.quantita_suggerita)
        self.assertTrue(g.fornitore_abituale)

    def test_verifica_giacenza_senza_suggerimento_se_la_merce_in_arrivo_copre(self):
        g = self.servizio.verifica_giacenza("ID-2P-40-030-A-VLT")    # esaurito ma 12 pezzi in arrivo
        self.assertEqual(g.in_arrivo_totale, 12)
        coperto = g.giacenza_totale + g.in_arrivo_totale >= g.scorta_minima
        self.assertEqual(g.quantita_suggerita is None, coperto)

    def test_sotto_scorta_per_un_solo_articolo(self):
        r = self.servizio.articoli_sotto_scorta(codice_articolo="MT-1PN-C16-VLT")
        self.assertEqual(r.totale_articoli, 1)
        self.assertEqual(r.per_fornitore[0].articoli[0].codice, "MT-1PN-C16-VLT")
        self.assertEqual(self.servizio.articoli_sotto_scorta(codice_articolo="FG16OR16-3G2.5-CVM").totale_articoli, 0)
        with self.assertRaises(ErroreMagazzino):
            self.servizio.articoli_sotto_scorta(codice_articolo="NON-ESISTE")

    def test_cerca_articoli_senza_risultati_suggerisce(self):
        r = self.servizio.cerca_articoli("idraulico rubinetto")
        self.assertEqual(r.totale_trovati, 0)
        self.assertIn("Nessun articolo", r.suggerimento)

    def test_cerca_articoli_limita_e_segnala(self):
        r = self.servizio.cerca_articoli("LED", limite=3)
        self.assertEqual(r.mostrati, 3)
        self.assertGreater(r.totale_trovati, 3)
        self.assertIn("restringere", r.suggerimento)

    def test_cerca_articoli_richiede_un_criterio(self):
        with self.assertRaises(ErroreMagazzino):
            self.servizio.cerca_articoli("")

    def test_S1_esaurito_con_equivalente_disponibile(self):
        g = self.servizio.verifica_giacenza("MT-1PN-C16-VLT")
        self.assertEqual((g.giacenza_totale, g.stato_scorta, g.in_arrivo_totale), (0, "ESAURITO", 0))
        alt = self.servizio.trova_alternative("MT-1PN-C16-VLT")
        self.assertEqual([(a.codice, a.giacenza) for a in alt.alternative], [("MT-1PN-C16-PRC", 48)])

    def test_S2_articolo_ed_equivalente_esauriti_uno_in_arrivo(self):
        g = self.servizio.verifica_giacenza("ID-2P-40-030-A-VLT")
        self.assertEqual(g.giacenza_totale, 0)
        self.assertEqual(g.in_arrivo_totale, 12)
        self.assertFalse(g.ordini_in_arrivo[0].in_ritardo)
        alt = self.servizio.trova_alternative("ID-2P-40-030-A-VLT")
        self.assertEqual([a.giacenza for a in alt.alternative], [0])
        self.assertIn("esauriti", alt.nota)

    def test_S3_disponibilita_parziale_di_un_cavo(self):
        g = self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM", quantita_richiesta=200)
        self.assertEqual(g.giacenza_totale, 150)
        self.assertFalse(g.richiesta.disponibile)
        self.assertEqual(g.richiesta.mancante, 50)
        alt = self.servizio.trova_alternative("FG16OR16-3G2.5-CVM", quantita=200)
        self.assertEqual((alt.alternative[0].codice, alt.alternative[0].copre_richiesta), ("FG16OR16-3G2.5-FLN", True))

    def test_S4_ordine_in_ritardo_in_testa_all_elenco(self):
        elenco = self.servizio.ordini_fornitore_aperti()
        primo = elenco.ordini[0]
        self.assertTrue(primo.in_ritardo)
        self.assertIn("Lucesud", primo.fornitore)
        self.assertEqual([o.numero for o in self.servizio.ordini_fornitore_aperti(solo_in_ritardo=True).ordini], [primo.numero])

    def test_S5_la_bozza_e_distinguibile_dagli_ordini_in_arrivo(self):
        stati = {o.stato for o in self.servizio.ordini_fornitore_aperti().ordini}
        self.assertEqual(stati, {"BOZZA", "INVIATO"})
        bozza = next(o for o in self.servizio.ordini_fornitore_aperti().ordini if o.stato == "BOZZA")
        self.assertFalse(bozza.in_ritardo)
        # la merce in bozza non conta come "in arrivo"
        g = self.servizio.verifica_giacenza(bozza.righe[0].codice_articolo)
        self.assertEqual(g.in_arrivo_totale, 0)

    def test_sotto_scorta_raggruppa_per_fornitore_e_suggerisce_lotti(self):
        r = self.servizio.articoli_sotto_scorta(limite=60)
        self.assertGreater(r.totale_articoli, 0)
        self.assertEqual((r.totale_articoli, r.mostrati), (r.totale_articoli, r.totale_articoli))
        self.assertEqual(r.totale_articoli, sum(len(g.articoli) for g in r.per_fornitore))
        self.assertIsNone(r.nota)
        for gruppo in r.per_fornitore:
            for a in gruppo.articoli:
                (lotto,) = self.sql("SELECT lotto_riordino FROM articolo WHERE codice = ?", (a.codice,))[0]
                self.assertEqual(a.quantita_suggerita % lotto, 0)
                self.assertLess(a.giacenza + (a.in_arrivo or 0), a.scorta_minima)

    def test_sotto_scorta_mostra_i_piu_urgenti_e_dice_che_ce_ne_sono_altri(self):
        r = self.servizio.articoli_sotto_scorta()                          # limite predefinito: 20
        completo = self.servizio.articoli_sotto_scorta(limite=60)
        self.assertEqual((r.mostrati, r.totale_articoli), (20, completo.totale_articoli))
        self.assertIn(f"Mostrati i 20 più urgenti su {completo.totale_articoli}", r.nota)
        mostrati = [a for g in r.per_fornitore for a in g.articoli]
        esauriti_totali = [a.codice for g in completo.per_fornitore for a in g.articoli if a.giacenza == 0]
        self.assertTrue(set(esauriti_totali) <= {a.codice for a in mostrati})   # gli esauriti non restano mai fuori
        self.assertEqual(self.servizio.articoli_sotto_scorta(limite=3).mostrati, 3)
        self.assertEqual(self.servizio.articoli_sotto_scorta(limite=9999).mostrati, completo.mostrati)   # tetto massimo
        self.assertEqual(self.servizio.articoli_sotto_scorta(limite=0).mostrati, 1)

    def test_la_data_di_lavoro_e_quella_reale_non_quella_di_creazione_del_database(self):
        from unittest import mock
        from datetime import date as d
        servizio = MagazzinoService(db_file=self.db)             # il database è stato generato "il 6 novembre 2026"
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(servizio.oggi(), d.today())
            self.assertEqual(servizio._adesso()[:10], d.today().isoformat())
            o = servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12))
            self.assertEqual(o.data_emissione, d.today().isoformat())
        with mock.patch.dict("os.environ", {"MAGAZZINO_OGGI": "2027-01-15"}):
            self.assertEqual(servizio.oggi(), d(2027, 1, 15))     # la variabile fissa la data (test, demo)
        self.assertEqual(MagazzinoService(db_file=self.db, oggi=d(2026, 3, 1)).oggi(), d(2026, 3, 1))

    def test_risposte_compatte_senza_campi_vuoti_e_di_dimensione_contenuta(self):
        import json
        testo = self.servizio.articoli_sotto_scorta().model_dump_json()
        self.assertLess(len(testo), 5000)                  # l'harness taglia a 6000: l'elenco predefinito ci sta intero
        self.assertNotIn("null", testo)
        self.assertNotIn("lotto_riordino", testo)
        self.assertNotIn("stato_scorta", testo)
        g = json.loads(self.servizio.verifica_giacenza("MT-1PN-C16-VLT").model_dump_json())
        self.assertEqual(g["quantita_suggerita"], 30)
        senza = json.loads(self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM").model_dump_json())
        self.assertNotIn("quantita_suggerita", senza)      # assente = nessun suggerimento
        self.assertNotIn("richiesta", senza)
        self.assertNotIn(None, senza.values())

    def test_sotto_scorta_filtro_fornitore_e_inclusione_coperti(self):
        solo = self.servizio.articoli_sotto_scorta(fornitore="Lucesud")
        self.assertEqual([g.fornitore for g in solo.per_fornitore], ["Lucesud Forniture S.r.l."])
        # S4: i proiettori hanno un ordine in ritardo che li copre, ma compaiono se si includono i coperti
        con_coperti = self.servizio.articoli_sotto_scorta(fornitore="Lucesud", includi_coperti_da_ordini=True)
        self.assertGreater(con_coperti.totale_articoli, solo.totale_articoli)

    def test_fornitore_ambiguo_o_inesistente(self):
        with self.assertRaisesRegex(ErroreMagazzino, "Nessun fornitore"):
            self.servizio.articoli_sotto_scorta(fornitore="Zeta")
        with self.assertRaisesRegex(ErroreMagazzino, "più fornitori"):
            self.servizio.articoli_sotto_scorta(fornitore="S.r.l.")

    def test_articolo_inesistente_suggerisce_simili(self):
        with self.assertRaisesRegex(ErroreMagazzino, "Codici simili"):
            self.servizio.verifica_giacenza("MT-1PN-C16")
        with self.assertRaisesRegex(ErroreMagazzino, "non trovato"):
            self.servizio.trova_alternative("XXX-000")

    def test_codice_articolo_insensibile_a_maiuscole_e_spazi(self):
        self.assertEqual(self.servizio.verifica_giacenza("  mt-1pn-c16-vlt ").codice, "MT-1PN-C16-VLT")


class TestOrdiniFornitore(BaseTest):
    def test_crea_ordine_calcola_numero_date_prezzi_e_origine(self):
        o = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12), note="Riordino urgente")
        self.assertEqual(o.numero, "OF-2026-0182")  # il seed arriva a 0181
        self.assertEqual((o.stato, o.origine, o.note), ("INVIATO", "AGENTE", "Riordino urgente"))
        self.assertEqual((o.data_emissione, o.data_consegna_prevista), ("2026-11-06", "2026-11-09"))  # lead time 3 gg
        self.assertGreater(o.righe[0].prezzo_unitario, 0)
        self.assertEqual(self.servizio.verifica_giacenza("MT-1PN-C16-VLT").in_arrivo_totale, 12)

    def test_crea_ordine_in_bozza_non_conta_come_in_arrivo(self):
        o = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12), stato="BOZZA")
        self.assertEqual(o.stato, "BOZZA")
        self.assertEqual(self.servizio.verifica_giacenza("MT-1PN-C16-VLT").in_arrivo_totale, 0)

    def test_crea_ordine_quantita_non_multipla_del_lotto(self):
        with self.assertRaisesRegex(ErroreMagazzino, "multiplo del lotto.*prova con 12"):
            self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=7))

    def test_crea_ordine_articolo_di_altro_fornitore(self):
        with self.assertRaisesRegex(ErroreMagazzino, "fornito da"):
            self.servizio.crea_ordine_fornitore("Lucesud", self.righe(MT_1PN_C16_VLT=12))

    def test_crea_ordine_input_non_validi(self):
        casi = [("Tirrenica", [], "almeno una riga"),
                ("Tirrenica", self.righe(MT_1PN_C16_VLT=0), "maggiore di zero"),
                ("Tirrenica", self.righe(MT_1PN_C16_VLT=-6), "maggiore di zero"),
                ("Tirrenica", self.righe(XXX_999=6), "non trovato"),
                ("Nessuno", self.righe(MT_1PN_C16_VLT=6), "Nessun fornitore"),
                ("Tirrenica", self.righe(MT_1PN_C16_VLT=6) * 2, "più volte")]
        for fornitore, righe, atteso in casi:
            with self.subTest(atteso=atteso, fornitore=fornitore):
                with self.assertRaisesRegex(ErroreMagazzino, atteso):
                    self.servizio.crea_ordine_fornitore(fornitore, righe)

    def test_ordine_rifiutato_non_lascia_tracce(self):
        prima = self.sql("SELECT COUNT(*) FROM ordine_fornitore")[0][0]
        with self.assertRaises(ErroreMagazzino):  # la seconda riga è invalida: nulla va scritto
            self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12, MT_1PN_C16_PRC=7))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM ordine_fornitore")[0][0], prima)

    def test_numerazione_progressiva(self):
        a = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12))
        b = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_PRC=12))
        self.assertEqual((a.numero, b.numero), ("OF-2026-0182", "OF-2026-0183"))


class TestCaricoMerce(BaseTest):
    def test_carico_completo_aggiorna_giacenza_ordine_e_registro(self):
        o = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12))
        prima = self.servizio.verifica_giacenza("MT-1PN-C16-VLT").giacenza_totale
        r = self.servizio.registra_carico_merce(o.numero)
        self.assertEqual((r.stato_ordine, r.ordine_completo), ("RICEVUTO", True))
        self.assertEqual(r.righe_caricate[0].quantita_caricata, 12)
        self.assertEqual(self.servizio.verifica_giacenza("MT-1PN-C16-VLT").giacenza_totale, prima + 12)
        mov = self.sql("SELECT * FROM movimento_magazzino WHERE riferimento = ?", (o.numero,))[0]
        self.assertEqual((mov["tipo"], mov["origine"], mov["operatore"], mov["quantita"]), ("CARICO", "AGENTE", "Agente AI", 12))
        self.giacenza_coerente()

    def test_carico_parziale_poi_completamento(self):
        o = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12, MT_1PN_C16_PRC=12))
        r1 = self.servizio.registra_carico_merce(o.numero, self.righe(MT_1PN_C16_VLT=6))
        self.assertEqual((r1.stato_ordine, r1.ordine_completo, r1.righe_caricate[0].quantita_residua), ("PARZIALE", False, 6))
        r2 = self.servizio.registra_carico_merce(o.numero)  # carica tutto il residuo
        self.assertEqual((r2.stato_ordine, len(r2.righe_caricate)), ("RICEVUTO", 2))
        self.giacenza_coerente()

    def test_carico_sulla_merce_in_arrivo_S2(self):
        r = self.servizio.registra_carico_merce("OF-2026-0179")
        self.assertEqual(r.righe_caricate[0].codice_articolo, "ID-2P-40-030-A-VLT")
        g = self.servizio.verifica_giacenza("ID-2P-40-030-A-VLT")
        self.assertEqual((g.giacenza_totale, g.in_arrivo_totale), (12, 0))
        self.giacenza_coerente()

    def test_carico_ordine_in_bozza_rifiutato_S5(self):
        bozza = next(o for o in self.servizio.ordini_fornitore_aperti().ordini if o.stato == "BOZZA")
        with self.assertRaisesRegex(ErroreMagazzino, "bozza"):
            self.servizio.registra_carico_merce(bozza.numero)

    def test_carico_due_volte_rifiutato(self):
        o = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12))
        self.servizio.registra_carico_merce(o.numero)
        with self.assertRaisesRegex(ErroreMagazzino, "già ricevuto"):
            self.servizio.registra_carico_merce(o.numero)

    def test_carico_errori_di_input(self):
        o = self.servizio.crea_ordine_fornitore("Tirrenica", self.righe(MT_1PN_C16_VLT=12))
        casi = [("OF-9999-0001", None, "non trovato"),
                (o.numero, self.righe(MT_1PN_C16_VLT=18), "restano da ricevere 12"),
                (o.numero, self.righe(MT_1PN_C16_PRC=6), "non fa parte"),
                (o.numero, self.righe(MT_1PN_C16_VLT=0), "maggiore di zero"),
                (o.numero, [], "vuoto")]
        for numero, righe, atteso in casi:
            with self.subTest(atteso=atteso):
                with self.assertRaisesRegex(ErroreMagazzino, atteso):
                    self.servizio.registra_carico_merce(numero, righe)
        self.assertEqual(self.servizio.verifica_giacenza("MT-1PN-C16-VLT").giacenza_totale, 0)  # nulla è cambiato

    def test_carico_entra_nell_ubicazione_di_prelievo_non_in_riserva(self):
        # un articolo con ubicazione di riserva (zona R): la merce nuova deve entrare fuori dalla zona R
        codice, riserva = self.sql(
            "SELECT m.articolo_codice, m.ubicazione_codice FROM movimento_magazzino m "
            "JOIN ubicazione u ON u.codice = m.ubicazione_codice WHERE u.zona = 'R' LIMIT 1")[0]
        self.servizio.registra_rettifica(codice, 10, "Differenza inventariale", ubicazione=riserva)
        fornitore, lotto = self.sql(
            "SELECT f.ragione_sociale, a.lotto_riordino FROM articolo a JOIN fornitore f ON f.id = a.fornitore_id "
            "WHERE a.codice = ?", (codice,))[0]
        o = self.servizio.crea_ordine_fornitore(fornitore, [RigaRichiesta(codice_articolo=codice, quantita=lotto)])
        r = self.servizio.registra_carico_merce(o.numero)
        self.assertFalse(r.righe_caricate[0].ubicazione.startswith("R-"))
        self.giacenza_coerente()


CAVO = "FG16OR16-3G2.5-CVM"


def riga(codice, quantita):
    return RigaRichiesta(codice_articolo=codice, quantita=quantita)


class TestVenditaBanco(BaseTest):
    def test_vendita_scarica_e_registra_movimento_con_cliente(self):
        prima = self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM").giacenza_totale     # 150
        r = self.servizio.registra_vendita_banco([riga(CAVO, 20)], "Rossi")
        self.assertEqual(r.riferimento, "Banco - Rossi")
        self.assertEqual((r.righe[0].quantita, r.righe[0].giacenza_dopo), (20, prima - 20))
        self.assertIsNone(r.articoli_sotto_scorta)
        mov = self.sql("SELECT tipo, quantita, riferimento, causale, origine FROM movimento_magazzino "
                       "WHERE origine = 'AGENTE'")
        self.assertEqual(sum(m["quantita"] for m in mov), -20)
        self.assertTrue(all((m["tipo"], m["causale"], m["riferimento"]) == ("SCARICO", "Vendita al banco", "Banco - Rossi")
                            for m in mov))
        self.giacenza_coerente()

    def test_senza_riferimento_il_movimento_e_semplicemente_banco(self):
        r = self.servizio.registra_vendita_banco([riga(CAVO, 1)])
        self.assertEqual(r.riferimento, "Banco")

    def test_prelievo_prima_dalla_scorta_poi_dalla_riserva(self):
        codice, riserva = self.sql(
            "SELECT m.articolo_codice, m.ubicazione_codice FROM movimento_magazzino m "
            "JOIN ubicazione u ON u.codice = m.ubicazione_codice WHERE u.zona = 'R' LIMIT 1")[0]
        self.servizio.registra_rettifica(codice, 10, "Differenza inventariale", ubicazione=riserva)
        ubicazioni = {u[0]: u[1] for u in self.sql(
            "SELECT ubicazione_codice, quantita FROM giacenza WHERE articolo_codice = ?", (codice,))}
        prelievo = sum(q for u, q in ubicazioni.items() if not u.startswith("R-"))
        r = self.servizio.registra_vendita_banco([RigaRichiesta(codice_articolo=codice, quantita=prelievo)])
        self.assertNotIn("R-", r.righe[0].prelevata_da)               # basta il prelievo: la riserva non si tocca
        r = self.servizio.registra_vendita_banco([RigaRichiesta(codice_articolo=codice, quantita=3)])
        self.assertTrue(r.righe[0].prelevata_da.startswith("R-"))     # il prelievo è vuoto: si scende in riserva
        self.giacenza_coerente()

    def test_vendita_su_piu_ubicazioni_fa_un_movimento_per_ubicazione(self):
        codice, riserva = self.sql(
            "SELECT m.articolo_codice, m.ubicazione_codice FROM movimento_magazzino m "
            "JOIN ubicazione u ON u.codice = m.ubicazione_codice WHERE u.zona = 'R' LIMIT 1")[0]
        self.servizio.registra_rettifica(codice, 10, "Differenza inventariale", ubicazione=riserva)
        totale = self.servizio.verifica_giacenza(codice).giacenza_totale
        r = self.servizio.registra_vendita_banco([RigaRichiesta(codice_articolo=codice, quantita=totale)])
        self.assertGreaterEqual(len(r.righe[0].prelevata_da.split(", ")), 2)
        self.assertEqual((r.righe[0].giacenza_dopo, r.righe[0].stato_scorta), (0, "ESAURITO"))
        self.assertEqual(r.articoli_sotto_scorta, [codice])
        self.giacenza_coerente()

    def test_vendita_oltre_la_giacenza_e_rifiutata_per_intero(self):
        prima = self.sql("SELECT COUNT(*) FROM movimento_magazzino")[0][0]
        with self.assertRaisesRegex(ErroreMagazzino, "Nessuna riga della vendita"):
            self.servizio.registra_vendita_banco(self.righe(MT_1PN_C16_VLT=1) + [riga(CAVO, 10)])   # MT-1PN-C16-VLT è esaurito
        self.assertEqual(self.sql("SELECT COUNT(*) FROM movimento_magazzino")[0][0], prima)
        self.giacenza_coerente()

    def test_vendita_segnala_gli_articoli_che_restano_sotto_scorta(self):
        g = self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM")                 # 150 su scorta minima 80
        r = self.servizio.registra_vendita_banco([riga(CAVO, g.giacenza_totale - 10)])
        self.assertEqual((r.righe[0].stato_scorta, r.articoli_sotto_scorta), ("SOTTO_SCORTA", ["FG16OR16-3G2.5-CVM"]))

    def test_richieste_non_valide(self):
        for righe, atteso in [([], "almeno una riga"),
                              ([riga(CAVO, 0)], "maggiore di zero"),
                              ([riga(CAVO, -3)], "maggiore di zero"),
                              (self.righe(XXX_000=1), "non trovato"),
                              ([RigaRichiesta(codice_articolo="FG16OR16-3G2.5-CVM", quantita=1)] * 2, "più volte")]:
            with self.subTest(atteso=atteso), self.assertRaisesRegex(ErroreMagazzino, atteso):
                self.servizio.registra_vendita_banco(righe)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM movimento_magazzino WHERE origine = 'AGENTE'")[0][0], 0)


class TestRettifica(BaseTest):
    def test_rettifica_negativa_e_positiva(self):
        prima = self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM").giacenza_totale  # 150
        r = self.servizio.registra_rettifica("FG16OR16-3G2.5-CVM", -10, "Merce danneggiata")
        self.assertEqual((r.giacenza_totale_dopo, r.quantita_rettifica), (prima - 10, -10))
        r = self.servizio.registra_rettifica("FG16OR16-3G2.5-CVM", 5, "Differenza inventariale")
        self.assertEqual(r.giacenza_totale_dopo, prima - 5)
        mov = self.sql("SELECT * FROM movimento_magazzino WHERE origine = 'AGENTE' ORDER BY id")
        self.assertEqual([(m["tipo"], m["quantita"], m["causale"]) for m in mov],
                         [("RETTIFICA", -10, "Merce danneggiata"), ("RETTIFICA", 5, "Differenza inventariale")])
        self.giacenza_coerente()

    def test_rettifica_che_rende_negativa_la_giacenza_rifiutata(self):
        with self.assertRaisesRegex(ErroreMagazzino, "negativa"):
            self.servizio.registra_rettifica("FG16OR16-3G2.5-CVM", -151, "Prova")
        self.assertEqual(self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM").giacenza_totale, 150)

    def test_rettifica_su_articolo_esaurito_S1(self):
        with self.assertRaisesRegex(ErroreMagazzino, "negativa"):
            self.servizio.registra_rettifica("MT-1PN-C16-VLT", -1, "Prova")

    def test_rettifica_errori_di_input(self):
        casi = [(("MT-1PN-C16-PRC", 0, "Conteggio"), "zero"),
                (("MT-1PN-C16-PRC", -1, ""), "causale"),
                (("MT-1PN-C16-PRC", -1, "ok"), "causale"),
                (("XXX", -1, "Merce danneggiata"), "non trovato"),
                (("MT-1PN-C16-PRC", -1, "Merce danneggiata", "Z-99-9"), "non esiste")]
        for argomenti, atteso in casi:
            with self.subTest(atteso=atteso):
                with self.assertRaisesRegex(ErroreMagazzino, atteso):
                    self.servizio.registra_rettifica(*argomenti)

    def test_rettifica_su_ubicazione_specifica(self):
        g = self.servizio.verifica_giacenza("FG16OR16-3G2.5-CVM")
        ubic = g.ubicazioni[0].ubicazione
        r = self.servizio.registra_rettifica("FG16OR16-3G2.5-CVM", -5, "Merce danneggiata", ubicazione=ubic.lower())
        self.assertEqual(r.ubicazione, ubic)


if __name__ == "__main__":
    unittest.main()
