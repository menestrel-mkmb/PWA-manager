# pwm/catalog

- **@purpose** Suspender de forma reversível o catálogo do firefoxpwa (`config.json`): inativos fora do catálogo, ativos de volta, backup integral e reconstrução de entradas perdidas a partir do DB.

## Constantes

| Nome | Significado |
|---|---|
| `DEFAULT_PROFILE_ID` | ULID do profile `Default` do firefoxpwa: `"00000000000000000000000000"` — nunca removido |
| `BACKUP_SUFFIX` | sufixo do backup integral: `.pwm.bak` |
| `TMP_SUFFIX` | sufixo do arquivo temporário da escrita atômica: `.pwm.tmp` |

## Funções

### `catalog_path() -> Path | None`

- **@purpose** localizar o `config.json` do firefoxpwa.
- **@contract** inputs: —; outputs: path resolvido via `pwm/firefoxpwa.find_config_path()` ou `None` quando indisponível; errors: —; sideEffects: —.

### `backup_path(path: Path | None = None) -> Path | None`

- **@purpose** compor o caminho do backup integral do catálogo.
- **@contract** inputs: path opcional do catálogo (default: `catalog_path()`); outputs: `<config.json>.pwm.bak` ou `None` quando o catálogo é `None`; errors: —; sideEffects: —.

### `load_catalog(path: Path | None = None) -> dict`

- **@purpose** ler o catálogo do firefoxpwa.
- **@contract** inputs: path opcional (default: `catalog_path()`); outputs: dict do JSON completo, ou `{}` quando ausente/ilegível; errors: —; sideEffects: registra `log.warning` em falha de parse/leitura.
- **@constraints** `{}` é tratado como "catálogo indeterminado": quem consome não deve sobrescrever às cegas (ver `apply_catalog`).

### `save_catalog(data: dict, path: Path | None = None) -> Path | None`

- **@purpose** gravar o catálogo com escrita atômica.
- **@contract** inputs: conteúdo do catálogo, path opcional; outputs: path escrito ou `None` quando não há catálogo; errors: `HostStoreBlockedError` (via `external.assert_writable`, ES-4) quando a escrita não está autorizada; sideEffects: arquivo temporário `<config.json>.pwm.tmp` + `replace` atômico; chmod `0o600` no conteúdo.
- **@constraints** serialização com `indent=2`, `ensure_ascii=False` e `\n` final.

### `backup_catalog(path: Path | None = None) -> Path | None`

- **@purpose** garantir a existência do backup integral único do catálogo.
- **@contract** inputs: path opcional do catálogo; outputs: path do backup (criado por `copy2` quando inexistente) ou `None` quando não há catálogo em disco; errors: `HostStoreBlockedError` (ES-4, mesmo diretório do catálogo); sideEffects: cria `<config.json>.pwm.bak` (não sobrescreve backup existente), chmod `0o600`, registra `log.info` na criação.
- **@constraints** backup é byte-a-byte do estado na primeira escrita; ampliação pontual só via `_extend_backup` (dentro de `apply_catalog`).

### `CatalogUnreadableError`

- **@purpose** erro de domínio (`recovery.catalog_unreadable`) quando o catálogo atual ou o `.pwm.bak` está ilegível/não gravável; nada é alterado.

### `validate_catalog_writable() -> None`

- **@purpose** valida leitura estrita do catálogo atual e do `.pwm.bak` (se existir) e permissão de escrita antes de qualquer mutação/cápsula.

### `forget_profile_sites(profile_id: str) -> dict`

- **@purpose** remove um profile ausente do `config.json` e do `.pwm.bak` (sites com `profile == profile_id`, listas `profiles[*].sites` e a entrada do profile quando vazia — nunca o Default), gravando snapshot datado em `data/backups/catalog-forget/` antes de escrever.
- **@contract** rodada sob `profile_ops()`; falha em leitura/escrita aborta sem alterar o DB; retorna `{removed_sites, removed_profile, snapshot}`.

### `restorable_sites(candidate_ids) -> set[str]`

- **@purpose** identificar sites ausentes do catálogo que ainda têm launcher no sistema.
- **@contract** inputs: iterável de app_ids candidatos; outputs: subconjunto cujo `find_desktop` (via `pwm/desktop`) retorna arquivo — sinal de que a saída foi por suspensão do manager (que preserva `.desktop`/`.deskcrypt`) e não por `firefoxpwa site uninstall`; errors: —; sideEffects: —.
- **@constraints** esses sites não são tratados como remoção externa.

