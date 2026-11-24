"""Test dei fornitori di modelli e della semplificazione degli schemi.

Nessuna rete reale e nessuna chiave: i fornitori parlano con un piccolo server HTTP locale che
risponde con risposte preparate nel formato di Ollama o di Groq/OpenAI e registra ciò che riceve.
Si verifica così la traduzione in entrambe le direzioni (conversazione e tool in uscita, chiamate ai
tool e token in ingresso) e la classificazione degli errori, senza dipendere da un modello.

Esecuzione:  python -m unittest discover tests
"""
import asyncio
import json
import os
import tempfile
import threading
import unittest
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from harness.agente import Agente, LimitiAgente, Stato
from harness.cliente_mcp import ClienteMCP
from harness.conferma import ConfermaAutomatica
from harness.fornitori import crea_provider
from harness.provider import ChiamataTool, DefinizioneTool, ErroreProvider, Messaggio
from harness.provider_ollama import ProviderOllama
from harness.provider_openai import ProviderGroq, ProviderOpenAICompatibile
from harness.__main__ import carica_env
from harness.schema import semplifica_schema
from tests.utili import copia_database

SCHEMA_ORDINE = {
    "$defs": {"RigaRichiesta": {"type": "object", "title": "RigaRichiesta", "required": ["codice_articolo", "quantita"],
                                "properties": {"codice_articolo": {"type": "string", "title": "Codice"},
                                               "quantita": {"type": "integer", "title": "Quantita"}}}},
    "type": "object", "required": ["fornitore", "righe"],
    "properties": {"fornitore": {"type": "string", "title": "Fornitore"},
                   "righe": {"type": "array", "items": {"$ref": "#/$defs/RigaRichiesta"}, "title": "Righe"},
                   "note": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Note"}},
}
TOOL = [
    DefinizioneTool("verifica_giacenza", "Giacenza di un articolo.", {
        "type": "object", "required": ["codice_articolo"],
        "properties": {"codice_articolo": {"type": "string"}}}, sola_lettura=True),
    DefinizioneTool("crea_ordine_fornitore", "Crea un ordine.", SCHEMA_ORDINE, sola_lettura=False),
]
CONVERSAZIONE = [
    Messaggio("utente", "Giacenza del magnetotermico?"),
    Messaggio("assistente", "Controllo.", [ChiamataTool("call_1", "verifica_giacenza", {"codice_articolo": "MT-1PN-C16-VLT"})]),
    Messaggio("tool", '{"giacenza_totale":0}', id_chiamata="call_1", nome_tool="verifica_giacenza"),
]


class ServerFinto:
    """Server HTTP locale: restituisce in ordine le risposte (stato, corpo) preparate e registra le richieste."""

    def __init__(self, risposte: list[tuple]):   # (stato, corpo[, intestazioni])
        self.risposte = deque(risposte)
        self.richieste: list[dict] = []
        esterno = self

        class Gestore(BaseHTTPRequestHandler):
            def do_POST(self):
                corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                esterno.richieste.append({"percorso": self.path, "intestazioni": dict(self.headers), "corpo": corpo})
                voce = esterno.risposte.popleft() if esterno.risposte else (500, {"error": "copione esaurito"})
                stato, risposta, extra = voce[0], voce[1], (voce[2] if len(voce) > 2 else {})
                dati = (risposta if isinstance(risposta, str) else json.dumps(risposta)).encode("utf-8")
                self.send_response(stato)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dati)))
                for nome, valore in extra.items():
                    self.send_header(nome, valore)
                self.end_headers()
                self.wfile.write(dati)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Gestore)
        self.indirizzo = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def chiudi(self):
        self._server.shutdown()
        self._server.server_close()


def risposta_ollama(testo="", chiamate=None, token=(150, 30)):
    return {"model": "qwen3.5:4b", "done": True, "done_reason": "stop",
            "message": {"role": "assistant", "content": testo,
                        "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in (chiamate or [])]},
            "prompt_eval_count": token[0], "eval_count": token[1]}


def risposta_openai(testo=None, chiamate=None, token=(150, 30), fine="stop"):
    return {"choices": [{"finish_reason": "tool_calls" if chiamate else fine, "message": {
        "role": "assistant", "content": testo,
        "tool_calls": [{"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": a}}
                       for i, (n, a) in enumerate(chiamate or [], 1)] or None}}],
        "usage": {"prompt_tokens": token[0], "completion_tokens": token[1], "total_tokens": sum(token)}}


