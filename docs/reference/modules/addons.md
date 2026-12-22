# pwm/addons

- **@purpose** Storage de add-ons do Gecko (subconjunto criado para o uBlock): decodificação/encodificação do structured clone do SpiderMonkey, leitura/escrita do store IndexedDB, backups raw, import com re-verificação e rollback, seed de instalação e estados por perfil × addon.

## Formato do store e envelope

Formato confirmado por engenharia reversa + `StructuredClone.cpp`:

- `object_data.key` = bytes da chave +1 (obfuscação da Gecko); leitura −1.
- `object_data.data` = stream Snappy (varint inicial = tamanho original) do structured clone do SpiderMonkey.
- Clone = par HEADER (`data=3`) + pares do valor, em pares de 8 bytes (u64 LE: `data` u32 + `tag` u32; double escrito como 8 bytes crus).
- String latin1: par STRING com `data = len | 0x80000000` e chars latin1; string two-byte: `data = len` (em code units) e chars UTF-16LE.
- `data` INTEGER 4294967296 = blob externo em `idb/.files/` (cache do addon) — pulado no export e no import.

Subconjunto de valores decodificado/encodado: `string`, `number`, `bool`, `null`, `array`, `object` e `Date` (Date ⇔ `{"$date": "<ISO 8601 UTC>"}` no envelope). Strings são re-encodadas como latin1 quando possível — canonicamente equivalentes (a escolha latin1/two-byte é interna do SM e invisível ao addon). Import sempre com backup raw anterior, escrita, re-verificação e rollback automático em divergência.

## Constantes

### `FORMAT` / `FORMAT_VERSION`

- **@purpose** Identidade do envelope (`"pwm-addon-storage"` / v2); `LEGACY_FORMAT_VERSIONS = (1,)` continua aceito; `_validate_envelope` rejeita versões desconhecidas — mesmo contrato em `export_addon` e `import_addon`. O v2 separa as áreas `keys` (`storage.local`) e `sync_keys` (`storage.sync`, lido de `storage-sync-v2.sqlite`) e marca `skipped` (`cache-blob`, `unsupported-clone`, `sync-unreadable`).

### `STORE_NAME`

- **@purpose** Nome do object store procurado em todo `idb/*.sqlite` do perfil: `"storage-local-data"`.

### `CACHE_PREFIXES`

- **@purpose** Prefixos de chave considerados cache (`("/cache/", "/filters/")`): inline ou blob externo — o addon rebaixa/recompila esses dados, então não vão para o envelope (v2 inclui `storage-sync-v2.sqlite`, linha JSON, além de `storage.local`).

### `HISTORY_LIMIT`

- **@purpose** Limite de entradas no histórico de estados por perfil × addon (`20`) — `record_state` trunca o histórico a esse tamanho.

### `CACHE_REASON` / `DATE_KEY` / `UUIDS_PREF` / `GECKO_DB_NAME` / `XPI_CACHE_NAME`

- **@purpose** Literais de contrato do módulo: motivo de skip de cache (`"cache-blob"`), chave do wrapper de Date no envelope (`"$date"`), pref de mapeamento de UUIDs (`"extensions.webextensions.uuids"`), nome de arquivo fixo do DB de store da Gecko (`"3647222921wleabcEoxlt-eengsairo.sqlite"` — derivado do nome do db, não da origin) e nome do subdiretório de cache de XPI no data dir (`"addon-xpi"`).

### `AddonError(ValueError)`

- **@purpose** Envelope/store/perfil inválido mesmo espelho de `ScriptError` (400 na API); todo erro de export/import/verify/rollback/seed/instalação converge para esse tipo.
- **@constraints** Instâncias levantadas por `import_addon` em falha de escrita/verificação carregam `backup_ts` (timestamp do backup raw) para a UI oferecer rollback.

## Codec structured clone

### `decode_value(d: bytes, pos: int, depth: int = 0) -> tuple[Any, int]`

- **@purpose** Lê UM valor do subconjunto a partir de `pos`; retorna `(valor, nova_pos)`.
- **@contract** outputs: valor em `None | bool | int | str | float | list | dict`; Date vira `{"$date": "<ISO>"}`; errors: `_SCError` interna (par truncado, undefined, tag fora do subconjunto, profundidade > 64, array com contagem divergente, string inválida).
- **@constraints** Chaves de objeto suportam índice int32 ou string; strings com bit `useBuffer` rejeitadas (só existem em clone in-memory).