### `rebuild_entry(app_id: str) -> tuple[dict, dict] | None`

- **@purpose** reconstruir, a partir do DB, as entradas de site e de profile ausentes do catálogo.
- **@contract** inputs: app_id do site; outputs: tupla `(entrada_site, entrada_profile)` no formato do firefoxpwa, ou `None` quando o site não está no DB ou a `url` não é http/https; errors: —; sideEffects: —.
- **@constraints** `manifest_url` é um data URL `data:application/manifest+json;base64,...` com o manifest mínimo; `document_url` acompanha (requisito do firefoxpwa para data URLs); `profile_id` do DB é o ULID do profile vinculado (fallback: o próprio app_id). Entradas de ícone omitidas quando `icon_url` é vazio.
- **@example**

```python
from pwm.catalog import rebuild_entry
par = rebuild_entry("<app_id>")
if par:
    site_entry, profile_entry = par
```

### `apply_catalog(inactive_sites) -> dict`

- **@purpose** convergir o catálogo do firefoxpwa ao estado do manager: inativos fora, ativos de volta, profiles vazios removidos.
- **@contract** inputs: iterável de app_ids inativos; outputs: dict `{"suspended": [...], "restored": [...], "profiles_removed": [...], "changed": bool}`; errors: —; sideEffects: chamadas a `backup_catalog`/`save_catalog` (chmod 0600, escrita atômica); registro de `log.info` com contagens.
- **@constraints**
  - idempotente: só escreve quando o catálogo derivado difere do atual;
  - toda entrada prestes a sair entra no backup antes da remoção (`_extend_backup`), inclusive sites instalados após o snapshot único do backup;
  - restauração de ativos ausentes: primeiro via backup (entradas suspensas), depois via `rebuild_entry` para sites com launcher (best-effort — falha vira `log.warning`);
  - profiles esvaziados só são removidos se TODAS as suas sites (no backup ou no catálogo atual) estiverem no conjunto inativo; `DEFAULT_PROFILE_ID` jamais é removido;
  - com nada suspenso e backup divergente, o backup é regenerado a partir do catálogo convergido (instalações externas passam a ser cobertas pelo backup);
  - catálogo ausente ou ilegível (`{}`) → retorno sem `changed` e sem escrita.

### `restore_catalog(path: Path | None = None) -> bool`

- **@purpose** devolver o catálogo ao estado capturado no backup integral.
- **@contract** inputs: path opcional do catálogo; outputs: `True` quando o backup foi copiado por cima do atual; `False` sem catálogo ou sem backup; errors: `HostStoreBlockedError` (ES-4); sideEffects: `shutil.copy2(bak, path)` byte-a-byte, `log.info`.
- **@constraints** idempotente: backup existente é reutilizado em todas as chamadas.

### `catalog_drift(expected_inactive) -> list[str]`

- **@purpose** listar app_ids que deveriam estar suspensos mas reapareceram no catálogo.
- **@contract** inputs: iterável de app_ids que devem estar fora do catálogo; outputs: lista ordenada dos presentes em `sites` do catálogo atual; errors: —; sideEffects: —.

### `suspended_sites() -> set[str]`

- **@purpose** identificar app_ids removidos do catálogo pela suspensão do manager.
- **@contract** inputs: —; outputs: diferença `sites(backup) - sites(catálogo atual)`; conjunto vazio sem backup; errors: —; sideEffects: —.
- **@constraints** consumido para distinguir suspensão intencional de remoção externa.
- **@example**

```python
from pwm.catalog import suspended_sites, catalog_drift
suspensos = suspended_sites()
drift = catalog_drift([])  # espera-se vazio: nada deveria estar suspenso
```

## Interações

- Guarda de escrita: `save_catalog`, `backup_catalog` e `restore_catalog` chamam `external.assert_writable` (ES-4, `pwm/external`).
- Localização do catálogo delegada a `pwm/firefoxpwa.find_config_path`.
- Reconstrução consulta o DB (`pwm/db`) e o filesystem de launchers (`pwm/desktop.find_desktop`).
