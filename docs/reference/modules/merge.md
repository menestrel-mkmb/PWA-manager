# pwm/merge

- **@purpose** Gerar a configuração completa de personas/sites a partir do DB e publicá-la no snapshot de rescue e no config vivo consumido pelo sync.

## Constantes

| Nome | Significado |
|---|---|
| `INSTALL_MODE_KEY` | chave em `runtime_state` (`pwm/db`) que ativa o modo instalação: `"install_mode"` |

## Funções

### `generate_config() -> dict[str, Any]`

- **@purpose** derivar o dict de config completo do DB.
- **@contract** inputs: —; outputs: dict `{"personas": {id: {"name", "sites": {app_id: {"name", "url", "icon"}}}}, "sites": {}}` com chaves ordenadas alfabeticamente em todos os níveis; errors: —; sideEffects: — (somente leitura; a escrita é do caller).
- **@constraints**
  - com o modo instalação ativo (`runtime_state[INSTALL_MODE_KEY].enabled`), TODAS as personas entram no resultado, ignorando o flag `enabled` do DB;
  - dedup determinístico de site: duplicado fica na persona de menor `sort_order` (empate por `name`);
  - sem personas → `{"personas": {}, "sites": {}}`;
  - ordenação recursiva garantida por `json.dumps(sort_keys=True)` + reparse — diffs manuais sempre possíveis.

### `write_config(output_path: Path, backup_path: Path | None = None) -> Path | None`

- **@purpose** escrever a config gerada em disco com backup do estado anterior válido.
- **@contract** inputs: caminho de saída, caminho opcional de backup; outputs: —; errors: —; sideEffects: backup por `shutil.copy2` (o original permanece até o `replace` atômico concluir) apenas quando o arquivo anterior existe e parseia como JSON (arquivo corrompido não é copiado para backup); escrita atômica via `<output>.json.tmp` + replace; `log.info` com contagem de personas.
- **@constraints** conteúdo = saída de `generate_config()` serializada com `indent=2`, `ensure_ascii=False` + `\n`.

### `publish_config(live_path: Path | None = None) -> Path`

- **@purpose** gerar a config do DB e publicá-la nos dois destinos.
- **@contract** inputs: path opcional do config vivo (default: `pwm/config.LIVE_CONFIG_PATH`); outputs: path do snapshot `data/config.complete.json` escrito; errors: `HostStoreBlockedError` (via `external.assert_writable`, ES-6) quando a publicação no config vivo não está autorizada; sideEffects: escrita do snapshot `data/config.complete.json` (com backup `data/config.last_valid.json`), `mkdir -p` do diretório do config vivo, `shutil.copy2` do snapshot para o config vivo, `log.info`.
- **@constraints** toda mutação de persona deve passar por este ponto: config vivo e snapshot nunca divergem do DB.
- **@example**

```python
from pwm.merge import publish_config
publish_config()  # grava data/config.complete.json + config vivo
```

## Interações

- Guarda de escrita: `publish_config` chama `external.assert_writable` somente sobre o config vivo (ES-6, `pwm/external`).
- Estado: `get_runtime_state` e `get_connection` do `pwm/db`.
- Consumo: `pwm/recovery` verifica o config vivo; `pwm/sync` o valida por comparação.