### `decode_clone(raw: bytes) -> Any`

- **@purpose** Converte um clone SM completo em valor Python.
- **@contract** inputs: bytes do clone com par HEADER inicial; outputs: valor do subconjunto; errors: `_SCError` — clone sem header ou bytes restantes após o valor.

### `snappy_decompress(blob: bytes) -> bytes`

- **@purpose** Descomprime stream Snappy raw-format (o mesmo que o Gecko usa para `object_data.data`).
- **@contract** outputs: bytes originais; errors: `_SCError` — literal truncado, offset de cópia negativo, tamanho final diferente do cabeçalho.

### `snappy_compress(raw: bytes) -> bytes`

- **@purpose** Compressão literal-only: stream Snappy válido, sem dependências externas.
- **@contract** outputs: bytes comprimidos de forma não-ótima mas válida.
- **@constraints** Byte-identidade com o RawCompress do libsnappy não é necessária — a verificação do import é por re-leitura canônica, não por bytes.

## Canônico

### `canonical(value: Any) -> Any`

- **@purpose** Forma canônica para comparação: transforma Date (`{"$date": ...}`) em `float` de ms epoch e recorre em listas/dicts.
- **@contract** outputs: valor normalizado para igualdade canônica (é a comparação usada no import/verify, não byte-identidade).

### `obfuscate(key: str) -> bytes`

- **@purpose** Chave real → bytes da coluna `key` (+1 por byte).

### `deobfuscate(key: bytes) -> str`

- **@purpose** Coluna `key` → chave real (−1 por byte).

## Store da Gecko

### `resolve_store(profile_dir: Path, addon_id: str) -> tuple[Path, int]`

- **@purpose** Acha o DB e o `store_id` do `storage-local-data` do addon num perfil.
- **@contract** inputs: diretório do perfil real e id do add-on; outputs: `(caminho do .sqlite, id do object_store)`; errors: `AddonError` — addon sem UUID em `prefs.js` (não instalado), sem `idb/` em `storage/default/`, ou store nomeado não encontrado.
- **@constraints** Lê `prefs.js` (`extensions.webextensions.uuids`) e varre `storage/default/moz-extension+++<uuid>*`; o diretório com sufixo `^userContextId=4294967295` tem precedência; DBs ilegíveis são pulados com log.

### `read_records(db_path: Path, store_id: int) -> Iterator[tuple[str, Any, str | None]]`

- **@purpose** Lê e decodifica os registros do store em conexão read-only.
- **@contract** outputs: tuplas `(key, value, file_ids)` por registro ordenado por `key` — chave sempre deobfuscada; valor decodificado do subconjunto, ou o sentinela interno de registro-externo quando `data` é INTEGER ou `file_ids` não vazio (cache do addon); `file_ids` cru quando presente; errors: `AddonError` — clone ilegível em alguma chave (motivo inclui a chave: export failed-listing).
- **@sideEffects** Abre conexão read-only por instanciação do generator; consumida iteração a iteração.

## Backup / restore (A1)

### `backup_store(profile_id: str, addon_id: str, profile_dir: Path, dirs: list[Path], envelope: dict) -> Path`

- **@purpose** Cópia byte a byte dos diretórios do store + `manifest.json` com hash de cada arquivo.
- **@contract** inputs: ids, diretório do perfil, diretórios de storage a copiar e envelope corrente; outputs: diretório do backup `.../<ts>/` criado sob `BACKUP_DIR/addon-store/<profile>/<addon>/`; errors: erros de filesystem propagam.
- **@sideEffects** Cria árvores espelhadas com caminhos relativos ao perfil e grava `manifest.json` amarrando backup ↔ import pelo hash canônico do envelope. Mantém os últimos `ADDON_BACKUP_KEEP` (5) por perfil × addon; grupos mais antigos (`<ts>/` e `<ts>.tar.aes`) são removidos juntos.
- **@constraints** Timestamp UTC tem resolução de 1 s; colisão de diretório recebe sufixo `-N` (duas ações no mesmo segundo não colidem).

### `restore_backup(backup_dir: Path, profile_dir: Path, verify_hash: bool = True) -> int`

