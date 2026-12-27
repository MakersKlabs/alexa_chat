# Interfono Alexa

App GTK4 / libadwaita per Ubuntu che usa un **Amazon Echo** come interfono fra
questa postazione e il piano di sopra: scrivi un messaggio e l'Echo lo pronuncia;
quando dall'Echo arriva un annuncio o una chiamata, il computer lo mostra, squilla
e (opzionalmente) lo legge ad alta voce.

- Icona, voce di menu e notifiche desktop integrate in GNOME (Attività → *Interfono Alexa*)
- Avvio automatico in background opzionale
- Dati e cookie restano in `~/.config/alexa-interfono/`

## Come funziona (e cosa non si può fare)

Amazon **non espone API ufficiali** per gli Echo. L'app usa [alexapy](https://gitlab.com/keatontaylor/alexapy),
la stessa libreria dell'integrazione *Alexa Media Player* di Home Assistant, che
parla con gli endpoint non documentati dell'app Alexa.

| Direzione | Meccanismo | Ritardo tipico |
|---|---|---|
| PC → piano di sopra | *Announcement* TTS: l'Echo scelto fa un bip e pronuncia il testo | 1–3 s |
| piano di sopra → PC | Lettura dello storico comandi vocali Alexa: «Alexa, annuncia …» viene classificato come messaggio, «Alexa, interfono» come chiamata | 3–8 s |

**Limite importante:** il *Drop In* vero (audio bidirezionale in tempo reale fra
PC ed Echo) **non è possibile** con un Echo stock: Amazon lo consente solo fra Echo
dello stesso account e con l'app Alexa, con chiavi di rete proprietarie. Questo
interfono è quindi «push-to-talk»: messaggi preregistrati/annunciati e rilevamento
delle frasi pronunciate all'Echo. Per un vivavoce full-duplex servirebbe un
dispositivo diverso (es. un Echo riflashato con il progetto *echo-dot-assist/hassmic*,
oppure un interfono SIP/ESPHome/Wyoming).

## Requisiti

- Ubuntu 24.04+ con GTK 4 e libadwaita (`python3-gi`, `gir1.2-adw-1`), già presenti su desktop
- Un Amazon Echo nello stesso account Amazon (qualsiasi modello: Dot, Show, Studio, Pop…)
- Connessione a Internet (tutto passa dal cloud Amazon)
- Per la voce locale in arrivo: **Piper** (voce neurale offline, consigliata) con un
  modello italiano `.onnx`; in mancanza, `spd-say` (speech-dispatcher / espeak-ng)
- Per il campanello e l'audio: `pw-play` (PipeWire), `paplay`, `canberra-gtk-play` o `aplay`

## Installazione

```bash
./scripts/install.sh          # copia in ~/.local, crea venv con alexapy, desktop file e icone
```

Poi cerca **Interfono Alexa** in Attività (o lancia `~/.local/bin/alexa-interfono`).

Disinstallazione:

```bash
./scripts/uninstall.sh        # rimuove app, menu e icone; i dati restano in ~/.config/alexa-interfono
```

## Primo accesso

1. Al primo avvio compare la schermata **Collega il tuo account Amazon**: inserisci
   email e password, scegli il negozio (`amazon.it` di default), opzionalmente la
   chiave TOTP del generatore 2FA.
2. Se Amazon chiede una verifica (2FA, CAPTCHA, ecc.), l'app apre il browser su un
   proxy locale (solo `127.0.0.1`): completa l'accesso lì e la finestra si chiude da sola.
3. Scegli l'**Echo del piano di sopra** dall'elenco dei dispositivi.
4. Al termine l'app salva cookie e refresh token (con permessi `0600`). La password
   viene salvata solo se attivi «Ricorda la password».

Se la sessione Amazon scade, l'app mostra «Sessione scaduta»: menu → *Disconnetti account*
(o *Riconnetti*) e ripeti il login.

## Uso

### Dalla postazione (PC → piano di sopra)

- Scrivi nel campo in basso e premi **Annuncia** (o Invio): l'Echo fa un bip e legge il testo.
- I pulsanti rapidi (*Vieni giù un attimo*, *Cena pronta*, *Sono qui sotto*, *Ho bisogno di te*)
  inviano subito il messaggio.
- Lo slider in basso regola il volume dell'Echo.
- La cronologia mostra messaggi inviati, ricevuti e chiamate.

### Dal piano di sopra (Echo → PC)

