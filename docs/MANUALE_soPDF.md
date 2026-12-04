# soPDF — Split PDF per barcode

[README](../README.md) · [Manuale estrazione e decoder](MANUALE_DECODE.md)

## Indice

- [Scopo e avvio](#scopo-e-avvio)
- [Avvio rapido sicuro](#avvio-rapido-sicuro)
- [Installazione e portabilità](#installazione-e-portabilità)
- [Configurazione con commenti inline](#configurazione-con-commenti-inline)
- [Omonimie, lock e sicurezza](#omonimie-lock-e-sicurezza)
- [Ripresa dopo interruzione](#ripresa-dopo-interruzione)
- [Trasferimento degli OK su SSH](#trasferimento-degli-ok-su-ssh)
- [Problemi comuni](#problemi-comuni)
- [Checklist operativa](#checklist-operativa)
- [Verifiche](#verifiche)

> **Attenzione:** il config distribuito abilita SFTP ed email. Un invio SFTP
> riuscito rimuove il file da `out_pdf` e sovrascrive l'eventuale omonimo remoto.
> In modalità piatta anche gli OK locali con lo stesso barcode si sovrascrivono.
> Non eseguire il primo test con documenti unici o destinazioni di produzione.

## Scopo e avvio

`soPDF.py`, accanto a `main.py`, divide PDF multipagina in pagine singole.
Legge il barcode chiamando **la CLI esterna** di `main.py`, quindi rinomina e,
se configurato, comprime le pagine riuscite. Non modifica il motore di estrazione.

Da terminale, nella cartella del progetto:

```powershell
python soPDF.py
python soPDF.py -config soPDF_config.jsonc
```

Una passata, poi esce. Nessun servizio o scheduler incorporato. Lo scheduling
resta a carico dell'utente. Sono accettate estensioni `.pdf` anche maiuscole.
File arrivati dopo la scansione della cartella saranno presi alla passata successiva.

Codici di uscita: **0** tutto riuscito (anche cartella vuota), **1** errori di
documento/pagina o di lavorazione, **2** altra istanza/lock non recuperabile,
**3** configurazione non valida. Un file ancora instabile viene saltato, non è KO.

## Avvio rapido sicuro

1. Installare le dipendenze e preparare un template già verificato con `main.py`;
   vedere il [manuale decoder](MANUALE_DECODE.md). L'editor non serve durante lo split.
2. Copiare `soPDF_config.jsonc` in un config di prova. Non sostituire l'originale.
3. Nella copia impostare `transfer.enabled=false`, `transfer.notify.enabled=false`
   ed `email.enabled=false`. Così si disattivano trasferimento e notifiche dei due
   canali; il report locale resta attivo.
4. Assegnare a **tutte** le cartelle in `paths` directory di prova distinte,
   non annidate. In particolare `tempDir` non deve puntare ai job reali.
   Usare percorsi assoluti per evitare ambiguità.
5. Verificare `extractor.customer`, `extractor.template` e `barcode.jsonField`:
   devono corrispondere al template e al campo prodotto dal lettore. Un esempio
   con `codice_documento` non produce automaticamente il campo `barcode_top`.
6. Impostare `parallel.maxWorkers=1` e `out_pdf_dir_separation=true`.
   Se non si vuole usare AI, disabilitare **entrambi** i permessi nel lettore,
   come spiegato nel [manuale decoder](MANUALE_DECODE.md#regole-di-fallback-barcode).
7. Mettere nella cartella di ingresso una **copia** di un piccolo PDF noto.
   Eseguire il comando seguente con percorsi assoluti adattati alla propria macchina.

```powershell
python 'C:\soPDF\soPDF.py' -config 'C:\soPDF\soPDF_test.jsonc'
$LASTEXITCODE
```

Risultato atteso: una pagina PDF per ogni lettura OK in `out_pdf`, eventuali pagine
KO in `err_pdf`, sorgente archiviato in `worked_pdf`, report JSON in `reportDir`
e traccia nel log. I nomi reali delle directory sono quelli della copia del config.
Aprire gli output, confrontare i barcode con le pagine originali e verificare
conteggi e qualità dopo la compressione. Un exit code 0 con ingresso vuoto non
dimostra che sia stato elaborato un documento.

Solo dopo questa prova riattivare, uno alla volta, email, SFTP e scheduling.
Per SFTP usare prima una destinazione di test: un file sparito da `out_pdf` può
essere stato trasferito correttamente, non perso.

## Installazione e portabilità

L'utilità usa la libreria standard, `pypdfium2` e `Pillow`:

```powershell
python -m pip install pypdfium2 Pillow
```

Non richiede Ghostscript, ImageMagick o altri eseguibili per la compressione.
**Non è però Python puro:** PDFium e Pillow contengono codice nativo. Le wheel
devono essere disponibili per architettura, sistema e versione Python del QNAP;
un Python pulito da solo non garantisce compatibilità. Non è ancora verificata
la compatibilità con un particolare QNAP. Il codice dell'utilità richiede Python 3.9+;
il `main.py` attuale può avere requisiti più alti e richiede le proprie dipendenze.
Per installare l'intero progetto vedere anche `requirements.txt` e il README.

`extractor.python` vuoto usa lo stesso interprete dell'utilità; se necessario
specificare un altro interprete/venv. `extractor.mainPy` vuoto usa `main.py`
accanto all'utilità. La directory di lavoro del comando è quella di `main.py`.
Template, permessi AI e dipendenze del lettore restano gestiti da quel programma.
`-no-ai-bootstrap` non disabilita l'eventuale fallback AI barcode: vedere
[MANUALE_DECODE.md](MANUALE_DECODE.md).

## Configurazione con commenti inline

File predefinito: `soPDF_config.jsonc`, accanto all'utilità. Ogni impostazione
è spiegata sulla stessa riga con `//`. Ammessi anche commenti `/* ... */` e
virgole finali. Stringhe, URL e backslash non vengono trattati come commenti.
In stringhe JSON i backslash Windows devono essere doppi, oppure usare `/`.
VS Code riconosce il formato JSON con commenti.

Le sezioni mancanti ricevono i default. Tipi, intervalli e chiavi sconosciute
non validi bloccano l'avvio prima della presa in carico. I percorsi relativi
partono sempre dalla cartella dell'utilità, anche usando un config esterno.
Le cartelle dati devono essere distinte e non contenute l'una nell'altra.

### Default interni e config distribuito

I default si applicano alle chiavi mancanti: **non sostituiscono** i valori scritti
nel config. Per conoscere il comportamento di un lancio leggere il file utilizzato.

| Impostazione | Default interno, se assente | Config distribuito attuale |
|---|---|---|
| `compression.dpi` | 150 | 100 |
| `compression.jpegQuality` | 60 | 50 |
| `barcode.validationRegex` | Nessun filtro regex | `^[sS][0-9]{7}$` |
| `transfer.enabled` | `false` | `true` |
| `email.enabled` | `false` | `true` |

Questa tabella descrive la configurazione al momento della revisione del manuale;
una copia locale può avere valori diversi. Le impostazioni OCR e AI sono invece
in `web/src/config.json`; i template non vanno inseriti in quel file.

### Cartelle

| Chiave in `paths` | Default | Contenuto |
|---|---|---|
| `in_pdf` | `in_pdf` | Originali da prendere in carico |
| `out_pdf` | `out_pdf` | `<barcode>.pdf` sovrascritto; con separazione attiva `<outputName>/<barcode>.pdf` + suffissi |
| `err_pdf` | `err_pdf` | `<outputName>/<outputName>_p<N>.pdf`, pagine KO originali |
| `worked_pdf` | `worked_pdf` | `<outputName>/<outputName>.pdf`, sorgente elaborato |
| `tempDir` | `temp_split` | Job, pagine, JSON, stato di ripresa e lock |
| `logDir` | `logs` | Log di testo |
| `reportDir` | `reports` | Report per lancio e stato delle notifiche di trasferimento |

Le cartelle vengono create all'avvio. Non eliminare `temp_split` mentre lavora.
Gli originali vengono archiviati anche se alcune pagine sono KO. Un PDF che non
si può dividere va invece intero in `err_pdf/<outputName>/<outputName>.pdf`.

Per i nuovi job, `outputName` è `AAMMGG_<origine senza estensione>`, con data locale di
presa in carico. Per esempio `A.pdf` il 10/11/26 produce `261110_A`; i successivi
omonimi producono `261110_A_1`, `261110_A_2`, ecc. L'11/11/26 si riparte da
`261111_A`. Nessun carattere casuale. I nomi mantengono il case originale ma
le collisioni sono confrontate senza distinzione maiuscole/minuscole anche su Linux.
Il controllo riguarda tutte e tre le destinazioni e i nomi prenotati dai job.

Il nome è riservato con una cartella in `worked_pdf` prima del pickup e salvato
in `job.json`: una ripresa, anche il giorno dopo, non cambia nome. I job già
avviati conservano il nome salvato, anche nel precedente formato `<origine>_GGMMAA`.
I file e le cartelle storici non vengono rinominati. Una cartella
di prenotazione vuota può restare dopo un errore: non viene riutilizzata né cancellata
automaticamente. Le cartelle OK/KO vengono create solo quando servono.
Gli ingressi sono fotografati prima di riprendere i job: anche i file arrivati
durante la ripresa attendono la passata successiva.

### Separazione degli OK e sovrascrittura

`out_pdf_dir_separation` è un booleano al primo livello, **false per default**
anche se assente dal config. Con `false`, gli OK vanno direttamente in `out_pdf`,
senza creare sottocartelle. Se il nome esiste viene sostituito: **vince l'ultima
pubblicazione**, anche fra pagine dello stesso PDF. Nessun suffisso `_1` sugli OK.
Il confronto ignora maiuscole/minuscole e il nome finale conserva il case del
nuovo barcode. La sovrascrittura è definitiva, senza backup dell'output precedente;
gli originali sorgenti restano archiviati. Ogni sostituzione è segnalata con WARNING.

Con `true` si mantiene il comportamento separato descritto nella tabella:
cartella per sorgente e suffissi `_1`, `_2`, ecc. per i duplicati, senza sovrascrivere.
`err_pdf` e `worked_pdf` mantengono sempre le sottocartelle e i suffissi protettivi;
`onDuplicate` non si applica agli OK nella modalità piatta.

La modalità si salva nel job alla presa in carico: cambiare config non cambia
le destinazioni dei job già iniziati. I job della versione precedente con
`outputName` ma senza modalità conservano le sottocartelle degli OK.
Nella ripresa piatta un output completato con contenuto diverso è accettato
(può essere stato sostituito da un'altra pagina); se manca resta un errore.
Una pubblicazione interrotta può ripubblicare sopra un file più recente.
Le vecchie sottocartelle e i file già presenti non vengono migrati o eliminati.

I job preesistenti senza `outputName` completano tutto nel vecchio schema:
OK nella radice `out_pdf`, KO in `err_pdf/<jobId>`, archivio in `worked_pdf/<jobId>`.
Gli output già presenti non vengono spostati. In modalità separata barcode ripetuti nello stesso PDF
usano `_1`, `_2`, ecc.; lo stesso barcode in PDF diversi rimane senza suffisso
perché appartiene a sottocartelle diverse.

### Accodamento dei doppioni

Il config distribuito usa `onDuplicate: "append"`: quando una pagina OK ha lo
stesso nome/barcode di un PDF nella destinazione, viene aggiunta **in fondo**
al PDF esistente, senza suffissi e senza perdere le pagine precedenti.
Esempio: `S0002150.pdf` di due pagine diventa di tre pagine al nuovo arrivo.
Funziona anche tra esecuzioni diverse e con destinazioni già multipagina.
Il confronto del nome ignora maiuscole/minuscole e conserva il nome esistente.
Non viene fatta deduplicazione del contenuto: ogni nuovo arrivo viene accodato.

Questa modalità prevale sulle regole legacy di sovrascrittura/suffisso descritte
sopra, **solo per le pagine OK**. Con cartelle separate l'accodamento avviene
nella sottocartella del sorgente; con `out_pdf_dir_separation=false` nella radice
di `out_pdf`. Bianche, KO e originali archiviati restano invariati.
Impostare `onDuplicate: "suffix_n"` ripristina il comportamento legacy.

PDFium unisce i PDF senza rasterizzare nuovamente le pagine già presenti.
Una copia unita persistente e un intento con hash vengono salvati prima della
sostituzione atomica dell'output. Alla ripresa, un risultato già pubblicato non
viene accodato una seconda volta. Se il PDF esistente è illeggibile o cambia
durante una pubblicazione interrotta, l'output non viene sovrascritto e il job
resta disponibile per verifica/ripresa. Più file con nomi equivalenti per case
su filesystem case-sensitive richiedono verifica manuale.

La modalità viene salvata alla creazione del job: i job preesistenti conservano
le regole precedenti. In append i worker effettivi sono sempre **1**, anche se
configurati maggiori, per mantenere l'ordine delle pagine. Fra sorgenti viene
usato l'ordine di elaborazione ordinario (riprese prima, poi nuovi ingressi).
I conteggi OK del report restano riferiti alle pagine elaborate nella passata,
non al totale storico di pagine del PDF accodato. Nessuna nuova dipendenza.

Nel log, `CREATE_PDF` indica la prima creazione, `APPEND_PAGE` un accodamento
reale a un file esistente. Ogni evento riporta `source` (PDF originale),
`sourcePage` (pagina originale, numerata da 1), `destination` (percorso PDF),
`destinationPage` (posizione aggiunta, da 1), `pagesBefore` e `pagesAfter`.
`appendAfterPage` esplicita dopo quale pagina della destinazione viene accodata
la nuova pagina (0 per un file appena creato). Esempio: `sourcePage=227`,
`appendAfterPage=4`, `destinationPage=5`: pagina originale 227 accodata dopo
pagina 4 del PDF destinazione, diventando pagina 5.
`job` e `operationId` permettono di correlare le operazioni.
La ripresa usa invece `APPEND_RESUME`, con `operation` che distingue creazione
e accodamento e `alreadyPublished=True` se l'output era già stato pubblicato.
Non contare un evento di ripresa come un nuovo doppione; usare `operationId`
per deduplicare eventuali riprese ripetute. Per intenti creati da versioni
precedenti, conteggi non disponibili sono indicati con `unknown`.
Questi eventi identificano barcode/nomi ripetuti, non provano identità visiva
del contenuto delle pagine. I vecchi log non vengono riscritti.

### Continuazioni senza barcode

`barcode.appendWithoutBarcode: true` (attivo nel config distribuito) accoda le
pagine non bianche senza seriale valido all'ultimo barcode valido dello stesso
PDF sorgente. Richiede `onDuplicate: "append"`; il default nel codice è `false`
per preservare i config precedenti. I job salvano questa scelta alla creazione:
quelli preesistenti senza la voce mantengono il comportamento precedente.

Il controllo delle bianche precede sempre la lettura. Una pagina bianca viene
conservata separatamente e non azzera il barcode corrente. Un nuovo barcode
conforme alla regex diventa il riferimento per le pagine successive.
Esempio: pagina 1 `S0002440`, 2 bianca, 3 scritta senza barcode, 4 `S0002441`,
5 `S0002450`, 6 `S0002460`, 7 e 8 scritte senza barcode, successive bianche:
gli output hanno rispettivamente 2, 1, 1 e 3 pagine, nell'ordine originale.

Ogni nuovo sorgente riparte senza barcode corrente. Le pagine senza seriale
prima del primo barcode valido restano KO. Se `b.pdf` legge `S0002441` e
contribuisce tre pagine non bianche complessive, queste vengono accodate alle
quattro già prodotte da `a.pdf`: `S0002441.pdf` contiene sette pagine, con
`out_pdf_dir_separation=false`. Con cartelle separate gli output restano separati.

Prima dell'accodamento viene completato l'eventuale retry a 180°. Se entrambe
le letture non trovano un seriale valido (assente/vuoto, `invalidValues` o regex
non rispettata), viene accodata la pagina originale, non la copia ruotata.
Il codice di uscita 1 è riconosciuto come mancata lettura solo se il JSON
contiene esplicitamente il campo barcode con valore null oppure una stringa
di `invalidValues` (come `N/A`). Campo assente o tipo errato restano errori.
Timeout, errori di avvio, JSON mancante/corrotto e altri errori del lettore
restano KO. Con controllo bianche abilitato, un errore di analisi impedisce
l'accodamento automatico, ma non la normale lettura di un barcode valido.

La modalità è sequenziale, anche con più worker configurati. Lo stato pagina
salva `barcodePage` (pagina sorgente del seriale), `continuation` e
`continuationReason`; il log aggiunge `CONTINUATION`, oltre agli eventi append.
Le continuazioni contano come pagine OK. La ripresa usa gli intenti persistenti
esistenti e non ripete accodamenti già pubblicati.

Attenzione: un barcode illeggibile può apparire assente. In tal caso la pagina
può essere associata al documento precedente. Calibrare anche la soglia delle
bianche sulle scansioni reali; originali completi sempre archiviati.

### Pagine bianche

Prima della lettura barcode, `blankPages.enabled=true` abilita un controllo
visivo dell'intera pagina. PDFium rende a `blankPages.dpi` (default 100 DPI);
NumPy conta come contenuto i pixel con luminanza inferiore a `whiteThreshold`
(default 245 su 255) **oppure** differenza fra canale RGB massimo e minimo
maggiore o uguale a `colorThreshold` (default 20 su 255). Il nero è sempre
contenuto, anche senza saturazione; il controllo cromatico rileva colori chiari.
Non servono nuove dipendenze.

Una pagina è bianca se la percentuale di contenuto è **minore o uguale** a
`maxContentPercent` (default **0.1**, cioè almeno 99,9% sfondo). Piccoli puntini
sono tollerati. Soglie e DPI vanno calibrati sulle scansioni reali: testo molto
scarso, tenue o barcode piccoli possono richiedere una percentuale più bassa.
Non viene escluso alcun margine della pagina. Il controllo è euristico, non OCR.

Le pagine bianche **non sono eliminate**: il PDF della singola pagina, invariato,
è pubblicato in `paths.blank_pdf` (default `pagine_bianche`), in sottocartelle
per sorgente, con nome `<cartella>_p<N>.pdf`. Niente barcode, rotazione o
compressione per queste pagine. Il sorgente completo resta in `worked_pdf`.
Un errore di analisi non classifica mai la pagina come bianca: viene registrato
nel log e si prosegue con il lettore barcode.

Report JSON: `blank` per ogni PDF e in `totals`, separato da `ok` e `ko`.
Le pagine bianche rientrano in `processedPages`, non negli errori; conteggi
visibili anche nelle email testo/HTML (segnaposto `{blank}`). Lo stato job
conserva `blankAnalysis.contentPercent` per la diagnostica. Pubblicazione e
ripresa mantengono le stesse garanzie degli altri output.

### Lettura e nomi

`extractor` imposta customer, template, argomenti extra e timeout **per pagina**.
Il comando usa una lista di argomenti, senza shell:

```text
python main.py -customer UNKNOWN -template barcode001 -no-ai-bootstrap -outputTemplatePath <job>/pages/1.json -eo <job>/pages/1.pdf
```

KO significa: exit code non zero, timeout, JSON mancante/corrotto, campo assente,
barcode non stringa/vuoto, valore in `invalidValues` o regex non rispettata.
`barcode.jsonField` è un campo di primo livello del JSON (default `barcode_top`).
`validationRegex` si applica all'intero valore e distingue maiuscole/minuscole.
Assente o vuota (anche solo spazi) disabilita il filtro regex: qualunque valore
letto è ammesso, salvo valore mancante/vuoto e quelli in `invalidValues` (es. `N/A`).
Il config distribuito usa `^[sS][0-9]{7}$`: accetta `S0000957` e `s0001087`.
Per accettare solo maiuscole usare `^S[0-9]{7}$`, solo minuscole `^s[0-9]{7}$`.
La regola non è imposta dal codice; il default senza voce è nessun filtro regex.
Nessuna conversione: `s0001087` conserva la minuscola anche nel nome file.
Una mancata corrispondenza attiva il retry ruotato se abilitato, poi l'eventuale KO.
Il valore viene privato degli spazi esterni. I caratteri non validi
nei nomi Windows sono sostituiti da `_`; nomi riservati e lunghezze eccessive
vengono resi sicuri. Questo può produrre collisioni: si applica il suffisso `_n`.

### Parallelismo

`parallel.maxWorkers` mancante, `null`, 0 o 1: sequenziale, niente pool.
Un intero maggiore di 1 abilita un pool di thread, ognuno con un processo
`main.py` separato. Nessun calcolo automatico sul numero di CPU. Default **1**.
Gli originali sono sempre elaborati uno per volta. Le chiamate PDFium interne
sono serializzate; gli estrattori esterni restano indipendenti. Con worker
paralleli l'ordine di assegnazione dei suffissi ai barcode uguali non è garantito.
In modalità piatta, più worker rendono non deterministico il vincitore fra pagine
con barcode uguali: vince chi pubblica per ultimo, non l'ultima pagina numerica.
Il programma avvisa nel log, senza modificare i worker configurati. Per ordine
sequenziale impostare 0 o 1. I PDF sorgenti restano elaborati uno alla volta.

### Rotazione dopo mancata lettura

`barcode.rotationOnFailureReading=true` (anche se la voce manca) abilita un
secondo e ultimo tentativo dopo qualunque errore del lettore, inclusi barcode
assente e timeout. Le pagine già riconosciute bianche saltano il lettore;
con `blankPages.enabled=false` seguono invece il normale percorso barcode.
`false` mantiene il singolo tentativo.
La copia temporanea usa `/Rotate` di 180° rispetto all'orientamento corrente,
senza modificare o rasterizzare il contenuto: la zona del template rimane la
stessa, ma legge la parte opposta del foglio originale.

Se il retry riesce, compressione e pubblicazione usano la pagina **ruotata**,
anche se la compressione è disabilitata, saltata o fallisce. Se anche il retry
fallisce, in `err_pdf` va la pagina non ruotata, con entrambi gli errori nel log.
L'origine archiviata in `worked_pdf` rimane invariata. I log `ROTATE` tracciano
il tentativo e l'eventuale successo. Ogni tentativo ha il proprio timeout.

### Compressione

Solo pagine OK, **dopo la lettura sulla pagina originale o ruotata**. `compression.enabled` attiva
il motore `raster`: render PDFium, codifica PDF/JPEG Pillow. Non è uno ZIP.
`dpi` (default 150), `jpegQuality` (60, intervallo 1–95) e `grayscale` controllano
qualità e peso. Le dimensioni fisiche della pagina sono mantenute entro gli
arrotondamenti del render. Il risultato viene riaperto per verificarne la struttura.

Il raster perde testo selezionabile, vettori, collegamenti, livelli e annotazioni
interattive. `skipIfHasText=true` evita la trasformazione se trova testo nativo.
Non è una garanzia di conservazione di tutte le caratteristiche PDF.
`minGainPercent=10` conserva l'originale se il risparmio è sotto il 10%; con
`keepOriginalIfLarger=true` non accetta mai un aumento di peso. Abbassare la
qualità può rendere il barcode dell'output meno leggibile: tarare su documenti reali.

Un errore di compressione conserva la pagina originale e scrive un WARN: non
trasforma una lettura riuscita in KO. Le pagine KO e l'origine archiviata non
vengono compresse. Nessuna promessa di riduzione: una scansione già ottimizzata
potrebbe rimanere invariata. I PDF vengono pubblicati completi: per gli OK piatti
si usa una copia temporanea e `os.replace` nello stesso filesystem; nessun PDF
parziale sostituisce il precedente. Per il cambio di case del nome possono servire
due rinomine: in caso di interruzione la ripresa ripubblica dal file preparato.
Le pubblicazioni senza sovrascrittura usano hard link sul filesystem di output:
occorre un filesystem che li supporti (verificare anche eventuali mount di rete).

### Log

Solo file di testo e console: l'utilità **non usa SQLite**. `main.py` scrive
invece già autonomamente sul proprio DB; quel comportamento non viene cambiato.
Con più processi SQLite può perdere eventi per contesa: per questa utilità
fare riferimento al log di testo.

`log.fileName=split.log`, `log.maxSizeMB=10` (10 × 1024 × 1024 byte),
`log.backupCount=5`, `log.level=INFO`. La soglia ammette decimali positivi.
Con zero backup il file attivo viene troncato alla rotazione, senza storico.
Un singolo messaggio più grande del limite può comunque superarlo.
Livelli: DEBUG, INFO, WARN/WARNING, ERROR. INFO raccomandato per traccia completa.

Ogni evento contiene data/ora locale, livello, operazione, job e pagina:

```text
2026-11-09 10:15:02 | INFO | PICKUP | job=... | file=a.pdf sha256=...
2026-11-09 10:15:09 | INFO | EXTRACT | job=... p1 | barcode=S0000854
2026-11-09 10:15:10 | INFO | COMPRESS | job=... p1 | bytes=250000->90000
2026-11-09 10:15:15 | ERROR | EXTRACT | job=... p3 | exit=1 stdout=... stderr=...
```

Il riepilogo riporta job, pagine OK/KO e risparmio delle pagine di questa passata.
Non viene registrata la chiave API Brevo. Gli output del lettore possono contenere
dati del documento: proteggere l'accesso ai log.

### Report ed email Brevo

Un lancio con A.pdf, B.pdf e C.pdf produce **un report JSON e una email** per
tutti e tre. Il report si trova in `paths.reportDir` (default `reports`), con
nome `run_<AAMMGG>_<HHMMSS>_<id>.json`: data, ora e id evitano collisioni. Nessun report né
email nuova quando non ci sono elaborazioni (i soli file instabili sono saltati).
I report non vengono cancellati automaticamente; `reports/` è ignorata da Git.

Il report contiene inizio/fine/durata del lancio e un blocco `pdfs` per sorgente:
nome originale, outputName, tempi, fogli totali/processati, OK/KO, ruotati,
esito e lista `errors` con nome file, pagina e motivo. Su PDF illeggibile il
totale fogli è `null`, non un conteggio inventato. I job vecchi senza data di
inizio hanno tempi non disponibili. Le durate dei job ripresi includono le pause.
`totals` raccoglie i conteggi, `email` stato e tentativi. Il report viene scritto
atomicamente prima e durante la lavorazione e prima della pulizia dei job.
Un arresto brusco lascia l'ultimo checkpoint, non necessariamente l'ultima pagina.

`email.enabled` abilita gli invii; `sendOn` ammette `always` (default), `error`,
`never`. Nel config distribuito l'invio è abilitato. Il blocco SMTP precedente è
stato sostituito: vecchie chiavi SMTP vanno rimosse dal config.
`from` contiene nome e indirizzo verificato, `to` una lista di indirizzi.
`apiKeyEnvVar` indica la variabile dell'ambiente o del `.env` accanto a soPDF.py:
il default è `BREVO_API_KEY`; se hai usato `BREV_API_KEY`, imposta esattamente
quel nome nel config oppure correggi tu il `.env`. L'ambiente prevale sul file.
La chiave non è mai salvata nei report o stampata nei log.

Oggetto, oggetto in caso di errori (`subjectOnError`, facoltativo), testo e HTML
si configurano in `soPDF_email.jsonc`, indicato da `email.templateFile`.
In cima al file trovi i segnaposto disponibili; per esempio
`soPDF - {total_pdfs} PDF, {total_pages} fogli - {status}`.
`fileTemplate` e `errorTemplate` compongono le righe per PDF ed errori.
Il layout HTML è separato in `soPDF_email.html`, selezionato con `bodyHtmlFile`
(percorso relativo al JSONC). Se presente prevale su `bodyHtml` inline.
In alto ci sono i tre indicatori Fogli totali/OK/KO. Segue un blocco per PDF:
intestazione con esito, conteggi e tempi; tabella Foglio / Errore / Salvato come.
Ogni foglio in errore ha la propria riga in ordine numerico, senza raggruppamento
per motivo. Errori dell'intero documento sono indicati come "Documento" in fondo.
I PDF senza errori hanno un blocco compatto. Palette sobria blu notte, verde
spento e bordeaux, con righe alternate grigio chiaro e stili inline per email.
I PDF con errori sono elencati prima, poi in ordine alfabetico.
`{pdf_blocks}` contiene i blocchi HTML già protetti generati dal codice;
`{status_color}` è il colore di esito. I vecchi segnaposto `{pdf_rows}` e
`{error_section}` restano supportati per template personalizzati preesistenti.
Gli altri dati restano escaped.
I motivi brevi sono salvati in `reasonShort` accanto alla diagnostica originale
`reason`, che resta integra nel JSON e nel log. Per i report delle vecchie versioni
si usa una traduzione prudente in visualizzazione: mai stdout/stderr, separatori
o percorsi locali nell'email. Errori non riconosciuti rimandano al report/log.
Date email in formato gg/mm/aaaa HH:MM:SS e durate HH:MM:SS; i dati JSON
mantengono ISO e secondi. Si mostrano al massimo 100 errori per PDF, con nota
per gli altri; il report locale resta completo. Nessuna emoji necessaria alla lettura.
I dati HTML sono protetti; per scrivere graffe letterali usare `{{` e `}}`.
Segnaposto sconosciuti vengono rifiutati prima dell'elaborazione.
Dentro Python i dati sono disponibili in `Runner.report.data`; la funzione
`soPDF_reporting.render_email` restituisce il messaggio e il dizionario dei
segnaposto. Nessun allegato viene mai aggiunto.

L'invio usa HTTPS `POST https://api.brevo.com/v3/smtp/email`, con timeout
`email.timeoutSec`. Un errore di invio non cambia l'esito dell'elaborazione;
stato `failed` nel report, WARNING nel log. I riepiloghi `pending`/`failed`
entro `retryDays` (default 7) sono ritentati al lancio successivo, anche vuoto,
in un'unica email insieme al riepilogo corrente, se presente. I job ripetuti
nel recupero sono conteggiati una sola volta usando l'osservazione più recente.
I report scaduti restano sul disco, ma non vengono più ritentati.
Brevo 201 significa accettazione, non conferma della consegna. Un timeout o
un arresto dopo l'accettazione può causare un duplicato al retry: non è garantito
l'invio esattamente una volta. I report locali permettono sempre la verifica.

## Omonimie, lock e sicurezza

Ogni sorgente viene spostato subito in un job `<AAMMGG>_<HHMMSS>_<nome>_<uuid>`: due `a.pdf`
successivi non condividono cartelle. Non si può impedire che il mittente
sovrascriva un file già presente in `in_pdf` **prima** della presa in carico.
Per consegna affidabile copiare con estensione `.part` e rinominare in `.pdf`
solo a copia completata. Il controllo dimensione/mtime per `minFileAgeSec`
è una protezione euristica, non certifica la fine di una copia sospesa.
Si raccomanda `in_pdf` e `tempDir` sullo stesso filesystem per una presa in
carico atomica; su filesystem diversi viene usata copia seguita da rimozione.

Un lock esclusivo impedisce due istanze sulla stessa area temporanea.
`lockStaleMin` non autorizza mai a rubare il lock di un PID ancora vivo.
Un lock sufficientemente vecchio viene recuperato solo se il processo locale
risulta terminato. Lock illeggibile o di altro host: verifica manuale necessaria.
Non condividere le stesse cartelle dati tra configurazioni con `tempDir` diversi.

## Ripresa dopo interruzione

Ogni job conserva `job.json` con le pagine completate e i file destinazione.
All'avvio, prima dei nuovi ingressi, vengono ripresi i job incompleti.
Gli esiti già salvati non sono rielaborati; una pubblicazione interrotta viene
riconciliata controllando hash e destinazione. Stato scritto con sostituzione
atomica. La configurazione corrente viene usata per le pagine ancora mancanti.
Non modificare o rimuovere output e stato durante la ripresa.

In caso di errore infrastrutturale (disco pieno, permessi, pubblicazione fallita)
il job e l'origine vengono mantenuti in `temp_split`, con errore nel log.
Ripristinare la causa e rilanciare. Job senza stato valido: controllo manuale,
nessuna cancellazione automatica. `keepTemp=true` conserva i job terminati per
debug, senza rielaborarli. Con false vengono puliti solo i job terminati.
La sola lettura sul sorgente preso in carico viene rimossa su Windows; anche
la pulizia riprova la rimozione di file temporanei in sola lettura. Il file
`job.json` viene eliminato per ultimo. Se la pulizia fallisce, il job resta
completato: WARN `CLEANUP`, nessun errore di estrazione né exit code 1 per questo
solo motivo. Alla prossima passata viene ritentata solo la pulizia.
Una cartella senza `job.json` viene segnalata come orfana con WARN, senza
cancellazione, ripresa o errore di uscita: richiede verifica manuale.
La ripresa limita i duplicati dopo un arresto del processo; non sostituisce un
backup e non garantisce transazioni distribuite contro guasti disco/power loss.

## Trasferimento degli OK su SSH

La sezione `transfer` abilita l'invio a **un solo endpoint**. Il trasporto è
**SFTP su SSH tramite paramiko**, non il protocollo SCP legacy: il server deve
avere SFTP abilitato e supportare `posix-rename@openssh.com` (OpenSSH lo supporta).
Installazione: `python -m pip install paramiko`, oppure usare `requirements.txt`.

Impostare `enabled=true`, `host`, `port` e `remoteDir` (directory POSIX assoluta).
L'invio avviene a fine passata, sotto lo stesso lock dello split, anche senza nuovi
PDF: ritenta quindi gli OK rimasti da passate precedenti. Viene toccato **solo
out_pdf**. KO e originali archiviati non vengono inviati né cancellati.
I file nella radice arrivano direttamente in `remoteDir`; le sottocartelle vengono
replicate e unite alle eventuali cartelle remote. I file già presenti vengono
**sempre sovrascritti**; quelli presenti solo sul server restano invariati.
Tutti i file regolari presenti in `out_pdf` vengono trasferiti, anche se restano
job incompleti o stati illeggibili in `temp_split`. I link simbolici sono esclusi.

Ogni file viene caricato in un nome temporaneo casuale `.sopdf-*.part`, controllato
per dimensione, poi pubblicato con rinomina atomica che sostituisce il precedente.
Solo dopo il successo si cancella il file locale. Le directory locali vuote vengono
rimosse. Il controllo dimensione non è una verifica crittografica remota; SSH protegge
il trasporto. Non modificare gli output durante l'invio. Una directory non è una
transazione unica: i file riusciti sono rimossi, quelli falliti restano locali.
Directory completamente vuote non vengono replicate. Un arresto può lasciare `.part`
sul server: verificarli manualmente prima di eliminarli.
Se il server non supporta la rinomina atomica, l'invio fallisce senza eliminare
il vecchio file remoto. Nessun fallback distruttivo `remove + rename`.

### Password di test e chiavi in produzione

Per il test, impostare in `.env` (ignorato da Git):

```dotenv
SOPDF_SCP_PASSWORD=password-di-test
```

La variabile d'ambiente del processo ha precedenza su `.env`. In produzione
**rimuovere la password da entrambi**: automaticamente usa `identityFile`, oppure
ssh-agent e chiavi standard. `identityFile` e `knownHostsFile` accettano `~`;
altri percorsi relativi sono riferiti alla cartella del programma.
`user` vuoto usa `User` da `~/.ssh/config`, altrimenti l'utente locale.
Sono supportati `HostName`, `User` e `IdentityFile` della configurazione SSH;
proxy/jump host e altre direttive non sono gestiti. La porta viene sempre dal JSONC.
Una chiave privata cifrata deve essere già caricata nell'agent: nessun prompt.

Le chiavi host sconosciute o cambiate sono **rifiutate**. Prima dell'invio collegarsi
con OpenSSH, verificare l'impronta del server con l'amministratore e registrarla
in `~/.ssh/known_hosts`, oppure fornire un file verificato in `knownHostsFile`.

### File non spostati ed email

Errori di connessione, upload, rinomina o cancellazione locale mantengono i file
locali e producono exit code **1**. Alla passata successiva vengono ritentati.
Se la cancellazione locale fallisce dopo la pubblicazione remota, il retry
sovrascriverà nuovamente lo stesso file remoto.

`transfer.notify.enabled=true` invia una **email separata via Brevo** con l'elenco
completo dei file non spostati e motivi sintetici, senza credenziali. Usa mittente,
API key e timeout della sezione `email`; `notify.to=[]` usa `email.to`.
Questa notifica è indipendente da `email.enabled` e `email.sendOn`.
Lo stato è salvato in `reports/transfer_state.json`: stesso elenco notificato
solo dopo `reminderHours`, nuovo elenco subito, invio email fallito ritentato alla
prossima passata. Servono API key Brevo e destinatari validi anche per il test.
Il normale riepilogo delle lavorazioni resta separato.

## Problemi comuni

| Sintomo | Controllo e intervento |
|---|---|
| Nessun PDF elaborato, exit 0 | Verificare `paths.in_pdf`, estensione e stabilità del file. Nuovi arrivi dopo la scansione aspettano la passata successiva. |
| Pagina KO ma barcode visibile | Leggere il motivo nel report e il dettaglio nel log; provare `main.py` sulla pagina. Verificare template, cliente, nome del campo e regex. |
| Output con nome inatteso o sostituito | Controllare `out_pdf_dir_separation`, barcode duplicati e normalizzazione dei nomi; con modalità piatta non ci sono suffissi protettivi per gli OK. |
| `out_pdf` vuota dopo una lavorazione OK | Controllare gli eventi `TRANSFER` e la destinazione remota: i file inviati sono rimossi localmente. |
| Exit 2 | Verificare che non ci sia un'altra istanza; non cancellare il lock senza controllare processo e host indicati. |
| Exit 3 | Controllare JSONC, tipi, chiavi e separazione delle directory. Correggere prima di rilanciare. |
| SFTP fallisce | Verificare rete, permessi, chiave host verificata e supporto alla rinomina atomica. Non aggirare la verifica dell'host. |
| Email inattesa nonostante `email.enabled=false` | La notifica trasferimenti è separata: controllare anche `transfer.notify.enabled`. |
| Job fermo dopo errore disco o permessi | Ripristinare spazio e accessi, conservare stato e output, poi rilanciare per la ripresa. |

Per una segnalazione conservare codice di uscita, report, estratto log e config
senza segreti. Non condividere `.env`, chiavi private o documenti sensibili.

## Checklist operativa

### Prima della messa in servizio

- [ ] Prova isolata riuscita, con almeno una pagina OK e un caso KO controllato.
- [ ] Barcode, rotazione e qualità degli output verificati visivamente.
- [ ] Scelta esplicita fra sovrascrittura piatta e cartelle separate.
- [ ] Backup di originali, template, configurazioni e DB; ripristino verificato.
- [ ] Permessi minimi sulle cartelle e accesso limitato a log e report.
- [ ] Destinazione SFTP, impronta host e destinatari email verificati.
- [ ] Scheduling con interprete e percorsi espliciti, senza istanze sovrapposte.

### Dopo ogni passata

- [ ] Leggere exit code, conteggi del report ed eventuali errori nel log.
- [ ] Gestire i KO senza cancellare alla cieca job o originali archiviati.
- [ ] Controllare i trasferimenti rimasti locali e gli eventuali retry email.
- [ ] Monitorare spazio in archivio, errori, report e temporanei conservati.

I report non hanno cancellazione automatica. Definire una conservazione adeguata
ai documenti trattati; eseguire pulizie solo a processi fermi e con backup.

## Verifiche

```powershell
python -m unittest discover -s tests -p test_soPDF.py -v
python -m unittest discover -s tests -p test_transfer.py -v
```

Prima dell'uso reale sul QNAP provare un piccolo lotto e verificare leggibilità,
peso, dipendenze native, permessi, hard link e timeout. Impostare inizialmente
`maxWorkers=1`. Non abbassare troppo DPI/qualità senza verifica visiva.

### Prova locale effettuata

Sul campione `docs/PTV/merged.pdf` (4 pagine), con copie isolate del lettore e
del suo DB, DPI 150 e qualità JPEG 60:

| Pagina/barcode | PDF singolo originale (byte) | Output (byte) |
|---|---:|---:|
| S0000830 | 245446 | 180906 |
| S0000831 | 250260 | 183813 |
| S0000855 | 267338 | 187954 |
| S0000854 | 257583 | 182492 |

Totale pagine: 1020627 → 735165 byte, circa **28% in meno**. Tempi osservati
3,72 s con 1 worker, 1,90 s con 2; non sono previsioni delle prestazioni QNAP.
Riletti con successo anche tutti e quattro i barcode nei PDF compressi.
Sul solo percorso template barcode del campione, la rilettura funziona bloccando
gli import di torch, easyocr, transformers e pytesseract. Questo non prova che
quelle librerie siano superflue per template misti o altre modalità del lettore.

Dato storico della prova sopra: 31 test riusciti (19 split, 12 preesistenti barcode).
Non è il conteggio aggiornato della suite né una nuova esecuzione di verifica.
I test barcode esistenti possono scrivere eventi sul DB del progetto; segnalano
anche warning preesistenti relativi a datetime UTC e connessione SQLite aperta.