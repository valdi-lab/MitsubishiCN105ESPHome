# CLAUDE.md

Integrazione dei climatizzatori e delle pompe di calore Mitsubishi (e dei recuperatori Lossnay) in Home Assistant tramite il connettore seriale **CN105**. Il repository ha due parti indipendenti:

1. **Firmware ESPHome**: un *external component* `cn105`, scritto in C++ con la generazione del codice in Python, in `components/cn105/`. Gira su ESP32 o ESP8266 e parla direttamente con l'unità interna.
2. **Integrazione Home Assistant "Mitsubishi Climate Proxy"**: una *custom integration* in Python, distribuita con HACS, in `custom_components/mitsubishi_climate_proxy/`. Avvolge l'entità `climate` creata da ESPHome e la espone alla card termostato standard di HA. Gestisce il setpoint singolo o doppio, la conversione °F/°C e porta le select delle alette dentro l'entità climate (`swing_mode` e `swing_horizontal_mode`).

Nel repository non c'è una card Lovelace personalizzata. La "card" è la card `thermostat` standard di HA, puntata sull'entità proxy.

## Struttura

```
components/cn105/            componente ESPHome
  climate.py                 schema YAML e to_code (codegen): unico punto in cui le opzioni YAML diventano chiamate C++
  cn105.h / cn105.cpp        classe CN105Climate (climate::Climate + Component + UARTDevice), costruttore, UART, temperatura remota
  componentEntries.cpp       setup(), loop(), avvio della connessione, checkBusTimeout
  climateControls.cpp        control() da HA -> wantedSettings
  hp_readings.cpp            lettura dei frame, dispatch delle risposte, terminateCycle
  hp_writings.cpp            writePacket, sendWantedSettings, run states, temperatura remota, funzioni
  extraComponents.cpp        setter delle entità extra (select alette, sensori, switch, impostazioni hardware)
  protocol_profile.*         interfaccia Cn105ProtocolProfile (strategy) e factory make_protocol_profile
  heatpump_profile.*         profilo pompa di calore (default)
  lossnay_profile.*          profilo Lossnay (`lossnay: true`)
  *_protocol.h, cn105_protocol.h, frame_parser.h, bus_gate.h, connect_handshake.h, localization.h
                             logica pura, solo header, testata con GoogleTest
  request_scheduler.*        ciclo di polling delle richieste INFO
  cn105_types.h              tabelle byte <-> stringa (MODE_MAP, FAN_MAP, VANE_MAP, WIDEVANE_MAP...), struct delle impostazioni
  esphome_compat.h           shim per le API ESPHome che cambiano tra le versioni
custom_components/mitsubishi_climate_proxy/
  climate.py                 MitsubishiHybridClimate (entità proxy)
  config_flow.py             config flow (VERSION = 2) e options flow
  __init__.py                setup e unload delle entry, async_migrate_entry
  strings.json, translations/en.json, icons.json, manifest.json
tests/unit/                  test C++ (GoogleTest, mock ESPHome in mocks/)
tests/proxy/                 test pytest del proxy, contro HA Core reale
examples/                    configurazioni YAML compilate in CI
.github/workflows/build.yaml CI
```

## Architettura del firmware

- **Protocollo**: UART a 2400 baud, 8E1 (`climate.py` forza parità pari e 8 bit). Il frame è `FC <cmd> 01 30 <len> <payload> <checksum>`, con checksum `(0xFC - somma dei byte) & 0xFF`. Il Lossnay usa `0x34` al posto di `0x30`.
  - CONNECT: `0x5A` -> `0x7A`. In installer mode segue `0x5B` -> `0x7B`.
  - SET: `0x41` -> ACK `0x61`.
  - INFO: `0x42` -> `0x62`, con il codice in `data[0]`.