- **@purpose** Restaura bytes crus do backup no perfil.
- **@contract** inputs: diretório com `manifest.json` e destino; outputs: número de arquivos restaurados; errors: `AddonError` — manifest ausente ou hash divergente (verificação ocorre antes de tocar no destino).
- **@sideEffects** Sobrescreve arquivos do destino e remove arquivos do destino que o backup não conhece (ex. `-wal`/`-shm` de sessões posteriores) para restauração byte-exata.
- **@constraints** Sem o parâmetro `verify_hash` em `False`, o manifesto é confiado sem verificação de hash.

## Estado por perfil × addon (A5)

Arquivo único: `DATA_DIR/addon-state.json`, mapa por chave `<profile_id>|<addon_id>` com `state`, `reason` opcional, `updated_at` e `history` truncado a `HISTORY_LIMIT`. Estados observados no código: `never`, `awaiting`, `installed`, `exported`, `exported (partial)`, `verified`, `failed`, `cancelled`, `rolled-back`.

### `load_states() -> dict`

- **@purpose** Lê o arquivo de estados; arquivo ausente ou inválido devolve a estrutura vazia `{"version": 1, "entries": {}}` — nunca levanta.
- **@contract** outputs: dicionário `{"version", "entries"}`.
- **@sideEffects** Log de warning quando o JSON existe mas está inválido.

### `save_states(data: dict) -> None`

- **@purpose** Grava o arquivo de estados atomicamente (tempfile + `os.replace`, mode `0o600`).
- **@sideEffects** Cria o diretório pai com mode `0o700`.

### `record_state(profile_id: str, addon_id: str, state: str, reason: str | None = None, **extra: Any) -> dict`

- **@purpose** Registra transição de estado para (perfil, addon), truncando o histórico a `HISTORY_LIMIT`.
- **@contract** inputs: estado (string livre, os valores observados estão listados acima); `reason` textual opcional — ausente remove qualquer `reason` anterior; `**extra` são campos mesclados no entry; outputs: o entry gravado.
- **@sideEffects** Leitura + escrita de `addon-state.json` e log de info.

### `get_state(profile_id: str, addon_id: str) -> dict | None`

- **@purpose** Entry atual de (perfil, addon); `None` quando nunca registrado.

### `status_rows() -> list[dict]`

- **@purpose** Linhas para `pwm addon status`, ordenadas por `(profile, addon)`.

## Export (A2)

### `guard_profile(profile_id: str) -> Path`

- **@purpose** Garante perfil real utilizável antes de qualquer operação.
- **@contract** inputs: `profile_id`, `require_closed=True` (default); outputs: diretório do perfil; errors: `AddonError` — perfil ausente/criptografado, ou perfil em uso quando `require_closed=True`.
- **@constraints** Escrita direta no perfil (captura/injeção/rollback/seed) exige PWA fechado (`require_closed=True`); instalação por diálogo/policy usa `require_closed=False` e aceita PWA aberto. Perfil criptografado/selado tem detecção pela existência do `.lock.aes` irmão.

### `export_addon(addon_id: str, profile_id: str | None = None) -> dict`

- **@purpose** Lê o store do addon e monta o envelope.
- **@contract** inputs: id do addon; sem `profile_id`, a lookup localiza perfis com o addon — se em mais de um perfil, erro pede perfil explícito; outputs: envelope `{"format", "version": 2, "addon_id", "addon_name", "source_profile", "captured_at", "keys": {...}, "sync_keys": {...}, "skipped": [{"key", "reason"}]}`; errors: `AddonError` — addon não encontrado, múltiplos perfis, perfil indisponível, store ausente, clone ilegível.
- **@sideEffects** Persiste o envelope (`persist_envelope`) e registra o estado (`exported` ou `exported (partial)`).
- **@constraints** Chaves com prefixo `CACHE_PREFIXES` ou blob externo vão para `skipped` com `reason=CACHE_REASON` (`"cache-blob"`); clones fora do subconjunto viram `unsupported-clone`; `storage-sync-v2.sqlite` ilegível vira `sync-unreadable` — nenhum dos três entra nas áreas do envelope.
- **@example**

```python
envelope = export_addon("uBlock0@raymondhill.net")           # autodetecta perfil
envelope = export_addon(aid, profile_id="01ABC...")          # perfil explícito
```

