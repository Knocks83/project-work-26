# PW 26 - Integrazione di AI agent nel sistema informativo di un’impresa: sviluppo di un server MCP (Model Context Protocol) e del relativo harness agentico
## L'azienda
Elettroforniture Sarde S.r.l. è un distributore all'ingrosso di materiale elettrico con un unico magazzino, che serve installatori, elettricisti, manutentori e piccole imprese edili.

I clienti ritirano al banco oppure ricevono la merce in cantiere con documento di trasporto. Gli ordini sono frequenti e piccoli: poche unità o qualche decina di metri di cavo per volta, spesso da preparare in giornata.

Il contesto insulare pesa sull'approvvigionamento. La merce arriva dalla penisola via nave, con tempi di consegna dei fornitori fra 3 e 7 giorni: un ritardo nel riordino si traduce in giorni di prodotto mancante. Un agente AI può agevolare l'azienda in quanto tiene sotto controllo le scorte in ogni momento e segnala per tempo cosa riordinare.

## Il processo
Il processo scelto è la gestione delle scorte: avere sempre merce disponibile, senza troppa giacenza per prodotti non richiesti.

Ogni attività lascia traccia in un movimento di magazzino.


## Perché un agente AI
Un agente di back-office permette agli operatori di interrogare e aggiornare il magazzino in linguaggio naturale. Raccoglie in una sola risposta le informazioni sparse su più sistemi e prepara le operazioni ripetitive, lasciando all'operatore la conferma finale.

Gli utenti sono il magazziniere (scorte, riordini, ricevimento) e l'operatore al banco (disponibilità e alternative). L'agente non è esposto ai clienti finali.

### Compiti dell'agente (TODO: PROVVISORI):
| Richiesta | Cosa fa l'agente | Scrittura |
| --- | --- | --- |
| Abbiamo 200 m di cavo 3x2,5? | Verifica giacenza, ubicazione e merce in arrivo | No |
| Il magnetotermico C16 Voltaris è finito, cosa posso dare? | Verifica equivalenti disponibili di altri produttori | No |
| Cosa devo riordinare oggi? | Articoli sotto scorta senza ordine in corso, raggruppati per fornitore | No |
| Prepara il riordino per Tirrenica | Ordine con quantità arrotondate ai lotti | Si |
| È arrivato l'ordine di Tirrenica | Registra il carico e aggiorna giacenza e stato dell'ordine | Si |


### Benefici attesi
- Il controllo delle scorte diventa effettuabile in qualsiasi momento con una domanda in linguaggio naturale, slegandolo slegato da una singola persona
- Risposte più rapide al banco, con la possibilità di ottenere rapidamente un'alternativa, senza doversi affidare alla memoria dell'operatore al banco.
- Meno tempo per preparare ordini e registrare carichi, con meno errori di arrotondamento e trascrizione.
- Tracciabilità: ogni scrittura dell'agente è registrata con origine AGENTE, quindi distinguibile da quelle degli operatori.

### Limiti e rischi da presidiare
- Il modello può sbagliare articolo o quantità: per questo ogni operazione di scrittura richiede la conferma esplicita dell'operatore (human-in-the-loop).
- Le regole di business (lotti, stati degli ordini, giacenze non negative) restano nel back-end e non vengono delegate al modello.
- I modelli eseguibili in locale sono meno affidabili nella scelta dei tool: costi, errori e prestazioni saranno misurati nei test.
