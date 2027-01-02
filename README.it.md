<p align="center">
  <img src="assets/shibaclaw_logo_readme.webp" width="360" alt="ShibaClaw">
</p>

<h1 align="center">ShibaClaw</h1>

<p align="center"><b>Un agente IA personale self-hosted con WebUI integrata. Usa modelli locali o cloud, con memoria, strumenti e automazioni in un unico posto.</b></p>

<p align="center">
  <a href="https://pypi.org/project/shibaclaw/"><img src="https://img.shields.io/pypi/v/shibaclaw.svg?style=flat-square&color=orange" alt="versione"></a>
  <a href="https://pepy.tech/projects/shibaclaw"><img src="https://static.pepy.tech/personalized-badge/shibaclaw?period=total&units=ABBREVIATION&left_color=YELLOWGREEN&right_color=ORANGE&left_text=downloads" alt="Download PyPI"></a>
  <a href="https://hub.docker.com/r/rikyz90/shibaclaw"><img src="https://img.shields.io/docker/pulls/rikyz90/shibaclaw?style=flat-square" alt="Download da Docker"></a>
  <img src="https://img.shields.io/badge/python-%3E%3D3.12-blue?style=flat-square&logo=python&logoColor=white" alt="Python">
  <a href="https://github.com/RikyZ90/ShibaClaw/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square" alt="Licenza Apache 2.0"></a>
  <a href="https://github.com/RikyZ90/ShibaClaw/actions/workflows/ci.yml"><img src="https://github.com/RikyZ90/ShibaClaw/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI su main"></a>
  <a href="https://deepwiki.com/RikyZ90/ShibaClaw"><img src="https://raw.githubusercontent.com/RikyZ90/ShibaClaw/main/assets/deepwiki-badge.svg" alt="Chiedi a DeepWiki"></a>
</p>

## Demo

<p align="center">
  <img src="assets/shibdemo.webp" width="480" alt="Demo Desktop ShibaClaw" style="margin-right: 12px; vertical-align: middle;">
  <img src="assets/shibmobiledemo.webp" width="188" alt="Demo Mobile ShibaClaw" style="vertical-align: middle;">
</p>

## Perché ShibaClaw?

Per chi desidera un assistente IA personale da installare e gestire sul proprio computer o server, con un'interfaccia e strumenti configurabili pronti all'uso.