class BaseServerFinto(unittest.IsolatedAsyncioTestCase):
    def server(self, risposte) -> ServerFinto:
        s = ServerFinto(risposte)
        self.addCleanup(s.chiudi)
        return s


class TestSchema(unittest.TestCase):
    def test_i_riferimenti_sono_espansi_e_i_titoli_tolti(self):
        s = semplifica_schema(SCHEMA_ORDINE)
        self.assertNotIn("$defs", json.dumps(s))
        self.assertNotIn("$ref", json.dumps(s))
        self.assertNotIn("title", json.dumps(s))
        self.assertEqual(s["properties"]["righe"]["items"]["properties"]["quantita"], {"type": "integer"})
        self.assertEqual(s["properties"]["righe"]["items"]["required"], ["codice_articolo", "quantita"])

    def test_opzionale_nullable_diventa_il_tipo_semplice(self):
        s = semplifica_schema(SCHEMA_ORDINE)
        self.assertEqual(s["properties"]["note"], {"type": "string"})   # niente anyOf né default null
        self.assertEqual(s["required"], ["fornitore", "righe"])          # resta opzionale

    def test_i_parametri_opzionali_possono_restare_nullabili(self):
        # caso reale (Groq): il modello scriveva null per i filtri non usati e il fornitore respingeva la chiamata (400)
        s = semplifica_schema(SCHEMA_ORDINE, ammetti_null=True)
        self.assertEqual(s["properties"]["note"], {"type": ["string", "null"]})
        self.assertNotIn("anyOf", json.dumps(s))
        self.assertEqual(s["required"], ["fornitore", "righe"])           # gli obbligatori non cambiano

    def test_groq_riceve_schemi_con_null_ammesso_e_ollama_no(self):
        t = DefinizioneTool("crea_ordine_fornitore", "d", SCHEMA_ORDINE, False)
        groq = ProviderGroq("m", chiave="k").costruisci_richiesta("s", [], [t])
        ollama = ProviderOllama("m").costruisci_richiesta("s", [], [t])
        self.assertEqual(groq["tools"][0]["function"]["parameters"]["properties"]["note"]["type"], ["string", "null"])
        self.assertEqual(ollama["tools"][0]["function"]["parameters"]["properties"]["note"]["type"], "string")

    def test_i_tool_reali_con_filtri_nulli_sono_accettati_dall_harness(self):
        # lo schema originale (usato dall'harness) ammette null: la chiamata del modello passa e il server la esegue
        from jsonschema import Draft202012Validator
        import asyncio
        from harness.cliente_mcp import ClienteMCP

        async def elenco():
            cliente = ClienteMCP.server_magazzino()
            await cliente.connetti()
            try:
                return await cliente.elenca_tool()
            finally:
                await cliente.chiudi()
        tool = {t.nome: t for t in asyncio.run(elenco())}
        argomenti = {"fornitore": None, "categoria": None, "codice_articolo": None}
        Draft202012Validator(tool["articoli_sotto_scorta"].schema_input).validate(argomenti)

    def test_un_parametro_chiamato_title_non_viene_perso(self):
        s = semplifica_schema({"type": "object", "properties": {"title": {"type": "string", "title": "T"}}})
        self.assertEqual(s["properties"], {"title": {"type": "string"}})

    def test_l_originale_non_viene_modificato(self):
        copia = json.loads(json.dumps(SCHEMA_ORDINE))
        semplifica_schema(SCHEMA_ORDINE)
        self.assertEqual(SCHEMA_ORDINE, copia)

    def test_schemi_reali_del_server_senza_riferimenti(self):
        async def leggi():
            c = ClienteMCP.server_magazzino()
            await c.connetti()
            try:
                return await c.elenca_tool()
            finally:
                await c.chiudi()
        tool = asyncio.run(leggi())
        self.assertEqual(len(tool), 8)
        for t in tool:
            self.assertNotIn("$ref", json.dumps(semplifica_schema(t.schema_input)), t.nome)


