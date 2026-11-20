"""Scelta del fornitore di modelli per nome (usata dal comando da terminale e dagli scenari)."""
from harness.provider import ErroreProvider, Provider
from harness.provider_ollama import ProviderOllama
from harness.provider_openai import ProviderGroq

NOMI = ("ollama", "groq")


def crea_provider(nome: str, modello: str | None = None, **opzioni) -> Provider:
    """`opzioni` sono quelle del fornitore scelto (es. num_ctx e pensiero per Ollama)."""
    if nome == "ollama":
        return ProviderOllama(modello, **opzioni) if modello else ProviderOllama(**opzioni)
    if nome == "groq":
        return ProviderGroq(modello, **opzioni)
    raise ErroreProvider(f"fornitore sconosciuto: {nome}. Disponibili: {', '.join(NOMI)}", False)