- **Un unico spazio di lavoro** — WebUI integrata, launcher desktop per Windows e layout mobile per l'accesso tramite LAN.
- **Il modello che preferisci** — LLM locali tramite Ollama o un server compatibile con OpenAI; provider cloud e integrazioni OAuth documentate.
- **Contesto persistente** — memoria modificabile, skill riutilizzabili e una base di conoscenza documentale opzionale.
- **Strumenti e MCP** — strumenti per file, shell e web, oltre a strumenti esterni tramite il Model Context Protocol.
- **Attività multi-agente e automazione** — subagenti isolati o in fork, attività pianificate e [verifica del progetto](docs/PROJECT_VERIFICATION.md) opzionale (in inglese).
- **Controlli di sicurezza nel core** — vault di credenziali crittografato, restrizioni del workspace, filtro SSRF e difese contro la prompt injection. Consulta [ambito e limiti](#sicurezza).

Confronta i requisiti in [ShibaClaw rispetto a OpenClaw, nanobot e Hermes Agent](docs/COMPARISON.md) (in inglese).

## Avvio rapido

**Requisiti:** Docker oppure Python 3.12+ per l'installazione con pip. L'installer automatico per Windows non richiede nessuno dei due: include un'app desktop precompilata.

### Installer automatico (consigliato)

Scegli l'installer per il tuo sistema operativo oppure usa Docker o pip, come indicato di seguito.

> [!TIP]
> Usa il modello che preferisci: inizia con [Ollama](docs/integrations/OLLAMA.md), un endpoint compatibile con OpenAI o un provider cloud come [OpenRouter](docs/integrations/OPENROUTER.md) (guide in inglese). Disponibilità dei modelli, prezzi e limiti dipendono dal provider.

**🪟 Windows (PowerShell):**
```powershell
irm https://github.com/RikyZ90/ShibaClaw/releases/latest/download/install.ps1 | iex
```

In alternativa, scarica e apri **[ShibaClaw-Setup.exe](https://github.com/RikyZ90/ShibaClaw/releases/latest/download/ShibaClaw-Setup.exe)**. Il comando PowerShell scarica lo stesso setup, ne verifica lo SHA256 rispetto al digest dell'asset della release GitHub e lo avvia.

**🐧 Linux / 🍎 macOS:**
```bash
curl -fsSL https://github.com/RikyZ90/ShibaClaw/releases/latest/download/install.sh | bash
```

> [!NOTE]
> Il setup di Windows esegue un'installazione per utente e conserva i dati esistenti. Linux/macOS usano pip in un ambiente virtuale isolato. Consulta le [opzioni di installazione, aggiornamento e ZIP portatile per Windows](docs/WINDOWS_INSTALLATION.md) (in inglese).

### Docker

```bash
curl -fsSL https://raw.githubusercontent.com/RikyZ90/ShibaClaw/main/docker-compose.yml -o docker-compose.yml
docker compose up -d     # scarica da Docker Hub
```

Apri `http://localhost:3000`, crea il tuo account amministratore al primo avvio (oppure accedi a un account esistente) e segui la procedura guidata di onboarding. Per accedervi dal telefono, configura l'accesso autenticato tramite LAN, ad esempio con un reverse proxy HTTPS.

### pip

```bash
pip install shibaclaw
shibaclaw web --with-gateway   # avvia la WebUI + il motore dell'agente sulla porta :3000
```

Apri `http://localhost:3000`, crea il tuo account amministratore al primo avvio e segui la procedura guidata di onboarding. `shibaclaw onboard` configura l'agente e il workspace dalla CLI; la creazione dell'account WebUI avviene comunque nel browser.

Se ShibaClaw ti è utile, valuta di [aggiungere una stella al repository](https://github.com/RikyZ90/ShibaClaw) per aiutare altre persone a scoprirlo.

## Esplora

[Demo](#demo) · [Perché ShibaClaw?](#perché-shibaclaw) · [Installazione](#avvio-rapido) · [Funzionalità](#funzionalità) · [Integrazioni](docs/integrations/README.md) (in inglese) · [Documentazione](docs/README.md) (in inglese)

[Provider](#provider-supportati) · [MCP](#mcp-e-integrazioni) · [Memoria](#sistema-di-memoria) · [Sicurezza](#sicurezza) · [Confronto](docs/COMPARISON.md) (in inglese) · [Architettura](#architettura) · [Contribuire](CONTRIBUTING.md) (in inglese) · [Novità](#novità)

🌐 [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (BR)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Français](README.fr.md) · [Italiano](README.it.md)

Questa traduzione segue la struttura del README inglese corrente; consulta la [checklist di sincronizzazione](docs/CONTRIBUTING_IDEAS.md#readme-translation-sync) (in inglese).

## Funzionalità

| Area | Funzionalità incluse | Ulteriori informazioni |
|---|---|---|
| Runtime dell'agente | Nuovi tentativi dei provider, registrazione durevole degli strumenti, protezioni per contesto e risorse, subagenti isolati o in fork | [Verifica del progetto](docs/PROJECT_VERIFICATION.md) (in inglese) |
| WebUI interattiva | Domande durante il turno (`ask_user`), schede di avanzamento, credenziali mascherate, controlli dei permessi | [Demo](#demo) |
| Memoria e conoscenza | Memoria a lungo termine modificabile, cronologia delle sessioni, skill riutilizzabili, recupero documenti opzionale | [Memoria](#sistema-di-memoria), [RAG](#base-di-conoscenza-rag) |
| Automazione IA | Pianificazioni una tantum, a intervalli e cron; attività heartbeat | [Automazioni](#automazione-e-pianificazione) |
| Comunicazione | WebUI e integrazioni di messaggistica, tra cui Discord, Telegram, Slack e Matrix | [Canali](#canali) |
| Estensioni | Strumenti MCP, plugin per canali e TTS, auto-evoluzione facoltativa con controlli di convalida | [MCP](#mcp-e-integrazioni), [Plugin](#sistema-di-plugin) |

---

## Sicurezza

I controlli di sicurezza fanno parte del runtime dell'agente. La loro efficacia dipende dalla configurazione, dagli strumenti di audit installati e dagli strumenti che autorizzi.

| Livello | Funzione |
|---|---|
| Archiviazione delle credenziali | Vault crittografato con Fernet; chiave di crittografia nel portachiavi del sistema operativo, quando disponibile, con ripiego su un file della chiave ad accesso limitato |
| Audit in fase di installazione | Controlla i comandi riconosciuti per l'installazione dei pacchetti; quando l'audit viene completato, blocca l'installazione se i risultati raggiungono il livello di gravità configurato. Strumenti mancanti, errori o timeout possono consentire l'installazione con un avviso |
| Difese contro la prompt injection | Delimitatori casuali per l'output degli strumenti e pre-scansione dei contenuti non attendibili |
| Rafforzamento della shell | Pattern di blocco, normalizzazione dei caratteri di escape, rilevamento degli URL interni |
| Protezione di rete | Filtro SSRF, nuova convalida dei reindirizzamenti, risoluzione sicura contro il DNS rebinding |
| Sandbox del workspace | Strumenti per i file ed esploratore di file limitati per impostazione predefinita al workspace configurato |
| Controllo degli accessi | Accesso amministratore con nome utente e password, autenticazione tramite token di sessione, allowlist dei canali, limitazione facoltativa della frequenza |

Le difese contro la prompt injection riducono l'esposizione agli output non attendibili degli strumenti, ma non possono garantire un comportamento sicuro del modello. Proteggi l'account host e la chiave del vault, controlla i permessi degli strumenti e usa autenticazione e HTTPS quando esponi la WebUI oltre localhost. L'uso di un modello cloud o di un servizio MCP remoto invia i contenuti pertinenti a tale servizio.

> [!TIP]
> L'incapsulamento dell'output degli strumenti è disponibile anche come [Muzzle](https://github.com/RikyZ90/Muzzle). Consulta la [politica di sicurezza](SECURITY.md) (in inglese) per le segnalazioni e l'[implementazione](shibaclaw/security/) per i controlli attuali.

## Sistema di memoria

ShibaClaw conserva il contesto su tre livelli:

1. **Memoria di lavoro** (per sessione) — contesto scorrevole con riepilogo automatico e troncamento basato sui token
2. **Memoria a lungo termine** (tra sessioni) — file `USER.md`, `memory/MEMORY.md` e `memory/HISTORY.md` modificabili, con estrazione dei fatti e ricerca ordinata nella cronologia
3. **Memoria procedurale** (skill e automazioni) — flussi di lavoro appresi e salvati come skill riutilizzabili, oltre a pianificazioni in stile cron

La WebUI permette di modificare la memoria e accedere al diario dei sogni e alle voci in quarantena; le sessioni vengono archiviate come JSONL append-only. La [base di conoscenza](#base-di-conoscenza-rag) opzionale aggiunge il recupero di documenti tramite FAISS, separatamente da questi file di memoria.

## MCP e integrazioni

ShibaClaw è un agente MCP: si connette a strumenti esterni tramite il Model Context Protocol e registra gli strumenti restituiti da ogni server configurato. Aggiungi i server nelle Impostazioni; trasporto, autenticazione e comportamento degli strumenti devono essere compatibili con il server scelto.

La funzionalità App connesse si integra con [Klavis](https://klavis.ai) per connessioni OAuth ospitate e server MCP. Le app disponibili e l'accesso dipendono dal tuo account Klavis. Prima di connettere un server, esaminane i permessi e il trattamento dei dati.

Per configurare i modelli, usa le [guide dedicate alle integrazioni](docs/integrations/README.md) (in inglese): [OpenAI Codex](docs/integrations/OPENAI_CODEX.md), [Claude](docs/integrations/CLAUDE.md), [GitHub Copilot](docs/integrations/GITHUB_COPILOT.md), [OpenRouter](docs/integrations/OPENROUTER.md) e [Ollama](docs/integrations/OLLAMA.md).

## Provider supportati

ShibaClaw usa adattatori specifici per provider ed endpoint compatibili con OpenAI, senza un proxy LiteLLM. Determina il provider dal modello selezionato o da un ID modello con prefisso del provider. I cataloghi dei provider configurati vengono visualizzati nella WebUI; il [registro dei provider](shibaclaw/thinkers/registry.py) è la fonte di riferimento per le route supportate.

**Chiave API**

| Provider | Variabile d'ambiente |
|---|---|
| OpenAI | `OPENAI_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` — consulta l'[attuale limitazione dell'autenticazione](docs/integrations/CLAUDE.md) (in inglese) |
| DeepSeek | `DEEPSEEK_API_KEY` |
| Google Gemini | `GEMINI_API_KEY`¹ |
| Groq | `GROQ_API_KEY` |
| Moonshot | `MOONSHOT_API_KEY` |
| MiniMax | `MINIMAX_API_KEY` |
| Zhipu AI | `ZAI_API_KEY` |
| DashScope | `DASHSCOPE_API_KEY` |

¹ È sufficiente impostare `GEMINI_API_KEY`: l'endpoint compatibile con OpenAI è preconfigurato.

**Gateway / proxy** — OpenRouter, AiHubMix, SiliconFlow, VolcEngine, BytePlus, AI API (aiapi.network), rilevati automaticamente in base al prefisso della chiave o ad `api_base`.

**Locali** — Ollama, LM Studio, llama.cpp, vLLM o qualsiasi endpoint compatibile con OpenAI.

> [!NOTE]
> In Docker, `localhost` punta all'interno del container. Su Docker Desktop, usa `host.docker.internal` per raggiungere un server di modelli sull'host; Linux nativo richiede un indirizzo host raggiungibile o una mappatura host-gateway. Consulta le [istruzioni di rete per Ollama](docs/integrations/OLLAMA.md#docker-or-another-host) (in inglese), inclusa la base API `/v1` richiesta.

**Connessioni degli account** — disponibilità e utilizzi consentiti dipendono dalle condizioni attuali di ciascun provider e dal tuo account.

| Provider | Flusso | Configurazione |
|----------|--------|----------------|
| OpenRouter | Flusso browser PKCE; la chiave API restituita viene salvata nel vault delle credenziali | [Guida alla configurazione](docs/integrations/OPENROUTER.md) (in inglese) |
| GitHub Copilot | Flusso device con aggiornamento del token | [Configurazione tramite CLI e WebUI](docs/integrations/GITHUB_COPILOT.md) (in inglese) |
| OpenAI Codex | Flusso browser PKCE | [Configurazione tramite CLI e WebUI](docs/integrations/OPENAI_CODEX.md) (in inglese) |
| Claude | Percorso di compatibilità OAuth per abbonamenti esistenti; si applicano le restrizioni del provider | [Requisiti e avvertenze](docs/integrations/CLAUDE.md) (in inglese) |
| Google Gemini CLI | Flusso browser PKCE, richiede le variabili d'ambiente `SHIBACLAW_GEMINI_OAUTH_CLIENT_ID` e `SHIBACLAW_GEMINI_OAUTH_CLIENT_SECRET`. **Nota:** integrazione non ufficiale di terze parti; Google potrebbe applicare restrizioni all'account. Se questo aspetto ti preoccupa, usa un account separato. | Impostazioni WebUI |

Le guide alle integrazioni illustrano URL di callback, rete Docker, limiti degli account e risoluzione dei problemi. Una connessione riuscita non implica richieste illimitate né l'accesso a tutti i modelli.

## Architettura

<p align="center">
  <img src="assets/arch.png" width="640" alt="Architettura ShibaClaw">
</p>

**Docker Compose**

| Servizio | Ruolo | Porta predefinita |
|---|---|---|
| `shibaclaw-gateway` | Loop principale dell'agente, bus dei messaggi, integrazioni dei canali e automazioni | 19999 (HTTP) · 19998 (WS) |
| `shibaclaw-web` | WebUI (Starlette + WebSocket), proxy verso il gateway | 3000 |

Entrambi montano la directory dati `./.shibaclaw/` dell'host in `/root/.shibaclaw` per configurazione, workspace, memoria, attività di automazione e contenuti multimediali. Al di fuori di Docker, `shibaclaw web --with-gateway` avvia il gateway come processo in background gestito. `shibaclaw web` da solo richiede un gateway in esecuzione.

**Stack** — Uvicorn/Starlette (ASGI), WebSocket nativi, frontend in JavaScript standard + Marked.js + Highlight.js, sessioni JSONL append-only.

**Limiti dei container** — il file Compose fornito imposta per il gateway un limite di 512 MB e una riserva di 256 MB, e per la WebUI un limite di 128 MB e una riserva di 64 MB. Si tratta di limiti di configurazione, non di requisiti di memoria misurati; RAG e i server di modelli locali richiedono una pianificazione separata della capacità.

## Riferimento CLI

```bash
shibaclaw web               # Avvia la WebUI; richiede un gateway in esecuzione
shibaclaw gateway           # Avvia solo il gateway (per l'architettura Docker separata)
shibaclaw onboard           # Procedura guidata di configurazione iniziale via CLI
shibaclaw agent "Hello"     # Messaggio singolo dal terminale
shibaclaw agent             # REPL interattivo con cronologia
shibaclaw status            # Verifica lo stato di provider, workspace e OAuth
shibaclaw channels status   # Elenca i canali abilitati
shibaclaw provider login <p># Accesso OAuth (github-copilot, openai-codex)
shibaclaw desktop           # Avvia l'app desktop per Windows
```

## Canali

| Canale | Tipo | Note |
|---|---|---|
| WebUI | Integrato | Interfaccia principale, accesso a tutte le funzionalità |
| Discord | Bot | Embed avanzati, comandi slash, allegati |
| Telegram | Bot | Tastiere inline, contenuti multimediali, markup per le risposte |
| WhatsApp | Plugin | Tramite WhatsApp Web |
| Slack | Bot | Block Kit, thread, menzioni dell'app |
| DingTalk | Bot | Messaggistica aziendale |
| Feishu/Lark | Bot | Schede avanzate, elementi interattivi |
| QQ | Bot | Messaggi di gruppo e privati |
| WeCom | Bot | Comunicazione sul posto di lavoro |
| Matrix | Bot | Decentralizzato, crittografia E2E |
| MoChat | Bot | Ecosistema WeChat |

Ogni canale viene configurato in modo indipendente nelle Impostazioni della WebUI e supporta il ricaricamento immediato in caso di modifiche alla configurazione.

## Sistema di plugin

ShibaClaw rileva i plugin tramite gli entry point Python:

- **Plugin per canali** — implementano `BaseChannel` e sono rilevabili tramite `shibaclaw.integrations`
- **Plugin TTS** — implementano `BaseTTS` e sono rilevabili tramite `shibaclaw.tts`

Progetti di plugin inclusi: `shibaclaw-channel-whatsapp` (WhatsApp Web) e `shibaclaw-tts-supertonic` (sintesi vocale locale mediante Supertonic e ONNX Runtime). Gestisci l'installazione dei plugin in Impostazioni WebUI > Plugin. Consulta la [guida allo sviluppo dei plugin](docs/PLUGINS_DEVELOPMENT_GUIDE.md) (in inglese) per crearne uno.

## Sintesi vocale

Il plugin Supertonic sintetizza la voce localmente e scarica gli asset del proprio modello al primo utilizzo. Seleziona motore, voce e lingua nelle impostazioni audio della WebUI. Le voci e le lingue disponibili dipendono dal modello Supertonic installato; consulta l'[implementazione del plugin](plugins/shibaclaw-tts-supertonic/shibaclaw_tts_supertonic/engine.py).

## Automazione e pianificazione

Pianifica attività una tantum, a intervalli o cron, oppure usa attività heartbeat che leggono un file di attività e decidono se intervenire. Gestisci le attività nel pannello Automazioni; definizioni e stato sono conservati in `automation.json`. I requisiti di approvazione e le destinazioni di consegna vengono configurati per ogni attività. Consulta la [skill di automazione](shibaclaw/skills/automation/SKILL.md) (in inglese) per esempi di automazione dei flussi di lavoro.

## Base di conoscenza (RAG)

Organizza i documenti in raccolte denominate (PDF, CSV, HTML, TXT, Markdown), caricali tramite la WebUI ed esegui ricerche in un indice FAISS. L'agente può chiamare `knowledge_search` oppure puoi selezionare una raccolta con `@kb:nome`.

Installa lo stack opzionale per i documenti con `pip install shibaclaw[rag]`. Per gli embedding locali, usa `pip install "shibaclaw[rag-local]"`; il modello locale predefinito è `all-MiniLM-L6-v2` e richiede un download iniziale. I provider di embedding cloud richiedono una configurazione e inviano il contenuto dei documenti a tale provider.

## Risoluzione dei problemi

| Problema | Soluzione suggerita |
|---|---|
| Controllo generale dello stato | `shibaclaw status` |
| Log dei container | `docker logs shibaclaw-gateway` / `docker logs shibaclaw-web` |
| La WebUI non si connette | Verifica l'associazione della porta, quindi accedi di nuovo; il primo avvio richiede la creazione di un account amministratore |
| Errori del provider | `shibaclaw status` mostra lo stato della chiave API e di OAuth |
| L'accesso non riesce dopo l'aggiornamento dalla v0.9.5 | Esegui `shibaclaw reset-admin` |
| Politica di sicurezza | [`SECURITY.md`](./SECURITY.md) (in inglese) |

---

## Documentazione e contributi

Inizia dall'[indice della documentazione](docs/README.md) (in inglese), dal [riferimento API](docs/API_REFERENCE.md) (in inglese) o dalla [guida al codice DeepWiki](https://deepwiki.com/RikyZ90/ShibaClaw) (in inglese). Per contribuire, leggi [CONTRIBUTING.md](CONTRIBUTING.md) (in inglese) e le [idee per contribuire](docs/CONTRIBUTING_IDEAS.md) (in inglese), che comprendono documentazione, integrazioni, interfaccia utente e test.

ShibaClaw è distribuito con licenza [Apache 2.0](LICENSE).

## Novità

<details open>
<summary><b>v1.1.3 — 2026-10-27</b></summary>

- **Endpoint dei provider** — configura più endpoint con nomi indipendenti, inclusi server locali senza chiavi API; salva e abilita ogni endpoint separatamente.
- **Selezione del modello** — trova gli endpoint nella chat e nelle impostazioni dell'Agente, inserisci ID modello personalizzati e ripristina il modello predefinito di una chat.
- **Affidabilità dell'automazione** — conserva approvazioni, impostazioni di consegna e istruzioni delle attività durante la pianificazione, la modifica e l'eliminazione delle attività.

</details>

<details>
<summary><b>v1.1.2 — 2026-10-25</b></summary>

- **Correzioni di sicurezza** — richiede versioni corrette di `filelock` e `pypdf` per il supporto RAG opzionale e aggiorna la dipendenza `setuptools` bloccata.
- **Delega affidabile e verifiche del progetto** — le attività in background mantengono il proprio stato dopo la riconnessione della chat, distinguono l'esecuzione dalla verifica opzionale del progetto e mostrano codici di uscita reali, log limitati e durata dei controlli. Consulta la [verifica del progetto](docs/PROJECT_VERIFICATION.md) (in inglese) per la configurazione.
- **Rendering della chat** — ripristina accuratamente le risposte finali e i messaggi persi, mantiene intatto l'input attivo quando arriva un risultato in background e mostra in modo sicuro i dettagli delle attività su desktop e dispositivi mobili.
- **Installazione di Windows** — il comando PowerShell scarica il setup per utente, ne verifica lo SHA256 e lo avvia. Durante il primo avvio, la finestra nativa rimane reattiva mentre viene avviato il servizio locale.

</details>

<details>
<summary><b>v1.0.6 — 2026-10-16</b></summary>

- **Design v1.0.3, miglioramenti del runtime reintegrati** — mantiene il design originale dell'interfaccia v1.0.3 e reintegra miglioramenti e correzioni non UI di v1.0.4/v1.0.5: affidabilità del runtime, retry e cataloghi dei provider, OAuth in abbonamento, automazioni, subagenti e auto-evoluzione opzionale. Restano le protezioni della privacy, la verifica esatta dell'host del catalogo Gemini e gli aggiornamenti di sicurezza delle dipendenze. Il successivo redesign dell'interfaccia non è incluso.
- **Correzioni mirate dell'interfaccia** — mantiene raggiungibili cronologia e comandi della barra laterale e sposta Impostazioni nel footer compatto. Il badge di utilizzo del contesto è l'unico pulsante accessibile per il contesto. Desktop e telefoni più larghi usano una sola barra del compositore; sui telefoni stretti ci sono due righe con comandi touch da 44px, nomi dei modelli su una riga e contesto in percentuale. I menu di modello, ragionamento e raccolta condividono il tema, seguono i pulsanti e restano entro lo schermo.
- **Schede di login in abbonamento ripristinate** — in Impostazioni tornano le schede Claude e Google Gemini, con inserimento del codice e stato della connessione. Gemini richiede ancora la configurazione sul server di `SHIBACLAW_GEMINI_OAUTH_CLIENT_ID` e `SHIBACLAW_GEMINI_OAUTH_CLIENT_SECRET`. L'accesso OAuth reale non è stato verificato per questa versione.
- **Pannello Evolution ripristinato** — ripristina l'accesso al pannello di stato Evolution, in sola lettura, mantenendo lo stile dell'interfaccia.
- **Funzioni Library ripristinate** — ripristina il grafo delle relazioni tra profili e i dettagli dei profili, insieme ai documenti modificabili You e People, mantenendo il design originale. Library usa una sola barra compatta, con un selettore delle sezioni sugli schermi stretti. La navigazione laterale usa icone compatte con nomi in overlay e etichette sempre visibili sugli schermi touch.

</details>

Consulta il [changelog](CHANGELOG.md) per la cronologia completa delle versioni e le [release di GitHub](https://github.com/RikyZ90/ShibaClaw/releases) per i download (in inglese).