class TestOllama(BaseServerFinto):
    async def test_richiesta_tradotta_nel_formato_nativo(self):
        srv = self.server([(200, risposta_ollama("Esaurito."))])
        p = ProviderOllama("qwen3.5:4b", srv.indirizzo, num_ctx=6144, pensiero=False)
        await p.genera("Sei un assistente.", CONVERSAZIONE, TOOL)
        r = srv.richieste[0]
        self.assertEqual(r["percorso"], "/api/chat")
        c = r["corpo"]
        self.assertEqual((c["model"], c["stream"], c["think"]), ("qwen3.5:4b", False, False))
        self.assertEqual(c["options"], {"temperature": 0.0, "num_ctx": 6144})
        self.assertEqual([m["role"] for m in c["messages"]], ["system", "user", "assistant", "tool"])
        self.assertEqual(c["messages"][2]["tool_calls"][0]["function"],
                         {"name": "verifica_giacenza", "arguments": {"codice_articolo": "MT-1PN-C16-VLT"}})
        self.assertEqual(c["messages"][3], {"role": "tool", "tool_name": "verifica_giacenza", "content": '{"giacenza_totale":0}'})
        self.assertEqual([t["function"]["name"] for t in c["tools"]], ["verifica_giacenza", "crea_ordine_fornitore"])
        self.assertNotIn("$ref", json.dumps(c["tools"]))

    async def test_il_parametro_think_si_manda_solo_se_richiesto(self):
        srv = self.server([(200, risposta_ollama("ok"))])
        await ProviderOllama("m", srv.indirizzo).genera("s", CONVERSAZIONE, [])
        self.assertNotIn("think", srv.richieste[0]["corpo"])
        self.assertNotIn("tools", srv.richieste[0]["corpo"])

    async def test_risposta_con_chiamate_ai_tool_e_token(self):
        srv = self.server([(200, risposta_ollama("", [("verifica_giacenza", {"codice_articolo": "X"}),
                                                       ("verifica_giacenza", {"codice_articolo": "Y"})], token=(321, 45)))])
        r = await ProviderOllama("m", srv.indirizzo).genera("s", CONVERSAZIONE[:1], TOOL)
        self.assertEqual([(c.nome, c.argomenti) for c in r.chiamate],
                         [("verifica_giacenza", {"codice_articolo": "X"}), ("verifica_giacenza", {"codice_articolo": "Y"})])
        self.assertEqual(len({c.id for c in r.chiamate}), 2)       # Ollama non assegna id: li genera il fornitore
        self.assertEqual((r.token_input, r.token_output, r.motivo_fine), (321, 45, "tool_calls"))

    async def test_risposta_di_solo_testo(self):
        srv = self.server([(200, risposta_ollama("  Ci sono 150 m.  "))])
        r = await ProviderOllama("m", srv.indirizzo).genera("s", CONVERSAZIONE[:1], TOOL)
        self.assertEqual((r.testo, r.chiamate, r.motivo_fine), ("Ci sono 150 m.", [], "stop"))

    async def test_ollama_spento_e_un_errore_ripetibile_con_suggerimento(self):
        srv = ServerFinto([])
        indirizzo = srv.indirizzo
        srv.chiudi()                                              # porta ora chiusa
        with self.assertRaises(ErroreProvider) as ctx:
            await ProviderOllama("m", indirizzo, timeout=5).genera("s", CONVERSAZIONE[:1], [])
        self.assertTrue(ctx.exception.ripetibile)
        self.assertIn("ollama serve", str(ctx.exception))

    async def test_modello_non_scaricato_non_e_ripetibile(self):
        srv = self.server([(404, {"error": "model 'x' not found"})])
        with self.assertRaises(ErroreProvider) as ctx:
            await ProviderOllama("x", srv.indirizzo).genera("s", CONVERSAZIONE[:1], [])
        self.assertFalse(ctx.exception.ripetibile)
        self.assertIn("ollama pull x", str(ctx.exception))

    async def test_indirizzo_da_variabile_ambiente(self):
        with mock.patch.dict(os.environ, {"OLLAMA_HOST": "10.0.0.5:11434"}):
            self.assertEqual(ProviderOllama().indirizzo, "http://10.0.0.5:11434")


