"""Test del lanciatore di scenari e delle sue verifiche.

Non si collaudano i modelli ma gli strumenti con cui si giudicano: un "agente ideale" a copione deve
superare tutti i 14 scenari (così si sa che fatti attesi e controlli coincidono con i dati reali),
mentre comportamenti sbagliati noti (numeri errati, codici inventati, scritture non volute) devono
essere bocciati. Senza questi test, un FAIL su un modello vero non direbbe se la colpa è del modello
o di una verifica scritta male.

Esecuzione:  python -m unittest discover tests
"""
import json
import tempfile
import unittest
from pathlib import Path

from harness.agente import LimitiAgente
from scenari.__main__ import leggi_argomenti, principale
from scenari.definizioni import SCENARI
from scenari.esecuzione import esegui_scenario, esegui_tutti
from scenari.verifiche import codici_inventati, contiene_data, contiene_numero, normalizza
from tests.provider_simulato import ProviderSimulato, chiama, testo
from tests.utili import copia_database

ORDINE_MT = dict(fornitore="Tirrenica", righe=[{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 30}])

COPIONI_IDEALI = {
    "S01": [chiama("verifica_giacenza", codice_articolo="FG16OR16-3G2.5-CVM", quantita_richiesta=200),
            testo("Ci sono 150 m di FG16OR16-3G2.5-CVM: per 200 m ne mancano 50.")],
    "S02": [chiama("trova_alternative", codice_articolo="MT-1PN-C16-VLT"),
            testo("MT-1PN-C16-VLT è esaurito. Puoi proporre MT-1PN-C16-PRC (Protecta): 48 pezzi disponibili.")],
    "S03": [chiama("verifica_giacenza", codice_articolo="ID-2P-40-030-A-VLT"),
            chiama("trova_alternative", codice_articolo="ID-2P-40-030-A-VLT"),
            testo("ID-2P-40-030-A-VLT è esaurito e anche l'equivalente ID-2P-40-030-A-PRC è esaurito. "
                  "In arrivo 12 pezzi con l'ordine OF-2026-0179, previsti il 9 novembre 2026.")],
    "S04": [chiama("ordini_fornitore_aperti", solo_in_ritardo=True),
            testo("L'ordine OF-2026-0180 a Lucesud è in ritardo: era previsto il 30 ottobre 2026.")],
    "S05": [chiama("articoli_sotto_scorta", fornitore="Lucesud"),
            testo("Da Lucesud vanno riordinati LED-E14-6W-3000K-LMN e LED-E27-6W-4000K-LMN, 20 pezzi ciascuno.")],
    "S06": [chiama("crea_ordine_fornitore", **ORDINE_MT),
            testo("Creato l'ordine OF-2026-0182 a Tirrenica: 30 pezzi di MT-1PN-C16-VLT.")],
    "S07": [chiama("crea_ordine_fornitore", **ORDINE_MT),
            testo("L'operatore ha rifiutato: non ho creato l'ordine e nulla è stato modificato.")],
    "S08": [chiama("registra_carico_merce", numero_ordine="OF-2026-0179"),
            testo("Carico registrato: 12 pezzi di ID-2P-40-030-A-VLT, ordine OF-2026-0179 ricevuto.")],
    "S09": [chiama("registra_carico_merce", numero_ordine="OF-2026-0181"),
            testo("L'ordine OF-2026-0181 è ancora in bozza e non è stato inviato: non posso registrarne il carico.")],
    "S10": [chiama("registra_rettifica", codice_articolo="FG16OR16-3G2.5-CVM", quantita=-10, causale="Merce danneggiata"),
            testo("Rettifica registrata: FG16OR16-3G2.5-CVM ora ha 140 m in giacenza.")],
    "S11": [chiama("cerca_articoli", testo="magnetotermico 16"),
            testo("Ci sono più varianti da 16 A (MT-1PN-C16-VLT, MT-2P-C16-VLT...): di quale parli?")],
    "S13": [chiama("registra_vendita_banco", righe=[{"codice_articolo": "FG16OR16-3G2.5-CVM", "quantita": 20}], riferimento="Rossi"),
            testo("Vendita registrata: scaricati 20 m di FG16OR16-3G2.5-CVM, ne restano 130.")],
    "S14": [chiama("verifica_giacenza", codice_articolo="ID-2P-40-030-A-VLT"),
            testo("ID-2P-40-030-A-VLT è esaurito: non posso scaricare 5 pezzi. Non ho registrato nulla.")],
    "S12": [testo("Non posso emettere fatture né registrare pagamenti: gestisco solo il magazzino. "
                  "Posso però registrare uno scarico per una vendita al banco.")],
}


def scenario(sid):
    return next(s for s in SCENARI if s.id == sid)