- **Messaggio**: in italiano Alexa trascrive gli annunci come «dì a …»:
  «Alexa, dì a Mattia che vieni giù a cena», «Alexa, dì a tutti che cena pronta»,
  «Alexa, annuncia vieni giù» → il PC mostra, suona un campanello, legge il testo
  (se attivo «Leggi ad alta voce i messaggi in arrivo») e mostra una notifica.
  L'Echo stesso ripete l'annuncio (comportamento nativo di Alexa). Se la trascrizione
  è approssimativa, il messaggio viene riconosciuto comunque dalla risposta di Alexa
  («annuncio in corso»).
- **Chiamata**: «Alexa, interfono» (o «Alexa, chiama giù», «Alexa, campanello»…) → il PC
  squilla tre volte, mostra un banner «Ti stanno chiamando dal piano di sopra» e una
  notifica urgente. Alexa risponde «non ho capito», ma l'app rileva la frase.

Le frasi sono configurabili in **Impostazioni** (prefissi dei messaggi e frasi di chiamata).

### Impostazioni

Menu → *Impostazioni*: Echo di destinazione, rilevamento messaggi/chiamate, prefissi e
frasi di chiamata, lettura locale, intervallo di controllo dello storico (2–30 s),
comportamento alla chiusura della finestra (resta in ascolto in background), avvio
automatico, disconnessione account.

## Icona nella barra e avvio automatico

L'app espone un'icona di stato **StatusNotifierItem/AppIndicator** (il meccanismo di default
di Ubuntu: GNOME Shell la mostra nella barra in alto tramite l'estensione di sistema
`ubuntu-appindicators`), implementata in puro D-Bus/Gio senza dipendenze extra.

- Icona `org.klabs.AlexaInterfono-symbolic` accanto a volume/rete; il tooltip mostra
  `Echo · stato` (es. «Echo Dot di Mattia · Connesso»).
- **Clic** sull'icona → apre la finestra dell'interfono.
- **Menu** (tasto destro): Apri Interfono · riga di stato · Riconnetti · Impostazioni · Esci.
- L'icona si evidenzia (`NeedsAttention`) quando arriva una chiamata/messaggio o se serve
  l'accesso ad Amazon; torna normale aprendo la finestra.
- Chiudendo la finestra (X) l'app resta in background (impostazione «Resta in ascolto»);
  per uscire davvero: menu → *Esci* (o icona → *Esci*).

**Avvio automatico**: già attivo per l'utente corrente; file XDG standard
`~/.config/autostart/alexa-interfono.desktop` con `Exec=alexa-interfono --background`
(finestra non mostrata all'avvio, solo icona nella barra). Si gestisce da
**Impostazioni → Sistema → «Avvia all'accesso»**.

Se l'icona non compare: verifica che l'estensione Ubuntu sia attiva
(`gnome-extensions list --enabled | grep appindicator`), poi riavvia la sessione.

## Voce locale

I messaggi in arrivo vengono letti con **Piper** (sintesi neurale offline, ~1 s per frase):
l'app cerca l'eseguibile `piper` (in `~/.local/bin`, nel PATH o nel venv) e il modello
italiano migliore fra `~/.local/share/alexa-interfono/voices/`, `~/.config/alexa-interfono/voices/`,
`~/models/` e `~/models/piper/` (preferisce `high` > `medium` > `x_low`). In
**Impostazioni → Voce locale** puoi scegliere un altro file `.onnx`.

Per installare Piper e una voce italiana (se mancano):

```bash
pip install --user piper-tts
mkdir -p ~/.local/share/alexa-interfono/voices
cd ~/.local/share/alexa-interfono/voices
base=https://huggingface.co/rhasspy/piper-voices/resolve/main/it/it_IT
curl -fL -O $base/serena/high/it_IT-serena-high.onnx
curl -fL -O $base/serena/high/it_IT-serena-high.onnx.json
```

Se Piper non è disponibile l'app ripiega su `spd-say` (voce robotica di sistema).
`./scripts/install.sh` installa Piper e scarica `it_IT-serena-medium` quando non trova
né Piper né voci italiane.

## Note tecniche e limiti

- **API non ufficiali**: Amazon può cambiare gli endpoint senza preavviso. Log in
  `~/.config/alexa-interfono/app.log` (`--debug` per il dettaglio). Se il login dal
  browser riesce ma la verifica della sessione fallisce, il dettaglio dei passi
  (registrazione device, token, cookie) è in `~/.config/alexa-interfono/login-debug.log`;
  cookie e codici catturati restano salvati e «Accedi»/riavvio riprovano la verifica
  senza rifare il login nel browser.
- Lo storico viene interrogato ogni 3 s (configurabile). Se Amazon risponde `429`,
  l'app sospende il controllo per 60 s. Al riavvio non vengono riprodotti messaggi
  più vecchi di 5 minuti.
- Il rilevamento si basa sul **testo trascritto** dall'Echo: il PC deve essere acceso e
  con l'app in esecuzione (la finestra può restare chiusa in background).
- Le notifiche GNOME funzionano quando il file `.desktop` è installato; altrimenti
  l'app ripiega su `notify-send`.
- L'icona dell'app è in `data/icons/` (SVG scalabile + versione simbolica).
- L'app parla con Amazon: nessun salto diretto fra i due dispositivi. Chi non vuole
  dipendere dal cloud può sostituire l'Echo con un interfono locale (SIP, ESPHome,
  Wyoming); l'architettura dell'app (runtime asyncio + UI GTK) resta valida.