class TestOpenAICompatibile(BaseServerFinto):
    def provider(self, srv, **kw):
        return ProviderOpenAICompatibile(srv.indirizzo + "/v1", "llama-test", "chiave-segreta", **kw)

    async def test_richiesta_tradotta_nel_formato_openai(self):
        srv = self.server([(200, risposta_openai("Esaurito."))])
        await self.provider(srv).genera("Sei un assistente.", CONVERSAZIONE, TOOL)
        r = srv.richieste[0]
        self.assertEqual(r["percorso"], "/v1/chat/completions")
        self.assertEqual(r["intestazioni"]["Authorization"], "Bearer chiave-segreta")
        # un User-Agent proprio evita il blocco di Cloudflare (HTTP 403, error code 1010) di Groq
        self.assertNotIn("urllib", r["intestazioni"]["User-Agent"].lower())
        self.assertTrue(r["intestazioni"]["User-Agent"].startswith("magazzino-harness"))
        c = r["corpo"]
        self.assertEqual((c["model"], c["temperature"], c["tool_choice"]), ("llama-test", 0.0, "auto"))
        chiamata = c["messages"][2]["tool_calls"][0]
        self.assertEqual((chiamata["id"], chiamata["type"], chiamata["function"]["name"]), ("call_1", "function", "verifica_giacenza"))
        self.assertEqual(json.loads(chiamata["function"]["arguments"]), {"codice_articolo": "MT-1PN-C16-VLT"})
        self.assertEqual(c["messages"][3], {"role": "tool", "tool_call_id": "call_1", "content": '{"giacenza_totale":0}'})
        self.assertNotIn("$ref", json.dumps(c["tools"]))

    async def test_argomenti_stringa_json_diventano_dizionario(self):
        srv = self.server([(200, risposta_openai(None, [("crea_ordine_fornitore", json.dumps(
            {"fornitore": "Tirrenica", "righe": [{"codice_articolo": "A", "quantita": 6}]}))], token=(210, 55)))])
        r = await self.provider(srv).genera("s", CONVERSAZIONE[:1], TOOL)
        self.assertEqual(r.chiamate[0].argomenti["righe"][0]["quantita"], 6)
        self.assertEqual((r.chiamate[0].id, r.token_input, r.token_output, r.motivo_fine), ("call_1", 210, 55, "tool_calls"))

    async def test_argomenti_malformati_restano_testo_per_la_validazione(self):
        srv = self.server([(200, risposta_openai(None, [("verifica_giacenza", '{"codice_articolo": "MT-1')]))])
        r = await self.provider(srv).genera("s", CONVERSAZIONE[:1], TOOL)
        self.assertIsInstance(r.chiamate[0].argomenti, str)

    async def test_argomenti_malformati_in_conversazione_tornano_come_testo(self):
        srv = self.server([(200, risposta_openai("ok"))])
        storia = [Messaggio("utente", "x"), Messaggio("assistente", "", [ChiamataTool("c1", "verifica_giacenza", '{"a":')]),
                  Messaggio("tool", "errore", id_chiamata="c1", nome_tool="verifica_giacenza", errore=True)]
        await self.provider(srv).genera("s", storia, TOOL)
        self.assertEqual(srv.richieste[0]["corpo"]["messages"][2]["tool_calls"][0]["function"]["arguments"], '{"a":')

    async def test_classificazione_degli_errori_http(self):
        casi = [(429, {"error": {"message": "rate limit"}}, True), (503, "gateway", True),
                (401, {"error": {"message": "invalid api key"}}, False), (400, {"error": {"message": "bad request"}}, False),
                (400, {"error": {"code": "tool_use_failed", "failed_generation": "<function=x>"}}, True)]
        for stato, corpo, ripetibile in casi:
            with self.subTest(stato=stato):
                srv = self.server([(stato, corpo)])
                with self.assertRaises(ErroreProvider) as ctx:
                    await self.provider(srv).genera("s", CONVERSAZIONE[:1], [])
                self.assertEqual(ctx.exception.ripetibile, ripetibile)
                self.assertIn(f"{stato}" if stato != 400 or "tool_use" not in str(corpo) else "non valida", str(ctx.exception))

    async def test_429_con_attesa_nel_testo_dell_errore(self):
        corpo = {"error": {"message": "Rate limit reached ... on input tokens per minute (ITPM): Limit 7000, "
                                      "Used 4407, Requested 2757. Please try again in 1.405714285s.", "code": "rate_limit_exceeded"}}
        srv = self.server([(429, corpo)])
        with self.assertRaises(ErroreProvider) as ctx:
            await self.provider(srv).genera("s", CONVERSAZIONE[:1], [])
        self.assertTrue(ctx.exception.ripetibile)
        self.assertAlmostEqual(ctx.exception.attesa, 1.4057, places=3)

    async def test_429_con_header_retry_after(self):
        srv = self.server([(429, {"error": {"message": "slow down"}}, {"Retry-After": "7"})])
        with self.assertRaises(ErroreProvider) as ctx:
            await self.provider(srv).genera("s", CONVERSAZIONE[:1], [])
        self.assertEqual(ctx.exception.attesa, 7.0)

    async def test_429_con_attesa_in_minuti(self):
        srv = self.server([(429, {"error": {"message": "daily limit. Please try again in 12m30.5s."}})])
        with self.assertRaises(ErroreProvider) as ctx:
            await self.provider(srv).genera("s", CONVERSAZIONE[:1], [])
        self.assertAlmostEqual(ctx.exception.attesa, 750.5, places=1)

    async def test_altri_errori_non_hanno_attesa(self):
        srv = self.server([(503, "gateway")])
        with self.assertRaises(ErroreProvider) as ctx:
            await self.provider(srv).genera("s", CONVERSAZIONE[:1], [])
        self.assertIsNone(ctx.exception.attesa)

    async def test_risposta_senza_scelte(self):
        srv = self.server([(200, {"choices": []})])
        with self.assertRaises(ErroreProvider) as ctx:
            await self.provider(srv).genera("s", CONVERSAZIONE[:1], [])
        self.assertFalse(ctx.exception.ripetibile)

    async def test_risposta_non_json(self):
        srv = self.server([(200, "<html>proxy</html>")])
        with self.assertRaises(ErroreProvider):
            await self.provider(srv).genera("s", CONVERSAZIONE[:1], [])


