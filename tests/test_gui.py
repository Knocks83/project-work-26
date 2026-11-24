"""Test dell'interfaccia web: server vero (uvicorn su una porta libera) e fornitore simulato.

Si verifica l'intero percorso browser→API→agente→server MCP→database, compresi flusso di eventi (SSE),
conferma delle scritture e azzeramento del database. L'HTML della pagina non viene eseguito: qui si
collaudano le API su cui poggia.

Esecuzione:  python -m unittest discover tests
"""
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path

import uvicorn

from gui.app import Configurazione, crea_app
from harness.provider import ErroreProvider
from tests.provider_simulato import ProviderSimulato, chiama, testo
from tests.utili import DATA_RIFERIMENTO, copia_database

ORDINE = dict(fornitore="Tirrenica", righe=[{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 30}])


class ServerDiProva:
    def __init__(self, config: Configurazione):
        self.server = uvicorn.Server(uvicorn.Config(crea_app(config), host="127.0.0.1", port=0, log_level="critical"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        limite = time.time() + 15
        while not self.server.started:
            if time.time() > limite:
                raise RuntimeError("il server di prova non si avvia")
            time.sleep(0.02)
        self.porta = self.server.servers[0].sockets[0].getsockname()[1]
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(20)

    def chiedi(self, metodo: str, percorso: str, corpo=None) -> tuple[int, dict | str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=30)
        try:
            intestazioni = {"Content-Type": "application/json"} if corpo is not None else {}
            conn.request(metodo, percorso, None if corpo is None else json.dumps(corpo), intestazioni)
            r = conn.getresponse()
            dati = r.read().decode("utf-8")
            try:
                return r.status, json.loads(dati)
            except json.JSONDecodeError:
                return r.status, dati
        finally:
            conn.close()

    def eventi_fino_a(self, tipo: str, da: int = 0, timeout: float = 30) -> list[dict]:
        """Legge il flusso SSE finché compare un evento del tipo indicato (compreso)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=timeout)
        trovati = []
        try:
            conn.request("GET", f"/api/eventi?da={da}")
            r = conn.getresponse()
            assert r.status == 200 and r.getheader("Content-Type").startswith("text/event-stream")
            while True:
                riga = r.readline().decode("utf-8")
                if not riga:
                    break
                if riga.startswith("data: ") and riga.strip() != "data: {}":
                    ev = json.loads(riga[6:])
                    trovati.append(ev)
                    if ev["tipo"] == tipo:
                        break
        finally:
            conn.close()
        return trovati


class BaseGui(unittest.TestCase):
    passi: list = []

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        cartella = Path(self._tmp.name)
        self.db = copia_database(cartella)
        self.chiamate_azzera = []
        self.fornitori_richiesti = []

        def fabbrica(nome, modello=None, **opzioni):
            self.fornitori_richiesti.append((nome, modello, opzioni))
            return ProviderSimulato(list(self.passi), modello=modello or "prova")

        self.config = Configurazione(db=self.db, oggi=DATA_RIFERIMENTO, log_dir=cartella / "logs",
                                     fabbrica_provider=fabbrica,
                                     azzera_database=lambda p, o: self.chiamate_azzera.append((p, o)))
        self.srv = ServerDiProva(self.config)
        self.srv.__enter__()
        self.addCleanup(self.srv.__exit__, None, None, None)

    def avvia_sessione(self, passi):
        self.passi = passi
        stato, dati = self.srv.chiedi("POST", "/api/sessione", {"provider": "ollama"})
        self.assertEqual(stato, 201, dati)
        return dati


class TestPaginaEMagazzino(BaseGui):
    def test_pagina_e_configurazione(self):
        stato, html = self.srv.chiedi("GET", "/")
        self.assertEqual(stato, 200)
        self.assertIn("Agente di magazzino", html)
        stato, cfg = self.srv.chiedi("GET", "/api/config")
        self.assertEqual([f["nome"] for f in cfg["fornitori"]], ["ollama", "groq"])
        self.assertTrue(cfg["database_presente"])

    def test_la_pagina_non_inserisce_testo_del_modello_come_html(self):
        # il testo dell'agente e dei tool deve finire sempre in textContent / nodi di testo, mai in innerHTML
        _, html = self.srv.chiedi("GET", "/")
        self.assertNotIn("innerHTML", html)

    def test_la_pagina_ha_la_ricerca_nel_pannello_del_magazzino(self):
        _, html = self.srv.chiedi("GET", "/")
        self.assertIn('id="cerca"', html)
        self.assertIn("function filtra(", html)

    def test_situazione_del_magazzino(self):
        stato, m = self.srv.chiedi("GET", "/api/magazzino")
        self.assertEqual(stato, 200)
        self.assertEqual(m["data_riferimento"], DATA_RIFERIMENTO)
        self.assertEqual(m["esauriti"] + m["sotto_scorta"] + m["ok"], m["articoli"])
        self.assertGreater(m["esauriti"], 0)
        self.assertEqual(m["critici"][0]["stato_scorta"], "ESAURITO")      # i più urgenti per primi
        self.assertTrue(any(o["in_ritardo"] for o in m["ordini_aperti"]))
        self.assertTrue(all(o["stato"] in ("BOZZA", "INVIATO", "PARZIALE") for o in m["ordini_aperti"]))
        self.assertLessEqual(len(m["movimenti"]), 15)

    def test_database_assente(self):
        self.db.unlink()
        self.assertEqual(self.srv.chiedi("GET", "/api/magazzino")[0], 404)
        stato, dati = self.srv.chiedi("POST", "/api/sessione", {"provider": "ollama"})
        self.assertEqual(stato, 409)
        self.assertIn("database", dati["errore"].lower())


class TestSessioneEMessaggi(BaseGui):
    def test_senza_sessione(self):
        self.assertEqual(self.srv.chiedi("POST", "/api/messaggio", {"testo": "ciao"})[0], 409)
        self.assertEqual(self.srv.chiedi("GET", "/api/eventi")[0], 404)
        self.assertEqual(self.srv.chiedi("GET", "/api/stato")[1]["attiva"], False)

    def test_fornitore_sconosciuto_e_opzioni_di_ollama(self):
        self.assertEqual(self.srv.chiedi("POST", "/api/sessione", {"provider": "gpt"})[0], 400)
        self.passi = [testo("ok")]
        self.srv.chiedi("POST", "/api/sessione", {"provider": "ollama", "modello": " m1 ", "num_ctx": 4096, "pensiero": False})
        self.assertEqual(self.fornitori_richiesti[-1], ("ollama", "m1", {"num_ctx": 4096, "pensiero": False}))

    def test_richieste_non_valide(self):
        self.avvia_sessione([testo("ok")])
        self.assertEqual(self.srv.chiedi("POST", "/api/messaggio", {"testo": "   "})[0], 400)
        self.assertEqual(self.srv.chiedi("POST", "/api/messaggio", {"testo": "x" * 2001})[0], 400)
        self.assertEqual(self.srv.chiedi("POST", "/api/conferma", {"approvata": "si"})[0], 400)
        self.assertEqual(self.srv.chiedi("POST", "/api/conferma", {"approvata": True})[0], 409)   # nulla in attesa

    def test_richiesta_di_sola_lettura_con_flusso_di_eventi(self):
        self.avvia_sessione([chiama("verifica_giacenza", codice_articolo="FG16OR16-3G2.5-CVM"),
                             testo("Ci sono 150 m.", token_input=500, token_output=40)])
        stato, _ = self.srv.chiedi("POST", "/api/messaggio", {"testo": "Quanto cavo abbiamo?"})
        self.assertEqual(stato, 202)
        eventi = self.srv.eventi_fino_a("turno_terminato")
        tipi = [e["tipo"] for e in eventi]
        self.assertEqual(tipi[:2], ["sessione_avviata", "turno_avviato"])
        for atteso in ("risposta_modello", "chiamata_tool", "risultato_tool", "turno_concluso", "turno_terminato"):
            self.assertIn(atteso, tipi)
        concluso = next(e for e in eventi if e["tipo"] == "turno_concluso")
        self.assertEqual((concluso["stato"], concluso["risposta"]), ("COMPLETATO", "Ci sono 150 m."))
        self.assertFalse(self.srv.chiedi("GET", "/api/stato")[1]["occupata"])
        self.assertFalse(any(e["tipo"] == "conferma_in_attesa" for e in eventi))

    def test_chi_si_collega_dopo_riceve_tutta_la_cronologia(self):
        self.avvia_sessione([testo("Risposta.")])
        self.srv.chiedi("POST", "/api/messaggio", {"testo": "Ciao"})
        self.srv.eventi_fino_a("turno_terminato")
        di_nuovo = self.srv.eventi_fino_a("turno_terminato")              # come dopo un ricaricamento della pagina
        self.assertIn("turno_concluso", [e["tipo"] for e in di_nuovo])
        resto = self.srv.eventi_fino_a("turno_terminato", da=len(di_nuovo) - 1)
        self.assertEqual([e["tipo"] for e in resto], ["turno_terminato"])

    def test_errore_del_fornitore_arriva_all_operatore(self):
        self.avvia_sessione([ErroreProvider("modello non raggiungibile", ripetibile=False)])
        self.srv.chiedi("POST", "/api/messaggio", {"testo": "Ciao"})
        concluso = next(e for e in self.srv.eventi_fino_a("turno_terminato") if e["tipo"] == "turno_concluso")
        self.assertEqual(concluso["stato"], "ERRORE_PROVIDER")
        self.assertIn("non raggiungibile", concluso["risposta"])

    def test_nuova_sessione_chiude_la_precedente(self):
        prima = self.avvia_sessione([testo("uno")])
        seconda = self.avvia_sessione([testo("due")])
        self.assertNotEqual(prima["registro"], seconda["registro"])
        self.srv.chiedi("POST", "/api/messaggio", {"testo": "Ciao"})
        concluso = next(e for e in self.srv.eventi_fino_a("turno_terminato") if e["tipo"] == "turno_concluso")
        self.assertEqual(concluso["risposta"], "due")


class TestConfermaDelleScritture(BaseGui):
    def attendi_conferma(self):
        eventi = self.srv.eventi_fino_a("conferma_in_attesa")
        return eventi[-1]

    def test_scrittura_approvata(self):
        self.avvia_sessione([chiama("crea_ordine_fornitore", **ORDINE), testo("Ordine creato.")])
        self.srv.chiedi("POST", "/api/messaggio", {"testo": "Crea l'ordine"})
        richiesta = self.attendi_conferma()
        self.assertEqual(richiesta["tool"], "crea_ordine_fornitore")
        self.assertEqual(richiesta["argomenti"]["fornitore"], "Tirrenica")

        stato = self.srv.chiedi("GET", "/api/stato")[1]
        self.assertTrue(stato["occupata"])
        self.assertEqual(stato["in_attesa_conferma"]["tool"], "crea_ordine_fornitore")
        self.assertEqual(self.srv.chiedi("POST", "/api/messaggio", {"testo": "intanto..."})[0], 409)   # occupato
        self.assertFalse(any(o["origine"] == "AGENTE" for o in self.srv.chiedi("GET", "/api/magazzino")[1]["ordini_aperti"]))

        self.assertEqual(self.srv.chiedi("POST", "/api/conferma", {"approvata": True})[0], 200)
        eventi = self.srv.eventi_fino_a("turno_terminato")
        self.assertTrue(next(e for e in eventi if e["tipo"] == "conferma_esito")["approvata"])
        ordini = self.srv.chiedi("GET", "/api/magazzino")[1]["ordini_aperti"]
        creato = [o for o in ordini if o["origine"] == "AGENTE"]
        self.assertEqual(len(creato), 1)
        self.assertEqual(creato[0]["ordinato"], 30)
        self.assertIsNone(self.srv.chiedi("GET", "/api/stato")[1]["in_attesa_conferma"])

    def test_scrittura_rifiutata_con_motivo(self):
        self.avvia_sessione([chiama("crea_ordine_fornitore", **ORDINE), testo("Non ho creato l'ordine.")])
        self.srv.chiedi("POST", "/api/messaggio", {"testo": "Crea l'ordine"})
        self.attendi_conferma()
        self.srv.chiedi("POST", "/api/conferma", {"approvata": False, "motivo": "quantità sbagliata"})
        eventi = self.srv.eventi_fino_a("turno_terminato")
        esito = next(e for e in eventi if e["tipo"] == "conferma_esito")
        self.assertEqual((esito["approvata"], esito["motivo"]), (False, "quantità sbagliata"))
        m = self.srv.chiedi("GET", "/api/magazzino")[1]
        self.assertFalse(any(o["origine"] == "AGENTE" for o in m["ordini_aperti"]))

    def test_chiudere_la_sessione_con_una_conferma_pendente_la_rifiuta(self):
        self.avvia_sessione([chiama("crea_ordine_fornitore", **ORDINE), testo("fine")])
        self.srv.chiedi("POST", "/api/messaggio", {"testo": "Crea l'ordine"})
        self.attendi_conferma()
        self.assertEqual(self.srv.chiedi("POST", "/api/database/azzera", {})[0], 200)
        self.assertEqual(len(self.chiamate_azzera), 1)
        self.assertEqual(self.srv.chiedi("GET", "/api/stato")[1]["attiva"], False)
        m = self.srv.chiedi("GET", "/api/magazzino")[1]
        self.assertFalse(any(o["origine"] == "AGENTE" for o in m["ordini_aperti"]))


class TestAzzeramento(BaseGui):
    def test_azzerare_chiude_la_sessione_e_usa_il_database_configurato(self):
        self.avvia_sessione([testo("ok")])
        stato, _ = self.srv.chiedi("POST", "/api/database/azzera", {})
        self.assertEqual(stato, 200)
        self.assertEqual(self.chiamate_azzera, [(self.db, DATA_RIFERIMENTO)])
        self.assertFalse(self.srv.chiedi("GET", "/api/stato")[1]["attiva"])

    def test_errore_nella_rigenerazione(self):
        def guasta(percorso, oggi):
            raise RuntimeError("disco pieno")
        self.config.azzera_database = guasta
        stato, dati = self.srv.chiedi("POST", "/api/database/azzera", {})
        self.assertEqual(stato, 500)
        self.assertIn("disco pieno", dati["errore"])


@unittest.skipIf(os.name == "nt", "su Windows il segnale Ctrl+C non si può inviare a un processo figlio in questo modo")
class TestChiusuraConCtrlC(unittest.TestCase):
    def test_ctrl_c_chiude_il_server_anche_con_il_browser_collegato(self):
        # caso reale: il flusso di eventi aperto dal browser impediva a Ctrl+C di terminare il processo
        with tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True) as d:
            db = copia_database(Path(d))
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                porta = s.getsockname()[1]
            proc = subprocess.Popen([sys.executable, "-m", "gui", "--port", str(porta), "--log-dir", str(Path(d) / "logs")],
                                    cwd=Path(__file__).resolve().parent.parent, env=dict(os.environ, MAGAZZINO_DB=str(db)),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            for _ in range(100):
                try:
                    socket.create_connection(("127.0.0.1", porta), 0.2).close()
                    break
                except OSError:
                    time.sleep(0.1)
            conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=20)
            conn.request("POST", "/api/sessione", json.dumps({"provider": "ollama"}), {"Content-Type": "application/json"})
            self.assertEqual(conn.getresponse().status, 201)
            flusso = http.client.HTTPConnection("127.0.0.1", porta, timeout=20)
            flusso.request("GET", "/api/eventi?da=0")
            flusso.getresponse().readline()                         # flusso aperto e in ascolto
            proc.send_signal(signal.SIGINT)
            try:
                uscita = proc.wait(15)
            except subprocess.TimeoutExpired:
                self.fail("il processo non si chiude con Ctrl+C")
            finally:
                flusso.close()
                conn.close()
            testo_uscita = proc.stdout.read()
            proc.stdout.close()
            self.assertEqual(uscita, 0)
            self.assertNotIn("Traceback", testo_uscita)


class TestRigenerazioneReale(unittest.TestCase):
    def test_il_seed_viene_rilanciato_con_la_data_reale_se_non_se_ne_fissa_una(self):
        from contextlib import closing
        from backend.db import connect, leggi_data_riferimento
        from gui.app import rigenera_database
        with tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True) as d:
            db = copia_database(Path(d))
            with closing(connect(db)) as conn:
                conn.execute("DELETE FROM movimento_magazzino WHERE origine = 'SEED'")
                prima = conn.execute("SELECT COUNT(*) FROM movimento_magazzino").fetchone()[0]
            rigenera_database(db, None)
            with closing(connect(db)) as conn:
                self.assertGreater(conn.execute("SELECT COUNT(*) FROM movimento_magazzino").fetchone()[0], prima)
                self.assertEqual(leggi_data_riferimento(conn), date.today())


if __name__ == "__main__":
    unittest.main()