## Envelope persistido (A3/D-1)

### `persist_envelope(envelope: dict) -> Path`

- **@purpose** Grava o último envelope capturado por addon em `DATA_DIR/addon-envelopes/<addon>.json`.
- **@contract** inputs: envelope com `addon_id`; outputs: caminho gravado.
- **@sideEffects** Escrita atômica (tempfile + `os.replace`); mode `0o600`; diretório criado com `0o700`.
- **@constraints** Serve ao `verify` sem arquivo explícito e ao bundle rescue.

### `resolve_persisted_envelope(addon_id: str) -> Path | None`

- **@purpose** Caminho do último envelope persistido; `None` quando não existe.

## Import (A3)

### `import_addon(envelope: Any, profile_id: str, envelope_path: str | None = None) -> dict`

- **@purpose** Fluxo completo: validação de TODAS as chaves antes de qualquer backup/escrita; backup raw (`backup_store`), escrita upsert, re-verificação canônica e rollback automático em divergência.
- **@contract** inputs: envelope (objeto ou JSON), perfil alvo, caminho do envelope para registro; outputs: entry de estado `verified` com `envelope_path`, `backup`, `written`, `kept`; errors: `AddonError` — envelope inválido, re-verificação falhou em chaves divergentes (motivo pede rollback), valor fora do subconjunto, escrita no store falhou.
- **@sideEffects** Sempre grava backup raw e atualiza `addon-state.json`.
- **@constraints** Chave canonicamente igual fica intocada (bytes preservados — contam como `kept`, não como escrita); header do clone existente é reusado quando a chave já existe com clone legível; divergência na re-leitura restaura o backup automaticamente e marca `failed` no estado.
- **@example**

```python
entry = import_addon(envelope, profile_id="01ABC...")
```

## Verify / rollback

### `verify_addon(profile_id: str, addon_id: str, envelope_path: str | None = None) -> dict`

- **@purpose** Re-leitura do store e comparação canônica contra o envelope.
- **@contract** inputs: perfil, addon e caminho de envelope — a ordem de resolução é: argumento explícito, depois `envelope_path` do estado, depois o último envelope persistido; outputs: `{"state": "verified", "keys": <n>}`; errors: `AddonError` — envelope ilegível/ausente, addon_id divergente do envelope, ou chaves divergentes (motivo pede `pwm addon rollback`).
- **@sideEffects** Registra estado `verified` em sucesso ou `failed` em divergência.
- **@constraints** Compara por forma canônica (Date ⇔ ms), não por bytes.

### `rollback_addon(profile_id: str, addon_id: str, to: str | None = None) -> dict`

- **@purpose** Restaura o backup raw (bytes) do addon no perfil.
- **@contract** inputs: com `to`, escolhe o backup por timestamp exato; sem, escolhe o mais recente listado; outputs: entry de estado `rolled-back` com `backup` e `restored_files`.
- **@sideEffects** Sob `profile_ops()`, sobrescreve o store e remove resquícios (via `restore_backup`).
- **@constraints** Exige perfil real/fechado e diretório de backups já existente para (perfil, addon).

## Seed de instalação (D6)

### `installed_uuid(profile_id: str, addon_id: str) -> str | None`

- **@purpose** UUID do addon no `prefs.js` do perfil (prova em disco da instalação); `None` quando perfil ausente ou addon não registrado.

### `seed_install(profile_id: str, addon_id: str) -> dict`

- **@purpose** Semeia a instalação do addon num perfil fechado: store IDB vazio da Gecko + registro de origins no `storage.sqlite` + XPI do template + merge do UUID no `prefs.js`.
- **@contract** inputs: perfil fechado (não em uso) e addon; outputs: entry de estado `installed` com marker `seeded` `{uuid, xpi_copied, created_extensions_dir, created_prefs, prefs_snapshot, prev_entry}`; errors: `AddonError` — addon já instalado, perfil indisponível, ou falha no seed.
- **@sideEffects** Cria diretórios `storage/default/moz-extension+++<uuid>` (plain + particionado `^userContextId=4294967295`), DB do store com schema real da Gecko (`user_version=416`, WAL, auto_vacuum incremental, uma linha `object_store` `storage-local-data`, sem chaves), repositório de origins (quando necessário) e copia XPI.
- **@constraints** Ordem fixa: store → origins → XPI → pref (ponto sem volta); falha ANTES do pref remove tudo o que foi criado até ali (`_cleanup_seed`); sem template e sem XPI em nenhum perfil conhecido o seed continua (a política AMO/policy instala na abertura), com `xpi_copied=False`.

