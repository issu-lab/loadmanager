<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/loadmanager-banner-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/loadmanager-banner-light.png">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/loadmanager-banner-light.png" alt="loadManager — Gestione nativa dei carichi per Home Assistant" width="100%">
</picture>

<div align="center">

[![Status](https://img.shields.io/badge/status-stable-F800FF?style=flat-square)](#stato-del-progetto)
[![Release](https://img.shields.io/github/v/release/issu-lab/loadmanager?style=flat-square&label=release)](https://github.com/issu-lab/loadmanager/releases)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.2.3%2B-41BDF5?style=flat-square&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5?style=flat-square&logo=homeassistant&logoColor=white)](#installazione-con-marketplace)
[![License](https://img.shields.io/badge/license-MIT-F800FF?style=flat-square)](LICENSE)

[English](README.md) · **Italiano**

**Gestione automatica dei carichi elettrici per Home Assistant**

</div>

loadManager legge la potenza totale, distacca i carichi non essenziali nell’ordine scelto e li ripristina quando la potenza disponibile è sufficiente. Funziona direttamente in Home Assistant, senza AppDaemon, MQTT o pacchetti esterni. Si configura dall’interfaccia dell’integrazione.

[Installazione](#installazione-con-marketplace) · [Card in plancia](#card-in-plancia) · [Configurazione](docs/CONFIGURATION.md) · [Comportamenti da conoscere](#comportamenti-da-conoscere)

## Card in plancia

La versione in sviluppo include una card completa e due formati compatti. Le immagini mostrano dati simulati. La versione stabile `0.1.0` precede l’introduzione delle card.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/compact-it-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/compact-it-light.png">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/compact-it-light.png" alt="Compatta e Riepilogo potenza in condizioni normali, prima del distacco, in attesa di ripristino e in sovraccarico" width="816">
</picture>

Il pallino indica la **zona di consumo**. Lo sfondo e l’icona indicano **cosa sta facendo loadManager**. In entrambi i formati compatti, quando serve attenzione, compaiono uno sfondo colorato al 10% e un bordo sottile.

| Card | Significato |
|---|---|
| Colore del tema | Funzionamento normale |
| Gialla · fulmine | Possibile distacco o comando di spegnimento in attesa di conferma |
| Arancione · fulmine o clessidra | Carico distaccato o in attesa di ripristino |
| Rossa · avviso | Sovraccarico senza carichi disponibili oppure un problema al sensore, a un comando o all’integrazione |
| Grigia · pausa | Gestione automatica disattivata |

Nella terza riga il **margine disponibile di 1.210 W** indica quanto manca alla soglia gialla. Il ripristino usa un limite più prudente. Con un contratto da 3.000 W, 1.947 W già in uso e 50 W di riserva, restano 1.003 W per uno scaldabagno da 1.303 W. **Mancano ancora 300 W**. Con l’azione predefinita, tocca la card per aprire il dettaglio.

## Stato del progetto

| Voce | Stato |
|---|---|
| Versione stabile | [`0.1.0`](https://github.com/issu-lab/loadmanager/releases/tag/v0.1.0) |
| Versione in sviluppo | `0.2.0b13` · collaudo supervisionato da completare |
| Home Assistant | Minimo dichiarato e ambiente di test `2026.2.3` |
| Istanze | Una per installazione Home Assistant |
| Difficoltà | Intermedia. Servono stime prudenti e prove supervisionate |
| Prove fisiche | Interruttori, climatizzatori e due carichi insieme su versioni precedenti |

> [!WARNING]
> loadManager comanda dispositivi reali. La gestione automatica parte **disattivata** nelle nuove installazioni. Verifica le risposte dei dispositivi prima di affidarti all’automazione. Restano indispensabili le protezioni elettriche certificate. Evita di gestire gli stessi carichi anche con la versione AppDaemon.

> [!IMPORTANT]
> **Dopo un aggiornamento dalla 0.1.0 o da una beta**, ricontrolla sensore principale, potenza contrattuale, soglie, tempi, priorità e stime dei carichi. Verifica anche i due switch e l’eventuale coda di ripristino, anche se la migrazione si è conclusa senza errori.

## Comportamenti da conoscere

**Un carico può rimanere spento a tempo indeterminato.** Un conto alla rovescia a zero indica che il timer è terminato o inattivo. Controlla lo stato del ripristino, i watt disponibili e gli eventuali comandi in attesa.

| Cosa osservi | Come interpretarlo |
|---|---|
| La potenza è esattamente sulla soglia | Si entra in zona gialla o rossa solo superando la soglia. L’isteresi può mantenere attiva una zona già raggiunta. |
| Il giallo rimane dopo un calo | Il consumo stabilizzato è la media degli ultimi 20 secondi ponderata per la durata di ogni lettura. Se l’istantanea scende alla soglia gialla o sotto, il distacco giallo aspetta. Se la media resta in zona gialla, alla risalita un timer già scaduto può far intervenire subito il gestore. |
| Un picco breve provoca un distacco | Il timer rosso conta i secondi dalla prima valutazione in zona rossa. Se uno Shelly EM aggiorna ogni 15 secondi e il ritardo è 5 secondi, il primo distacco può avvenire dopo 5 secondi anche se il picco è finito dopo 2. Il gestore vede il calo alla lettura successiva. Vale per qualsiasi misuratore più lento del timer. |
| Il margine è positivo ma il carico aspetta | Il margine in plancia è relativo alla soglia gialla. Il ripristino riserva 50 W sotto la potenza contrattuale e controlla sia la potenza istantanea sia il consumo stabilizzato. |
| Un comando non è confermato | I ripristini automatici si fermano. Dopo 30 secondi compare un avviso anche sul canale di notifica configurato. Il comando resta memorizzato e non viene ripetuto automaticamente. Controlla il dispositivo, disattiva la gestione e risolvi il comando dalle impostazioni. |
| Viene distaccato un altro carico prima della conferma | Occorrono una nuova lettura del contatore dopo la richiesta precedente, il ritardo tra i distacchi e un sovraccarico persistente. Se durante il comando l’istantanea torna alla soglia gialla o sotto, il timer giallo si azzera. Il rosso resta indipendente. |
| Un carico più piccolo potrebbe ripartire | L’ultimo carico idoneo distaccato mantiene la precedenza anche se manca potenza. I carichi indisponibili, disabilitati, sospesi o senza stima utilizzabile conservano il posto mentre gli altri possono ripartire. |
| Un vecchio carico non ha una stima | Può ancora essere distaccato. Per ripristinarlo serve una stima positiva o una misura utilizzabile. Lo zero a dispositivo spento non rappresenta il consumo di esercizio. |
| Un carico riacceso a mano viene distaccato di nuovo | La riaccensione manuale confermata rimuove il carico dalla coda. Restano validi il conteggio dei ripristini automatici recenti e la scadenza originale di un’eventuale sospensione. |
| Le azioni si fermano prima della notifica | Una lettura totale assente o troppo vecchia blocca subito i comandi. Il limite predefinito è 60 secondi. Per un sensore assente l’avviso attende 120 secondi all’avvio e 30 durante il funzionamento. Una lettura scaduta durante l’uso genera subito un avviso. |
| Il contatore aggiorna lentamente | Un intervallo regolare di 15 secondi resta nella diagnostica. Dopo dieci intervalli compare un avviso se almeno il 20% supera sia il doppio della mediana sia il doppio dell’intervallo di controllo (10 secondi con i valori predefiniti). Home Assistant considera fresche anche letture ripetute dello stesso valore. Se il dato sembra fermo, verifica il misuratore. |

## Come funziona

Il gestore distingue i picchi brevi dai sovraccarichi prolungati. Le soglie dipendono dalla potenza contrattuale e dalla modalità attiva. La zona gialla usa il consumo stabilizzato, la rossa la potenza istantanea. L’immissione in rete resta visibile come valore negativo e vale zero nelle decisioni. Sono supportati W, kW e MW.

Dopo la stabilizzazione iniziale, i due timer procedono indipendentemente. Il primo a scadere può provocare un distacco. Un passaggio in rosso conserva il tempo giallo se la media resta alta. Il gestore sceglie il carico acceso idoneo con il numero più basso, registra il comando prima di inviarlo e attende la conferma dell’entità per aggiornare lo stato e il registro.

Il ripristino segue l’ordine inverso dei distacchi tra i carichi idonei (LIFO). Dopo una pausa fissa, la potenza deve bastare per tutto il ritardo finale. Se il margine viene meno, il ritardo riparte. Con 3.000 W contrattuali il totale previsto può arrivare a 2.950 W. Le stime tengono conto del picco confermato negli ultimi 30 minuti di funzionamento. Per i dispositivi `climate` puoi indicare consumi diversi per modalità e il gestore può ripristinare la modalità precedente.

**Protezione dai distacchi frequenti.** Dopo due ripristini automatici in 30 minuti, un nuovo distacco sospende il ripristino del singolo carico per 60 minuti. Gli altri carichi idonei possono ripartire. La protezione è sempre attiva. Nelle impostazioni avanzate puoi modificare solo la durata, da 1 a 1.440 minuti. L’aggiornamento mantiene la durata configurata e rimuove il vecchio interruttore.

**Misure dei singoli carichi.** Una lettura scade dopo 5 minuti. L’ultima misura positiva vale per 24 ore dalla rilevazione. Le osservazioni precedenti alla beta 8 prive di data vengono ignorate durante l’aggiornamento. La stima già salvata per un carico in coda resta valida per quel ciclo. Un’isteresi non valida torna a 50 W o al 10% della potenza contrattuale, se inferiore.

## Configurazione dei carichi e lingua

Sono supportati fino a 100 carichi di tipo `switch`, `climate` e `input_boolean`. Il riepilogo mostra nome, ordine e abilitazione. **Il numero 1 viene distaccato per primo.** Spostare un carico rinumera anche quelli esclusi. Salva tutte le modifiche e conferma per applicare la bozza. Chiudendo la finestra perdi le modifiche non salvate. La modifica dei carichi è bloccata durante un distacco o con comandi pendenti.

Entità, eventi, card ed editor seguono la lingua di Home Assistant, con inglese come lingua predefinita per le lingue diverse dall’italiano. Il sensore dell’ultimo intervento mostra azione, carico, priorità, motivo e ora locale. Il registro conserva 20 interventi e mostra inizialmente gli ultimi cinque. La card aggiorna i timer attivi ogni secondo. A zero mostra **Verifica in corso…** finché il gestore comunica lo stato successivo. A riposo i due sensori indicano 0 s.

### Personalizzare l’icona di un carico

Dalla beta `0.2.0b13`, apri **Configura → Carichi gestiti**. Seleziona un carico e scegli **Impostazioni avanzate del carico selezionato**. Nel campo **Icona del carico** cerca ad esempio `mdi:water-boiler` per uno scaldabagno collegato a una presa. Conferma il dettaglio, poi scegli **Salva tutte le modifiche**.

La scelta vale per tutte le card loadManager che mostrano quel carico. Il numero di priorità rimane visibile. Per tornare all’icona dell’entità, svuota il campo e salva. Se l’entità non ha un’icona, la card usa un simbolo generico. Le altre plance e l’entità originale restano invariate.

## Aggiungere una card

Card completa con i carichi gestiti in evidenza. Dati simulati.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/full-it-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/full-it-light.png">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/full-it-light.png" alt="Card completa con margine disponibile, consumo stabilizzato, priorità dei carichi e versione installata" width="404">
</picture>

La beta include card ed editor. Dopo l’installazione riavvia Home Assistant e ricarica il browser o l’app. Non occorre aggiungere risorse esterne.

1. Modifica la plancia e scegli **Aggiungi card → loadManager**.
2. Seleziona il dispositivo. Se ne esiste uno solo, la card lo rileva automaticamente.
3. Scegli titolo e formato. Nella card completa puoi nascondere singolarmente **Carichi gestiti**, **Controlli** e **Registro interventi**.
4. Per la pagina principale scegli **Compatta** o **Riepilogo potenza**. Il riepilogo ha altezza minima predefinita di 90 px, regolabile da 80 a 200 px. Il testo può richiedere più spazio. Il tocco apre normalmente una finestra di dettaglio. Puoi scegliere anche espansione o navigazione verso una vista locale.
5. Salva la card. Configura carichi, priorità e soglie nell’integrazione.

Esempio per aprire una vista dedicata al tocco e il dettaglio dopo mezzo secondo di pressione. Inserisci prima la card completa nella vista di destinazione e sostituisci il percorso di esempio.

```yaml
type: custom:loadmanager-card
compact: power
height: 90
action: navigate
path: /dashboard/loads
hold_action: popup
```

Per una card completa con controlli nascosti puoi usare questa configurazione.

```yaml
type: custom:loadmanager-card
show_controls: false
```

Tocca **Margine disponibile** o **Consumo stabilizzato** per leggere la spiegazione. In zona rossa la card sostituisce un margine positivo con **Sovraccarico**. Espandi i carichi per vedere icona, priorità e stato. Le righe con freccia mostrano le misure di dettaglio. In fondo trovi la versione installata, letta dal sensore di zona.

La card risolve le entità dal registro di Home Assistant. Puoi rinominare le entità della plancia senza cambiare YAML. Se sostituisci un apparecchio, aggiorna il riferimento nell’integrazione. I due switch mostrano lo stato confermato. Solo la disattivazione della gestione automatica richiede conferma perché sospende anche i ripristini. Nascondere i controlli lascia invariati i permessi di Home Assistant.

## Installazione con Marketplace

<!-- ha-marketplace:exclude-start -->

[![Apri loadManager in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=issu-lab&repository=loadmanager&category=integration)

<!-- ha-marketplace:exclude-end -->

1. In Home Assistant Marketplace apri **Repository personalizzati**.
2. Aggiungi `https://github.com/issu-lab/loadmanager` nella categoria **Integrazione**.
3. Per la versione stabile seleziona il tag `v0.1.0`. Se vuoi provare la card, fai prima un backup e scegli una beta che la includa. Le modifiche in sviluppo possono essere successive alla beta pubblicata.
4. Scarica l’integrazione e riavvia Home Assistant.
5. Vai in **Impostazioni → Dispositivi e servizi → Aggiungi integrazione → loadManager**.

I nomi dei menu possono variare con la versione dello store. Il repository è personalizzato. L’icona locale dell’integrazione è supportata da Home Assistant 2026.3 in poi.

### Installazione manuale

Scarica `loadmanager.zip` dalla [versione stabile](https://github.com/issu-lab/loadmanager/releases/tag/v0.1.0). Estrai i file in `custom_components/loadmanager/` nella configurazione di Home Assistant. Evita una seconda cartella annidata con lo stesso nome. Riavvia e aggiungi l’integrazione da **Dispositivi e servizi**.

### Aggiornamenti e versioni precedenti

Esegui un backup di Home Assistant, inclusi i dati salvati, prima di aggiornare. L’ordine di distacco viene normalizzato in ordine numerico crescente e rinumerato da 1. Controlla l’ordine prima di riattivare la gestione. Gli identificativi univoci, le impostazioni e la coda persistente vengono mantenuti. Lo storico degli interventi rimane invariato.

Prima della `0.2.0b4` il ritardo finale di ripristino era espresso in minuti. L’aggiornamento lo converte automaticamente in secondi. Il valore predefinito è 60 secondi. Con zero il ripristino può avvenire al primo controllo utile dopo la pausa fissa e le altre verifiche. La sospensione per distacchi frequenti resta in minuti. Inserisci numeri interi.

Le installazioni sperimentali con dominio `loadpilot` e la [versione AppDaemon/MQTT](https://github.com/issu-lab/load-manager) richiedono una migrazione manuale. Dopo il backup disattiva la vecchia gestione, rimuovi l’eventuale configurazione `loadpilot` e configura i carichi in loadManager. Una sola integrazione deve comandare ciascun carico.

## Primo utilizzo

1. Scegli un solo sensore di potenza totale, la potenza contrattuale in watt e il nome dell’istanza.
2. Aggiungi un carico non essenziale, la priorità e una stima positiva o un sensore di potenza. Una stima prudente è utile anche in presenza del sensore.
3. Verifica le entità create, le impostazioni avanzate e le stime delle modalità HVAC effettivamente utilizzate.
4. Prova un solo dispositivo sotto supervisione. Tieni disponibili i comandi manuali e la configurazione precedente. Abilita la gestione solo quando sei pronto.

Scegli apparecchi che tollerino l’interruzione e la ripartenza automatica. Evita ferri da stiro, lavatrici e dispositivi che potrebbero riavviarsi in condizioni pericolose o perdere il ciclo. Un `input_boolean` indica uno stato logico. Anche un dispositivo che conferma il comando senza verificare il risultato richiede una verifica indipendente.

Per le impostazioni, le notifiche e gli attributi delle entità consulta la [guida tecnica in inglese](docs/CONFIGURATION.md) e gli [esempi per la plancia](docs/CONFIGURATION.md#dashboard-data).

## Diagnostica e recupero

La diagnostica scaricabile omette nomi dei dispositivi, identificativi delle entità, orari e registro degli interventi. Prima di condividerla controlla comunque misure di potenza e impostazioni.

Il Recorder conserva lo storico dei due countdown. Le liste dettagliate e il registro cumulativo restano disponibili in tempo reale e sono esclusi dagli attributi storicizzati per contenere le dimensioni del database.

Al riavvio ripartono in memoria la finestra dei picchi e il timer di cinque minuti per l’avviso di carico bloccato. Restano le stime dei carichi in coda, le scadenze valide delle sospensioni e i comandi pendenti. I tempi precedenti ancora utilizzabili ma fuori dai nuovi limiti vengono segnalati. Se il salvataggio fallisce, le azioni automatiche si fermano.

**Prima del recupero**, controlla i dispositivi reali e fai un backup. In **Configura** apri il recupero dei dati e verifica cosa verrà cancellato. Il recupero completo sostituisce i dati operativi danneggiati, compresi storico, coda, sospensioni e comandi in attesa. Conserva carichi e impostazioni, non invia comandi e lascia la gestione disattivata finché non la riattivi manualmente. [Procedura di recupero](docs/CONFIGURATION.md#recovering-damaged-data)

## Verifiche

La suite copre il motore, i componenti simulati e un ambiente isolato con Home Assistant `2026.2.3`. Per la suite completa usa un ambiente virtuale dedicato.

```sh
python3 -m unittest discover -s tests -v
python3 -m pip install -r requirements-test.txt
python3 -m pytest tests -o asyncio_mode=auto -p no:cacheprovider --timeout=30
python3 scripts/validate_package.py
```

Apri `tests/card.html` in un browser per provare la card con entità simulate e comandi intercettati. In caso di successo `document.body.dataset.result` vale `pass`. La CI verifica anche la persistenza su Home Assistant corrente, Hassfest e Marketplace. Lo ZIP riproducibile include il contenuto dell’integrazione e la licenza MIT.

## Limiti e verifiche ancora aperte

I test su versioni precedenti hanno coperto singoli switch, modalità dei climatizzatori e due carichi insieme. La conferma dell’entità da sola non dimostra l’intervento elettrico. Stime e picchi osservati non garantiscono la potenza massima o lo spunto di avvio. Rimane possibile l’intervento del contatore.

Restano da verificare sul campo i distacchi consecutivi con più carichi, i cicli prolungati, le conferme tardive, l’indisponibilità dei sensori, gli interventi manuali, la consegna delle notifiche e l’installazione tramite Marketplace. Le immagini simulate illustrano l’interfaccia. Le verifiche aperte sono nella [roadmap](ROADMAP.md).

## Licenza

[MIT](LICENSE) — Copyright © 2026 iSSU Lab.

> [!TIP]
> Puoi usare, modificare e ridistribuire loadManager anche nei tuoi progetti. Mantieni gli avvisi di copyright e licenza richiesti dalla MIT.
>
> Se riutilizzi il progetto, apprezziamo una citazione di iSSU Lab e un collegamento al [repository originale](https://github.com/issu-lab/loadmanager). La citazione è facoltativa.

<div align="center">

Questo progetto fa parte dell’ecosistema **iSSU Open Homelab**.

<a href="https://github.com/issu-lab/Open-Homelab">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/issu-open-homelab-badge.png"
       alt="Esplora iSSU Open Homelab"
       width="480">
</a>

</div>
