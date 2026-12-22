# pwm/runtime_sync

- **@purpose** Reconciliar a tabela `sites` com o `config.json` do runtime firefoxpwa (fonte da verdade dos PWAs instalados), registrar remoções externas em histórico recente e permitir dispensar/reinstalar eventos.

## Constantes

| Nome | Valor | Papel |
|---|---|---|
| `EVENTS_KEY` | `"runtime_sync_events"` | chave em `runtime_state`: `{items: [...]}` |
| `EVENTS_LIMIT` | `30` | máximo de eventos mantidos (os mais antigos saem) |

## Funções

### `sync_runtime_sites(config_path: Path | None = None) -> dict`

- **@contract** inputs: caminho opcional do `config.json` (default `firefoxpwa.find_config_path()`); outputs: `{imported, updated, removed, removed_ids, added_ids, total_in_config, changed}` (+ `error` quando ausente/ilegível); errors: nenhum propagado — config ausente/ilegível vira `error`.
- **@constraints**
  - novos PWAs entram em `sites` (`source='imported'`) sem vínculo de persona — a visão "sem persona" é derivada e sempre ativa; evento `added` é registrado;
  - PWAs presentes no DB mas ausentes do runtime saem de `sites`/`persona_sites`/`desktop_files` com evento `removed` (metadados, `profile_id` e `persona_ids` para reinstall); perfis reais, `.lock.aes` e diretórios nunca são apagados aqui;
  - sites suspensos pelo catálogo/em persona inativa (`compute_effective_state().inactive_sites`) ou com launcher restaurável (`catalog.restorable_sites`) são preservados (suspensão intencional);
  - idempotente; `changed=True` republica o config vivo via `merge.publish_config()`; pendências de perfil que ficou sem sites são limpas.

### `load_events() -> list[dict]` / `save_events(items)` / `dismiss_event(event_id) -> dict`

- **@contract** `load_events` devolve os itens persistidos; `dismiss_event` remove apenas o evento (`{"dismissed": id}`; `FileNotFoundError` se ausente) e nunca toca perfil/arquivo selado.

### `reinstall_event(event_id) -> dict`

- **@contract** inputs: id do evento `removed`; outputs: `{status: "reinstalled", app_id, profile_id, personas}`; errors: `FileNotFoundError` (evento ausente/não-removed), `RuntimeError`/`ValueError` de `_run_site_install`.
- **@sideEffects** Executa `firefoxpwa site install` no mesmo `profile_id` do evento, roda `sync_runtime_sites()`, restaura os vínculos de persona ainda existentes, marca `resolved=true` e `reinstalled_app_id`; republica config e marca `reconcile_pending` quando restaurou vínculos.