### `uninstall_seed(profile_id: str, addon_id: str) -> dict`

- **@purpose** Desfaz o `seed_install`: rollback de grupo 2.
- **@contract** inputs: perfil e addon — exige o marker `seeded` no estado; outputs: `{"profile_id", "state"}` (o estado pré-seed, ou `"never"` quando não havia entry); errors: `AddonError` — instalação não foi feita por este gerenciador (não desinstala o que o usuário instalou manualmente), perfil indisponível.
- **@sideEffects** Remove diretórios de storage do uuid, desregistra origins do `storage.sqlite`, restaura o pref (byte a byte do snapshot quando o arquivo está intocado; merge reverso quando o Firefox reescreveu; remove a linha quando o mapa zerar), remove XPI e restaura a entrada de estado ao `prev_entry`.
- **@constraints** Nunca desinstala instalação manual: a guarda é o marker `seeded`, não a presença de uuid.

## Instalação (D14)

### `resolve_xpi_source(addon_id: str) -> Path`

- **@purpose** Fonte honesta do XPI: template do firefoxpwa → extensão de qualquer perfil conhecido.
- **@contract** outputs: caminho do `.xpi` existente; errors: `AddonError` — nada encontrado (nada de promessa falsa).

### `ensure_xpi_cache(addon_id: str) -> Path`

- **@purpose** Copia o XPI resolvido para o cache durável do data dir (`DATA_DIR/addon-xpi/`), usado por `file://` (modo diálogo) e pela rota `/api/addons/xpi/` (modo silencioso).
- **@contract** outputs: caminho do XPI em cache; errors: `AddonError` — XPI indisponível ou falha no filesystem.

### `launch_dialog_install(profile_id: str, addon_id: str) -> dict`

- **@purpose** Modo padrão: copia o XPI para o cache e lança o PWA na URL do XPI — o Gecko mostra o diálogo "Adicionar X?" e a instalação é REAL (extensions.json, prefs e store criados pelo próprio Firefox).
- **@contract** inputs: perfil e addon ainda não instalados; outputs: `{"profile_id", "site_id", "url", "via"}` com `via` em `launch+start-url | start-url | launch`; errors: `AddonError` — addon já instalado, XPI indisponível, perfil sem site no catálogo, ou impossibilidade de trocar start_url e abrir o PWA.
- **@sideEffects** Registra pendente em `DATA_DIR/addon-install.json` `{addon_id: {profile_id: {site_id, original_start_url, via, ts}}}` e estado `awaiting`; troca `start_url` do site via `firefoxpwa site update`.
- **@constraints** A troca de `start_url` é reserva manual: se a janela não abrir, o usuário abre o PWA pelo atalho e o diálogo aparece; `launch_dialog_install` lança via `systemd-run` transitória (fora da cgroup do serviço) com fallback Popen direto (exige DISPLAY/WAYLAND_DISPLAY).

### `install_silent(addon_id: str, targets: list[str]) -> dict`

- **@purpose** Modo silencioso: registra entrada temporária na policy `ExtensionSettings` (`runtime/distribution/policies.json`) — cada perfil alvo instala o add-on ao abrir, com o XPI servido por URL local `http://127.0.0.1:<PWM_PORT>/api/addons/xpi/<addon>`.
- **@contract** inputs: addon e lista de perfis (não-vazia); outputs: `{"policy", "targets", "install_url"}`; errors: `AddonError` — alvos vazios, perfil indisponível, XPI indisponível.
- **@sideEffects** Escreve a policy (via `policy.add_extension_setting`), atualiza `addon-install.json` (fila por addon) e registra estado `awaiting` por perfil; perfis já instalados são ignorados sem registrar pendente.
- **@constraints** Entrada da policy é temporária: removida quando todos os alvos forem detectados instalados.

### `install_status(addon_id: str) -> dict`