class TestGroqEFabbrica(unittest.TestCase):
    def test_groq_senza_chiave(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ErroreProvider, "GROQ_API_KEY"):
                ProviderGroq()

    def test_groq_chiave_e_modello_da_ambiente(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "gsk_x", "GROQ_MODEL": "modello-x"}, clear=True):
            p = ProviderGroq()
        self.assertEqual((p.chiave, p.modello, p.nome), ("gsk_x", "modello-x", "groq"))
        self.assertTrue(p.indirizzo.startswith("https://api.groq.com"))

    def test_modello_groq_predefinito(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "k"}, clear=True):
            self.assertEqual(ProviderGroq().modello, "openai/gpt-oss-120b")

    def test_fabbrica(self):
        self.assertEqual(crea_provider("ollama").modello, "qwen3.5:4b")
        self.assertEqual(crea_provider("ollama", "altro:1b", num_ctx=4096).num_ctx, 4096)
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "k"}, clear=True):
            self.assertEqual(crea_provider("groq", "m").modello, "m")
        with self.assertRaises(ErroreProvider):
            crea_provider("inesistente")

    def test_carica_env_non_sovrascrive(self):
        with tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True) as d:
            f = Path(d) / ".env"
            f.write_text('# commento\nGROQ_API_KEY="gsk_da_file"\nALTRA=1\n\nPRESENTE=dal_file\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {"PRESENTE": "gia_impostata"}, clear=True):
                carica_env(f)
                self.assertEqual((os.environ["GROQ_API_KEY"], os.environ["ALTRA"], os.environ["PRESENTE"]),
                                 ("gsk_da_file", "1", "gia_impostata"))


class TestAgenteConFornitoriReali(BaseServerFinto):
    """Stack completo: agente -> fornitore -> HTTP -> server finto, e agente -> server MCP vero."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="magazzino_test_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.db = copia_database(Path(self._tmp.name))

    def agente(self, provider, **limiti):
        return Agente(provider, ClienteMCP.server_magazzino(db=self.db), ConfermaAutomatica([True]),
                      LimitiAgente(attesa_retry=0.0, **limiti))

    async def test_ollama_ciclo_completo(self):
        srv = self.server([
            (200, risposta_ollama("", [("verifica_giacenza", {"codice_articolo": "FG16OR16-3G2.5-CVM", "quantita_richiesta": 200})], token=(400, 30))),
            (200, risposta_ollama("Ci sono 150 m, ne mancano 50.", token=(520, 20)))])
        async with self.agente(ProviderOllama("qwen3.5:4b", srv.indirizzo)) as ag:
            esito = await ag.esegui("Ho 200 m di cavo 3G2,5 Cavimar?")
        self.assertEqual((esito.stato, esito.testo, esito.token_input, esito.token_output),
                         (Stato.COMPLETATO, "Ci sono 150 m, ne mancano 50.", 920, 50))
        secondo = srv.richieste[1]["corpo"]["messages"]
        self.assertEqual(secondo[-1]["role"], "tool")
        self.assertEqual(json.loads(secondo[-1]["content"])["giacenza_totale"], 150)   # il risultato vero del server MCP

    async def test_groq_scrittura_con_conferma(self):
        srv = self.server([
            (200, risposta_openai(None, [("crea_ordine_fornitore", json.dumps(
                {"fornitore": "Tirrenica", "righe": [{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 12}]}))])),
            (200, risposta_openai("Creato l'ordine OF-2026-0182."))])
        async with self.agente(ProviderOpenAICompatibile(srv.indirizzo, "llama-test", "k")) as ag:
            esito = await ag.esegui("Ordina 12 magnetotermici Voltaris")
        self.assertTrue(esito.completato)
        ordine = json.loads(srv.richieste[1]["corpo"]["messages"][-1]["content"])
        self.assertEqual((ordine["numero"], ordine["origine"]), ("OF-2026-0182", "AGENTE"))

    async def test_argomenti_malformati_il_modello_riceve_l_errore_e_si_corregge(self):
        srv = self.server([
            (200, risposta_openai(None, [("verifica_giacenza", '{"codice_articolo": "MT-1')])),
            (200, risposta_openai(None, [("verifica_giacenza", '{"codice_articolo": "MT-1PN-C16-VLT"}')])),
            (200, risposta_openai("Esaurito."))])
        async with self.agente(ProviderOpenAICompatibile(srv.indirizzo, "llama-test", "k")) as ag:
            esito = await ag.esegui("Giacenza del magnetotermico")
        self.assertEqual((esito.stato, esito.chiamate_tool), (Stato.COMPLETATO, 2))
        primo_errore = srv.richieste[1]["corpo"]["messages"][-1]["content"]
        self.assertIn("non sono JSON valido", primo_errore)

    async def test_errore_429_viene_ritentato_dall_harness(self):
        srv = self.server([(429, {"error": {"message": "rate limit"}}), (200, risposta_openai("Eccomi."))])
        async with self.agente(ProviderOpenAICompatibile(srv.indirizzo, "m", "k")) as ag:
            esito = await ag.esegui("Ciao")
        self.assertEqual((esito.stato, esito.testo), (Stato.COMPLETATO, "Eccomi."))
        self.assertEqual(len(srv.richieste), 2)

    async def test_chiave_non_valida_ferma_subito(self):
        srv = self.server([(401, {"error": {"message": "invalid"}}), (200, risposta_openai("mai"))])
        async with self.agente(ProviderOpenAICompatibile(srv.indirizzo, "m", "sbagliata")) as ag:
            esito = await ag.esegui("Ciao")
        self.assertEqual(esito.stato, Stato.ERRORE_PROVIDER)
        self.assertEqual(len(srv.richieste), 1)


if __name__ == "__main__":
    unittest.main()
