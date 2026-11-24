"""Test end-to-end: il server viene avviato come processo (stdio) e usato da un vero client MCP.

Esecuzione:  python -m unittest discover tests
"""
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from tests.utili import RADICE, copia_database

TOOL_LETTURA = {"cerca_articoli", "verifica_giacenza", "trova_alternative",
                "articoli_sotto_scorta", "ordini_fornitore_aperti"}
TOOL_SCRITTURA = {"crea_ordine_fornitore", "registra_carico_merce", "registra_rettifica",
                  "registra_vendita_banco"}


class TestServerStdio(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # il processo del server può tenere il file ancora per un attimo dopo la chiusura del client
        # (su Windows impedisce di cancellarlo): la pulizia della cartella temporanea tollera l'errore
        self._tmp = tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        db = copia_database(Path(self._tmp.name))
        self.parametri = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"],
                                               cwd=RADICE, env={"MAGAZZINO_DB": str(db)})

    async def test_elenco_tool_e_annotazioni(self):
        async with Client(self.parametri) as client:
            tool = {t.name: t for t in (await client.list_tools()).tools}
        self.assertEqual(set(tool), TOOL_LETTURA | TOOL_SCRITTURA)
        for nome in TOOL_LETTURA:
            self.assertTrue(tool[nome].annotations.read_only_hint, nome)
        for nome in TOOL_SCRITTURA:
            self.assertFalse(tool[nome].annotations.read_only_hint, nome)
        self.assertTrue(tool["registra_rettifica"].annotations.destructive_hint)
        self.assertTrue(tool["registra_vendita_banco"].annotations.destructive_hint)
        for t in tool.values():
            self.assertTrue(t.description and t.output_schema and t.input_schema["properties"], t.name)

    async def test_lettura_restituisce_dati_strutturati(self):
        async with Client(self.parametri) as client:
            r = await client.call_tool("verifica_giacenza",
                                       {"codice_articolo": "FG16OR16-3G2.5-CVM", "quantita_richiesta": 200})
        self.assertFalse(r.is_error)
        self.assertEqual(r.structured_content["giacenza_totale"], 150)
        self.assertEqual(r.structured_content["richiesta"], {"quantita_richiesta": 200, "disponibile": False, "mancante": 50})

    async def test_errore_di_business_e_un_messaggio_leggibile(self):
        async with Client(self.parametri) as client:
            r = await client.call_tool("crea_ordine_fornitore", {
                "fornitore": "Tirrenica", "righe": [{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 7}]})
        self.assertTrue(r.is_error)
        self.assertIn("multiplo del lotto", r.content[0].text)
        self.assertIn("prova con 12", r.content[0].text)

    async def test_parametri_non_validi_sono_rifiutati_dallo_schema(self):
        async with Client(self.parametri) as client:
            r = await client.call_tool("verifica_giacenza", {"codice_articolo": "MT-1PN-C16-VLT", "quantita_richiesta": "molti"})
            r2 = await client.call_tool("verifica_giacenza", {})
        self.assertTrue(r.is_error)
        self.assertTrue(r2.is_error)

    async def test_tool_inesistente(self):
        async with Client(self.parametri) as client:
            r = await client.call_tool("cancella_tutto", {})
        self.assertTrue(r.is_error)

    async def test_ciclo_di_riordino_completo(self):
        """Scenario S1: sotto scorta -> ordine -> carico -> giacenza aggiornata, tutto via protocollo."""
        async with Client(self.parametri) as client:
            sotto = await client.call_tool("articoli_sotto_scorta", {"fornitore": "Tirrenica"})
            articolo = next(a for g in sotto.structured_content["per_fornitore"] for a in g["articoli"]
                            if a["codice"] == "MT-1PN-C16-VLT")
            ordine = await client.call_tool("crea_ordine_fornitore", {
                "fornitore": "Tirrenica",
                "righe": [{"codice_articolo": articolo["codice"], "quantita": articolo["quantita_suggerita"]}]})
            self.assertFalse(ordine.is_error, ordine.content)
            numero = ordine.structured_content["numero"]
            carico = await client.call_tool("registra_carico_merce", {"numero_ordine": numero})
            self.assertEqual(carico.structured_content["stato_ordine"], "RICEVUTO")
            dopo = await client.call_tool("verifica_giacenza", {"codice_articolo": articolo["codice"]})
        self.assertEqual(dopo.structured_content["giacenza_totale"], articolo["quantita_suggerita"])
        self.assertEqual(dopo.structured_content["stato_scorta"], "OK")


if __name__ == "__main__":
    unittest.main()
