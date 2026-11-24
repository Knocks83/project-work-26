"""Controlli sui file di dockerizzazione e sull'avvio nel contenitore (senza bisogno di Docker)."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import avvio_contenitore
from tests.utili import RADICE

try:
    import yaml
except ImportError:       # PyYAML non è una dipendenza del progetto: i controlli sul compose si saltano
    yaml = None


class TestAvvioContenitore(unittest.TestCase):
    def test_database_assente_viene_generato_poi_non_viene_toccato(self):
        with tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True) as d:
            percorso = Path(d) / "nuova" / "cartella" / "magazzino.db"
            self.assertTrue(avvio_contenitore.prepara_database(percorso))
            self.assertTrue(percorso.is_file())
            dimensione, modificato = percorso.stat().st_size, percorso.stat().st_mtime_ns
            with mock.patch.object(avvio_contenitore.subprocess, "run") as seed:
                self.assertFalse(avvio_contenitore.prepara_database(percorso))
                seed.assert_not_called()
            self.assertEqual((percorso.stat().st_size, percorso.stat().st_mtime_ns), (dimensione, modificato))

    def test_avvio_lancia_la_gui_su_tutte_le_interfacce_con_il_database_del_volume(self):
        with mock.patch.dict("os.environ", {"MAGAZZINO_DB": "/data/prova.db"}, clear=True), \
             mock.patch.object(avvio_contenitore, "prepara_database") as prepara, \
             mock.patch.object(avvio_contenitore.os, "execv") as esegui, \
             mock.patch.object(avvio_contenitore.os, "chdir"):
            avvio_contenitore.main()
        prepara.assert_called_once_with(Path("/data/prova.db"))
        argomenti = esegui.call_args.args[1]
        self.assertEqual(argomenti[1:5], ["-m", "gui", "--host", "0.0.0.0"])
        self.assertIn("/data/prova.db", argomenti)


class TestFileDocker(unittest.TestCase):
    def leggi(self, nome):
        return (RADICE / nome).read_text(encoding="utf-8")

    def test_dockerfile(self):
        d = self.leggi("Dockerfile")
        self.assertRegex(d, r"(?m)^FROM python:3\.\d+-slim")
        self.assertIn("requirements.txt", d)
        self.assertIn("scripts.avvio_contenitore", d)
        self.assertNotRegex(d, r"(?i)GROQ_API_KEY\s*=\s*\S")          # nessun segreto nell'immagine

    def test_dockerignore_esclude_segreti_dati_e_log(self):
        voci = set(self.leggi(".dockerignore").split())
        for voce in (".env", "logs/", "risultati/", "dati/", "data/*.db", ".git"):
            self.assertIn(voce, voci)

    @unittest.skipIf(yaml is None, "PyYAML non installato")
    def test_compose_solo_app_con_ollama_esterno(self):
        c = yaml.safe_load(self.leggi("docker-compose.yml"))
        self.assertEqual(set(c["services"]), {"app"})          # nessun contenitore per Ollama: l'host si indica nel .env
        app = c["services"]["app"]
        self.assertRegex(app["environment"]["OLLAMA_HOST"], r"^\$\{OLLAMA_HOST:-http://host\.docker\.internal:11434\}$")
        self.assertIn("host.docker.internal:host-gateway", app["extra_hosts"])
        self.assertEqual(app["ports"], ["8000:8000"])           # nessun filtro sull'indirizzo di origine
        self.assertIn("./dati:/data", app["volumes"])           # il database sta nella cartella del progetto
        self.assertNotIn("volumes", c)                          # nessun volume Docker con nome
        # la chiave di Groq arriva dall'ambiente/.env, mai scritta nel file
        self.assertRegex(app["environment"]["GROQ_API_KEY"], r"^\$\{GROQ_API_KEY(:-)?\}$")

    def test_l_indirizzo_di_ollama_del_compose_e_accettato_dal_provider(self):
        from harness.provider_ollama import ProviderOllama
        for valore in ("http://host.docker.internal:11434", "192.168.1.20:11434"):
            with mock.patch.dict("os.environ", {"OLLAMA_HOST": valore}):
                self.assertTrue(ProviderOllama().indirizzo.startswith("http://"))
                self.assertTrue(ProviderOllama().indirizzo.endswith(":11434"))


if __name__ == "__main__":
    unittest.main()