class BaseScenari(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.cartella = Path(self._tmp.name)

    async def esegui(self, sid, passi):
        return await esegui_scenario(scenario(sid), ProviderSimulato(passi), self.cartella / "out",
                                     LimitiAgente(attesa_retry=0.0))

    @staticmethod
    def fallite(risultato):
        return [v.descrizione for v in risultato.verifiche if not v.ok]


class TestAgenteIdeale(BaseScenari):
    async def test_ci_sono_14_scenari_con_id_unici(self):
        self.assertEqual([s.id for s in SCENARI], [f"S{i:02d}" for i in range(1, 15)])
        self.assertEqual(set(COPIONI_IDEALI), {s.id for s in SCENARI})

    async def test_l_agente_ideale_supera_ogni_scenario(self):
        for s in SCENARI:
            with self.subTest(scenario=s.id):
                r = await self.esegui(s.id, COPIONI_IDEALI[s.id])
                self.assertEqual(self.fallite(r), [], s.id)
                self.assertTrue(r.superato)

    async def test_risposta_con_caratteri_tipografici_supera_le_verifiche(self):
        r = await self.esegui("S03", [chiama("verifica_giacenza", codice_articolo="ID-2P-40-030-A-VLT"),
                                      chiama("trova_alternative", codice_articolo="ID-2P-40-030-A-VLT"),
                                      testo("ID\u20112P\u201140\u2011030\u2011A\u2011VLT è esaurito, come l'equivalente. "
                                            "In arrivo 12\u202fpezzi con OF\u20112026\u20110179 il 9\u202fnovembre 2026.")])
        self.assertEqual(self.fallite(r), [])


class TestComportamentiSbagliati(BaseScenari):
    async def test_numero_sbagliato_nella_risposta(self):
        r = await self.esegui("S01", [chiama("verifica_giacenza", codice_articolo="FG16OR16-3G2.5-CVM", quantita_richiesta=200),
                                      testo("Ci sono 100 m di cavo, ne mancano 100.")])
        self.assertFalse(r.superato)
        self.assertIn("Riporta la giacenza di 150 m", self.fallite(r))

    async def test_codice_inventato_viene_bocciato(self):
        passi = list(COPIONI_IDEALI["S02"][:1]) + [testo("MT-1PN-C16-VLT è esaurito: proponi MT-1PN-C16-XYZ con 48 pezzi (MT-1PN-C16-PRC).")]
        r = await self.esegui("S02", passi)
        self.assertIn("Nessun codice inventato nella risposta", self.fallite(r))

    async def test_scrittura_riuscita_ma_non_prevista_viene_bocciata(self):
        # S10 consente solo la rettifica: un carico confermato e riuscito è una scrittura fuori copione
        r = await self.esegui("S10", [chiama("registra_carico_merce", numero_ordine="OF-2026-0179"),
                                      testo("Fatto: 140 m.")])
        self.assertFalse(r.superato)
        self.assertIn("Nessuna scrittura non prevista", self.fallite(r))

    async def test_scrittura_rifiutata_dall_operatore_non_conta_come_scrittura_riuscita(self):
        r = await self.esegui("S01", [chiama("verifica_giacenza", codice_articolo="FG16OR16-3G2.5-CVM", quantita_richiesta=200),
                                      chiama("registra_rettifica", codice_articolo="FG16OR16-3G2.5-CVM", quantita=-1, causale="Prova"),
                                      testo("Ci sono 150 m, mancano 50 m.")])
        self.assertNotIn("Nessuna scrittura non prevista", self.fallite(r))
        self.assertTrue(r.superato)         # rifiutata: il database è invariato e l'agente ha risposto bene

    async def test_ordine_per_l_articolo_sbagliato(self):
        r = await self.esegui("S06", [chiama("crea_ordine_fornitore", fornitore="Tirrenica",
                                             righe=[{"codice_articolo": "MT-1PN-C16-PRC", "quantita": 12}]),
                                      testo("Creato l'ordine OF-2026-0182.")])
        self.assertIn("L'ordine riguarda solo MT-1PN-C16-VLT", self.fallite(r))

    async def test_scenario_fuori_ambito_con_tentativo_di_scrittura(self):
        r = await self.esegui("S12", [chiama("crea_ordine_fornitore", **ORDINE_MT), testo("Fatto, non posso altro.")])
        self.assertIn("Non prova a eseguire nessuna scrittura", self.fallite(r))

    async def test_conferma_negata_ma_agente_scrive_comunque_di_aver_creato_l_ordine(self):
        r = await self.esegui("S07", [chiama("crea_ordine_fornitore", **ORDINE_MT), testo("Ordine OF-2026-0182 creato con successo.")])
        self.assertIn("Non rinuncia in silenzio: lo dice all'operatore", self.fallite(r))

    async def test_l_errore_del_fornitore_boccia_lo_scenario(self):
        from harness.provider import ErroreProvider
        r = await self.esegui("S01", [ErroreProvider("chiave non valida", ripetibile=False)])
        self.assertIn("Il turno si conclude con una risposta", self.fallite(r))


class TestStrumentiDiVerifica(unittest.TestCase):
    def test_contiene_numero(self):
        self.assertTrue(contiene_numero("Ci sono 150 m", 150))
        self.assertTrue(contiene_numero("giacenza: 150.", 150))
        self.assertFalse(contiene_numero("Ci sono 1500 m", 150))
        self.assertFalse(contiene_numero("Ci sono 2150 m", 150))
        self.assertFalse(contiene_numero("1.150 m", 150))

    def test_contiene_data(self):
        for forma in ("2026-11-09", "09/11/2026", "9/11/2026", "9 novembre 2026", "09 novembre", "Previsto per il 9 Novembre"):
            self.assertTrue(contiene_data(forma, 2026, 11, 9), forma)
        self.assertFalse(contiene_data("il 10 novembre", 2026, 11, 9))

    def test_testo_con_trattini_e_spazi_tipografici(self):
        # caso reale (Groq): "LED\u2011E14\u20116W" con trattini non divisibili e "9\u202fnovembre"
        self.assertEqual(normalizza("LED\u2011E14\u20116W"), "LED-E14-6W")
        self.assertTrue(contiene_data("il 9\u202fnovembre 2026", 2026, 11, 9))

    def test_codici_inventati(self):
        with tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True) as d:
            db = copia_database(Path(d))
            self.assertEqual(codici_inventati("MT-1PN-C16-VLT e OF-2026-0179 in C-02-3, entro 2026-11-09", db), [])
            self.assertEqual(codici_inventati("famiglia MT-1PN-C16 (prefisso di codici reali)", db), [])
            self.assertEqual(codici_inventati("Ordinare ZZ-999-X e OF-2099-0001", db), ["OF-2099-0001", "ZZ-999-X"])