- **Macchina a stati della connessione**: `DriverState` (BOOT, WAIT_WIFI, WAIT_GRACE, CONNECTING, CONNECTED, DISCONNECTED). La connessione parte da `loop()`, non da `setup()`, dopo `connection_bootstrap_delay`, così i primi log OTA non vanno persi.
- **BusGate**: una sola richiesta in attesa di risposta alla volta. Chi scrive deve chiamare `bus_gate_.begin(...)` prima di `writePacket` e scrivere solo se restituisce true. Gli ACK `0x61` non dicono a quale richiesta rispondono: l'abbinamento avviene solo per ordine.
- **RequestScheduler**: a ogni `update_interval` esegue un ciclo di richieste INFO, nell'ordine 0x02 impostazioni, 0x03 temperatura ambiente, 0x06 stato, 0x09 standby/sub-mode, 0x42 opzioni HVAC, 0x04 errori, 0x20/0x22 funzioni. Ogni richiesta ha `canSend`, `onResponse`, soft timeout e intervallo. Tra una risposta e la richiesta successiva c'è una pausa di 10 ms (`RESPONSE_GAP_MS`). A fine ciclo `terminateCycle()` invia la temperatura remota, se ce n'è una in attesa.
- **Comandi da HA**: `control()` aggiorna `wantedSettings` (con un mutex: `std::mutex` su ESP32, emulato su ESP8266). Il `loop()` invia le modifiche dopo `debounce_delay`, solo quando il bus è libero e nessun ciclo è in corso, e pubblica subito lo stato in modo ottimistico.
- **Profili**: `CN105Climate` gestisce trasporto, scheduling e pubblicazione. Il profilo (`HeatPumpProfile` o `LossnayProfile`) codifica e decodifica i payload e decide quali funzioni sono supportate (`ProfileFeature`). Una nuova logica di payload va nel profilo o nei `*_protocol.h`, non in `CN105Climate`.
- **Dual setpoint (HEAT_COOL)**: l'unità memorizza un solo setpoint, quindi la banda low/high è sintetica. HEAT_COOL invia AUTO hardware con setpoint `clamp(temperatura ambiente, low, high)`. Con `supports.restore_setpoints` la banda viene salvata in flash.
- **Fahrenheit**: `fahrenheit_compatibility` (disabled, standard, alt, msz_a24na) applica le tabelle di conversione Mitsubishi di `localization.h` a setpoint, temperatura ambiente e temperatura remota.

## Percorso delle alette (vane), da un capo all'altro

1. YAML: `vertical_vane_select` / `horizontal_vane_select` (ed eventualmente `supports.horizontal_vane_mode` per restringere le opzioni, e `supports.vane_type: split_horizontal`).
2. `climate.py` crea dei `VaneOrientationSelect` con le opzioni vuote. Le opzioni reali arrivano dal C++: `VANE_MAP` (`AUTO ↑↑ ↑ — ↓ ↓↓ SWING`) e `WIDEVANE_MAP` (`←← ← | → →→ ←→ SWING`, più `AIRFLOW CONTROL`).
3. Il `control()` della select chiama `setVaneSetting` / `setWideVaneSetting`, che aggiornano `wantedSettings` come un comando climate.
4. In lettura, il pacchetto 0x02 aggiorna le select. Il byte wideVane (`data[10]`, 0 = unità senza aletta orizzontale) viene decodificato se è presente almeno uno tra il tratto swing `HORIZONTAL`, la `horizontal_vane_select` e la `airflow_control_select`. Lo `swing_mode` climate invece considera l'aletta orizzontale (HORIZONTAL/BOTH) solo se il tratto è presente (`HeatPumpProtocol::swing_mode_from_vanes`).
5. Proxy HA: con `vertical_vane_entity` le posizioni della select diventano gli `swing_modes`. Con `horizontal_vane_entity` diventano gli `swing_horizontal_modes` (HA 2024.12 o successivo). In entrambi i casi la scrittura passa da `select.select_option`.

Le stringhe con le frecce sono un contratto tra i livelli: sono duplicate come fallback in `custom_components/.../climate.py`. Se cambi `VANE_MAP` o `WIDEVANE_MAP`, aggiorna anche lì.

## Climate Proxy (Python)

- È un wrapper sottile: niente codice di rete. Legge lo stato dell'entità sorgente con `async_track_state_change_event` e inoltra i comandi ai servizi `climate.*` e `select.*`.
- **Setpoint**: per le sorgenti con un solo setpoint li inoltra così come sono. Per le sorgenti dual mostra un solo cursore in HEAT, COOL e DRY e due in HEAT_COOL, mascherando `supported_features` in modo dinamico. AUTO viene presentato come HEAT_COOL se la sorgente supporta entrambi (workaround per HomeKit).
- **°F**: dichiara sempre °C. Normalizza i valori in base al sistema di unità di HA (`hass.config.units`), per evitare una doppia conversione.
- **Ventola e passo**: ordina le `fan_modes` per velocità (`FAN_MODE_ORDER`: nel firmware medium è la 2 e middle la 3). Mostra come `diffuse` il `quiet` riletto quando la sorgente elenca solo diffuse: HA non ha traduzione né icona per quiet. Sulle installazioni metriche inoltra il `target_temp_step` della sorgente.
- **Turn-on**: ripristina l'ultima modalità attiva (`restore_last_mode`, salvata in `extra_state_attributes` tramite RestoreEntity) oppure usa `default_turn_on_mode`.
- **Coordinator single-target** (opzionale, disattivato di default): legge e scrive gli helper `input_number.<prefix>_<room>_target` e `input_boolean.<prefix>_<room>_enable` del pacchetto esterno ha-mxz-coordinator, e lancia l'evento `mxz_recompute`. Non scrive mai direttamente sul firmware.
- **Config entry**: `ConfigFlow.VERSION = 2`. Ogni aumento di versione richiede un ramo in `async_migrate_entry` e i relativi test in `tests/proxy/`. La release 2026.11.0 è uscita senza migrazione e ha rotto le entry esistenti.
- Le costanti `CONF_*` e i default sono **duplicati** tra `climate.py` e `config_flow.py`: tienili allineati, insieme a `strings.json` e `translations/en.json`.

