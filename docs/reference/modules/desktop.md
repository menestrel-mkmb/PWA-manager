# pwm/desktop

- **@purpose** Gerenciar a visibilidade dos launchers `.desktop`/`.deskcrypt` no menu do DE, detectar drift filesystem × DB e reaplicar o estado desejado.

## Constantes

| Nome | Significado |
|---|---|
| `APPS_DIR` | diretório de launchers, resolvido por `pwm/external.apps_dir()` (ES-5); constante de módulo para redirecionamento em testes |
| `DESKTOP_PREFIX` | prefixo `FFPWA-` usado pelo firefoxpwa nos nomes de launcher |
| `SUFFIX_VISIBLE` | sufixo de launcher visível: `.desktop` |
| `SUFFIX_HIDDEN` | sufixo de launcher oculto: `.deskcrypt` |

## Enum

### `class DesktopEnv(str, Enum)`

Variantes: `KDE` (`"kde"`), `GNOME` (`"gnome"`), `CINNAMON` (`"cinnamon"`), `UNKNOWN` (`"unknown"`).

## Funções

### `detect_de() -> DesktopEnv`

- **@purpose** identificar o ambiente desktop corrente.
- **@contract** inputs: —; outputs: variante conforme `XDG_CURRENT_DESKTOP` (match de substring, case-insensitive: `kde` → KDE, `gnome` → GNOME, `cinnamon` → CINNAMON); `UNKNOWN` quando nada casa ou a env está vazia; errors: —; sideEffects: —.
- **@constraints** memoizado (`lru_cache`): o resultado da primeira chamada vale para o processo.

### `find_desktop(app_id: str) -> Path | None`

- **@purpose** localizar o launcher atual de um site.
- **@contract** inputs: app_id; outputs: primeiro caminho existente entre `FFPWA-<id>.desktop`, `FFPWA-<id>.deskcrypt`, `<id>.desktop`, `<id>.deskcrypt` sob `APPS_DIR`; `None` quando nenhum existe; errors: —; sideEffects: —.

### `desktop_path(app_id: str, hidden: bool) -> Path`

- **@purpose** compor o caminho canônico desejado do launcher.
- **@contract** inputs: app_id, estado de visibilidade; outputs: `APPS_DIR / "FFPWA-<id>.desktop"` ou `APPS_DIR / "FFPWA-<id>.deskcrypt"`; errors: —; sideEffects: —.
- **@constraints** sempre com prefixo `FFPWA-` (não reflete nomes com fallback `DEs customizados` que `find_desktop` aceita).

### `toggle_visibility(app_id: str, hide: bool) -> Path`

- **@purpose** alternar o launcher entre `.desktop` e `.deskcrypt` e registrar o estado no DB.
- **@contract** inputs: app_id, estado desejado (`hide=True` → ocultar); outputs: path do arquivo após a operação; errors: `FileNotFoundError` quando nenhum arquivo do app existe; `HostStoreBlockedError` (via `external.assert_writable`, ES-5) sem autorização de escrita; sideEffects: rename atômico (`Path.replace`), chmod `0o600` no arquivo ocultado, upsert idempotente na tabela `desktop_files` (`original_name`, `is_hidden`, `updated_at`), execução best-effort de `update-desktop-database` sobre `APPS_DIR` (timeout 5s, falhas ignoradas).
- **@constraints** idempotente: arquivo já no estado desejado é retornado sem rename nem escrita no DB. O launcher oculto permanece no diretório, apenas restrito ao dono.
- **@example**

```python
from pwm.desktop import toggle_visibility
toggle_visibility("<app_id>", hide=True)   # some do menu, arquivo vira .deskcrypt
toggle_visibility("<app_id>", hide=False)  # volta ao menu
```

### `detect_visibility_drift() -> list[str]`

- **@purpose** listar sites cujo estado de visibilidade no DB diverge do filesystem.
- **@contract** inputs: —; outputs: lista ordenada de app_ids onde o sufixo atual do arquivo diverge de `desktop_files.is_hidden`; errors: —; sideEffects: — (read-only).
- **@constraints** arquivos sumidos não contam como drift (não são recuperáveis por reapply); caso típico de divergência: `firefoxpwa site update` recria o `.desktop` de um app oculto pelo manager.

### `reapply_visibility(app_id: str) -> Path`

- **@purpose** reaplicar sobre o filesystem a visibilidade registrada no DB.
- **@contract** inputs: app_id; outputs: path resultante (delegado a `toggle_visibility`); errors: `FileNotFoundError` quando o app não está registrado em `desktop_files`; sideEffects: os de `toggle_visibility` (incl. rename, chmod, upsert, `update-desktop-database`).
- **@constraints** fontes de estado: coluna `is_hidden` de `desktop_files` (`pwm/db`).

## Interações

- Guarda de escrita: `toggle_visibility` chama `external.assert_writable` (ES-5, `pwm/external`).
- Estado persistente: tabela `desktop_files` do DB (`pwm/db`).
- Consumo: `pwm/catalog.restorable_sites` usa `find_desktop` para distinguir suspensão de desinstalação.