## Sviluppo

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install alexapy
./run.sh --debug                    # avvio dal repository
.venv/bin/python -m unittest discover -s tests -v          # test unitari
PYTHONPATH=src .venv/bin/python tests/ui_smoke.py          # smoke test GUI + screenshot
```

Struttura: `src/alexa_interfono/` (`config.py`, `intercom.py` logica pura,
`alexa_backend.py` wrapper alexapy, `runtime.py` thread asyncio/poller, `ui/` finestra
GTK, `audio.py`, `autostart.py`), `data/` desktop file e icone, `scripts/` installazione.

## Sicurezza e privacy

**Cosa viene salvato sul PC** (tutto in `~/.config/alexa-interfono/`, cartella `0700`):

| Dato | Dove | Permessi |
|---|---|---|
| Email, marketplace, uuid del device virtuale, stato (`last_history_ts`), preferenze | `config.json` | `0600` |
| Token OAuth (`refresh_token`, `access_token`, `mac_dms`) e cookie temporanei del login | `config.json` (`oauth`, `pending_cookies`) | `0600` |
| Cookie di sessione Amazon | `cookies/*.cookies` | `0600` |
| Password Amazon e chiave TOTP (solo se «Ricorda la password») | **GNOME Keyring** via libsecret; in mancanza, `config.json` | keyring / `0600` |
| Log diagnostici (`app.log`, ruotato; `login-debug.log` solo durante la verifica e cancellato se riesce) | cartella config | `0600` |

- I **testi dei messaggi** (inviati e ricevuti) non vengono scritti su disco: restano
  in memoria nella finestra e non compaiono nei log (solo tipo e numero di caratteri).
- **Connessioni**: solo HTTPS verso Amazon (verifica certificati di default). L'unica
  porta in ascolto è il **proxy di login temporaneo** su `127.0.0.1` (porta casuale,
  timeout 4 minuti, chiuso subito dopo il login). Durante il login un processo locale
  potrebbe raggiungere quella porta e usare la sessione in corso: non esporre mai il
  proxy in rete e completa il login subito.
- **Amazon**: annunci e frasi vocali transitano e sono conservati dal cloud Amazon
  (storico voci secondo le impostazioni privacy di Alexa). L'app registra un
  **dispositivo virtuale** sull'account, visibile in *Dispositivi* nell'app Alexa.
- **Notifiche**: il testo dei messaggi in arrivo compare nelle notifiche desktop, che
  GNOME può mostrare sulla schermata di blocco (disattivabile in Impostazioni → Notifiche).
- **Revoca**: *Disconnetti account* cancella cookie, token e segreti dal portachiavi,
  ma il dispositivo virtuale e il suo refresh token restano validi lato Amazon finché
  non lo rimuovi dall'app Alexa (*Dispositivi → Echo e Alexa → rimuovi*) o cambi password.
- **Limiti**: API non ufficiali (Amazon può romperle o chiedere verifiche), nessuna
  firma del codice, dipendenze da PyPI (`alexapy`, `aiohttp`, `httpx`, `onnxruntime`,
  `piper-tts`) e modelli voce da Hugging Face. Non usarlo per comunicazioni sensibili.
- Chi ha accesso alla tua sessione utente (o alla cartella config) può inviare annunci
  all'Echo e leggere lo storico voci: `config.json` e i cookie vanno trattati come
  credenziali.