## Comandi

Sono i comandi usati dalla CI su Linux (`.github/workflows/build.yaml`). Su Windows vanno eseguiti in WSL: lì sono stati verificati con Ubuntu, g++ 13, `cmake` installato da PyPI e Python 3.14 installato con `uv`.

Test unitari C++. Serve GCC o Clang, perché il target `cn105_scheduler_tests` usa `-include`: su Windows usa MinGW o WSL, non MSVC.
```
cmake -B tests/unit/build -S tests/unit -DCMAKE_BUILD_TYPE=Release
cmake --build tests/unit/build -j
cd tests/unit/build && ctest --output-on-failure --no-tests=error
```

Test del proxy (Home Assistant 2026.11.0, Python 3.14 in CI). `conftest.py` crea un symlink verso `custom_components`: su Windows servono la modalità sviluppatore o i permessi di amministratore.
```
pip install -r tests/proxy/requirements.txt
pytest tests/proxy -q
```

Compilazione del firmware. Gli esempi puntano al componente locale `../../components` e richiedono un `secrets.yaml` nella cartella dell'esempio. La CI lo genera con valori casuali.
```
esphome compile examples/root-configs/esp32-test.yaml
```

## Convenzioni e trappole

- **Versioni ESPHome**: è supportata la 2025.7 o successiva. Le differenze di API si gestiscono con `esphome_compat.h`, con `ESPHOME_VERSION_CODE` nel C++ e con `_esphome_version_tuple()` / `_HAS_CLIMATE_FEATURE_FLAGS` in `climate.py`. La CI compila solo l'immagine `stable`, quindi i rami per le versioni vecchie non vengono mai compilati: controllali a mano.
- **Test**: la logica nuova va scritta come funzione pura in un `*_protocol.h` (o in un altro header senza dipendenze da ESPHome) e testata in `tests/unit/`. Ogni nuovo `test_*.cpp` va aggiunto a `tests/unit/CMakeLists.txt`. `CN105Climate`, `cycleManagement` e le select non hanno test.
- **Il `loop()` non deve mai bloccarsi**: la lettura dell'UART avviene byte per byte nel loop, e le attese si fanno con `set_timeout` / `set_interval`.
- **Codegen**: `climate.py` usa lo stile legacy `@coroutine` / `yield` e `cg.RawExpression` costruite con stringhe. Le etichette (opzioni delle alette, impostazioni hardware) finiscono in un letterale C++ senza escape.
- **Commenti e log**: il codice mescola inglese e francese. I commenti nuovi vanno scritti in inglese.
- **Commit**: nel fork si usa la skill `commit-message`, con una sezione per ogni parte toccata (`CN105:`, `Climate Proxy:`, `Test:`, `Docs:`) seguita da punti elenco brevi in italiano. Il repository upstream usa invece i Conventional Commits con il numero della PR o della issue, per esempio `fix(remote-temp): ... (#783)`: usali per le PR verso upstream.
- **Versione del proxy**: `manifest.json` usa `AAAA.M.N`. HACS considera ogni release GitHub un aggiornamento dell'integrazione.
- **Documentazione**: il `README.md` è la documentazione utente del firmware, `custom_components/.../README.md` quella del proxy. La tabella "Comparison with ESPHome Native" del README è in parte obsoleta: dice che non ci sono test unitari e cita booleani sparsi e un parsing inline, mentre oggi ci sono `tests/unit`, la macchina a stati `DriverState` e `FrameParser`.
- **Remote**: `origin` è il fork dell'utente, nella sua organizzazione `valdi-lab` (`valdi-lab/MitsubishiCN105ESPHome`, prima era `Valdi1111/MitsubishiCN105ESPHome`). `upstream` è il repository originale (`MitsubishiCN105ESPHome/MitsubishiCN105ESPHome`). Non fare push senza una richiesta esplicita, e mai su `upstream`.