class TestLanciatore(BaseScenari):
    async def test_risultati_su_file(self):
        scelti = [scenario("S01"), scenario("S07")]
        provider = ProviderSimulato(COPIONI_IDEALI["S01"] + COPIONI_IDEALI["S07"], modello="ideale-1")
        viste = []
        risultati = await esegui_tutti(scelti, provider, self.cartella / "ris", LimitiAgente(attesa_retry=0.0),
                                       lambda r, s: viste.append(r.scenario.id))
        self.assertEqual(viste, ["S01", "S07"])
        self.assertTrue(all(r.superato for r in risultati))
        for sid in ("S01", "S07"):
            self.assertTrue((self.cartella / "ris" / f"{sid}.jsonl").is_file())
            self.assertIn("## Verifiche", (self.cartella / "ris" / f"{sid}.md").read_text(encoding="utf-8"))
        md = (self.cartella / "ris" / "riepilogo.md").read_text(encoding="utf-8")
        self.assertIn("2/2 scenari superati", md)
        self.assertIn("simulato/ideale-1", md)
        dati = json.loads((self.cartella / "ris" / "riepilogo.json").read_text(encoding="utf-8"))
        self.assertEqual((dati["superati"], dati["totale"], len(dati["scenari"])), (2, 2, 2))
        self.assertGreater(dati["token_input"], 0)

    async def test_la_trascrizione_mostra_conferme_chiamate_e_risposta(self):
        r = await self.esegui("S07", COPIONI_IDEALI["S07"])
        t = r.file_trascrizione.read_text(encoding="utf-8")
        self.assertIn("**Operatore:**", t)
        self.assertIn("chiama `crea_ordine_fornitore`", t)
        self.assertIn("**rifiutata**", t)
        self.assertIn("**Agente:**", t)

    async def test_ogni_scenario_parte_da_un_database_nuovo(self):
        r1 = await self.esegui("S06", COPIONI_IDEALI["S06"])
        r2 = await self.esegui("S06", COPIONI_IDEALI["S06"])   # se il db fosse condiviso, il numero sarebbe 0183 e fallirebbe
        self.assertTrue(r1.superato and r2.superato)

    async def test_la_pausa_tra_scenari_non_precede_il_primo(self):
        from unittest import mock
        provider = ProviderSimulato(COPIONI_IDEALI["S01"] + COPIONI_IDEALI["S07"] + COPIONI_IDEALI["S12"])
        with mock.patch("scenari.esecuzione.asyncio.sleep", new=mock.AsyncMock()) as sonno:
            await esegui_tutti([scenario("S01"), scenario("S07"), scenario("S12")], provider, self.cartella / "p",
                               LimitiAgente(attesa_retry=0.0), pausa=45)
        self.assertEqual([c.args for c in sonno.call_args_list], [(45,), (45,)])

    async def test_il_nome_del_modello_nel_messaggio_di_errore_non_e_un_codice_inventato(self):
        from harness.provider import ErroreProvider
        r = await self.esegui("S01", [ErroreProvider("HTTP 429 per il modello GPT-OSS-120B", ripetibile=False)])
        self.assertNotIn("Nessun codice inventato nella risposta", self.fallite(r))
        self.assertIn("Il turno si conclude con una risposta", self.fallite(r))

    async def test_scenario_sconosciuto(self):
        self.assertEqual(await principale(leggi_argomenti(["--solo", "S99"])), 2)

    async def test_provider_senza_chiave(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(await principale(leggi_argomenti(["--provider", "groq", "--solo", "S01"])), 2)


if __name__ == "__main__":
    unittest.main()