- **@purpose** Detecção dos pendentes de install (diálogo × silencioso) e conclusão/cancelamento automático.
- **@contract** outputs: `{"dialog": [{profile_id, installed, in_use}], "silent": [{profile_id, installed, in_use}], "policy_removed": bool, "policy_active": bool, "pending": {"dialog": {...}, "silent": [...]}}`.
- **@sideEffects** Diálogo: install detectado ⇒ estado `installed`, restauro de `start_url` quando aplicável e remoção do pendente; PWA aberto sem confirmação marca `seen_open`; PWA aberto e fechado SEM instalar ⇒ estado `cancelled`, restauro de `start_url` e remoção do pendente (fila não fica presa em timeout). Silencioso: install detectado ⇒ estado `installed` e remoção do alvo; fila vazia ⇒ remove a entrada da policy.
- **@constraints** Instalação é provada por UUID em `prefs.js` (não por heurística).

### `remove_policy_entry(addon_id: str) -> dict`

- **@purpose** Remove SÓ a entrada gerenciada da policy — pedido explícito de "remover policy AMO" sem desinstalar.
- **@contract** outputs: `{"policy_removed": bool, "cancelled": [perfil], "done": [perfil]}`.
- **@sideEffects** Remove `ExtensionSettings[id]` criado por este gerenciador (terceiros como uBlock ficam intactos), cancela pendentes silenciosos ainda não instalados (estado `cancelled`, motivo honesto) e marca `installed` os já instalados.
- **@constraints** Remover policy ≠ desinstalar: add-ons já instalados permanecem instalados.

### `install_cancel(profile_id: str, addon_id: str) -> dict`

- **@purpose** Cancela pendentes: pendente de diálogo de um perfil OU todos os pendentes silenciosos (quando `profile_id` vazio).
- **@contract** outputs: `{"cancelled": [perfil], "done": [perfil]}`.
- **@sideEffects** Diálogo: cancelado ⇒ estado `cancelled` (com restauro de `start_url` se aplicável); já instalado ⇒ estado `installed`. Silencioso: remove alvo(s) da fila, marca `cancelled`/`installed` por perfil e remove a entrada da policy quando a fila zerar.
- **@constraints** Cancelamento nunca desinstala: perfis já instalados continuam instalados (remoção real é do Gecko — about:addons).

## Overview

### `addons_installed(profile_dir: Path) -> dict[str, str]`

- **@purpose** Todos os add-ons com UUID no `prefs.js` deste perfil (presença-lite).
- **@contract** outputs: mapa `addon_id → uuid`; dicionário vazio quando `prefs.js` ausente ou sem o pref.

### `addon_storageless(addon_id: str) -> bool | None`

- **@purpose** Verdadeiramente sem storage: o XPI não usa nem pode usar API de armazenamento.
- **@contract** inputs: addon com XPI em cache (assina por mtime); outputs: `True` — sem config a capturar; `False` — referência a API (`browser.storage`, `chrome.storage`, indexedDB, localStorage, sessionStorage) encontrada em `.js`/`.json` do XPI; `None` — impossível decidir (XPI ausente/ilegível/corrompido).
- **@sideEffects** Cache em memória assinado por mtime do XPI (reavaliado só quando o arquivo muda).
- **@constraints** Ignora `META-INF/` (assinatura, não código); falso positivo (referência em content script) só deixa de rotular — seguro.

### `backup_list(profile_id: str, addon_id: str) -> list[str]`

- **@purpose** Timestamps de backups raw disponíveis para (perfil, addon), ordenados.
- **@contract** outputs: lista de nomes de diretório; lista vazia quando não há backups.

### `overview() -> dict`

- **@purpose** Payload de `GET /api/addons`: presença-lite (A6) com estado e backups por perfil × addon.
- **@contract** outputs: `{"items": [{addon_id, addon_name, storageless, profiles: [{profile_id, site_name, installed, has_store, archived, in_use, state, reason, updated_at, backups}]}]}` — items ordenados por nome exibido (A→Z, case-insensitive); perfis de site ordenados por `site_name`, perfis sem site ao fim; estado `"never"` quando sem entry.
- **@constraints** `has_store` exige perfil não-arquivado E `idb/*.sqlite` presente no diretório de storage; perfis ausentes no disco entram como `installed=False` (criptografado/backup pendente); backups só são listados para perfis não-arquivados.
