# pwm/firefoxpwa

- **@purpose** Descobrir e ler o `config.json` do firefoxpwa e consultar a CLI `firefoxpwa` — integração sempre read-only com o store de host.

## Funções

### `find_config_path() -> Path | None`

- **@purpose** localizar o `config.json` do firefoxpwa (nativo ou Flatpak).
- **@contract** inputs: —; outputs: primeiro caminho existente entre o override `PWM_FIREFOX_CONFIG` (quando definido, só retorna se existir), `pwm/external.firefoxpwa_config_path()` e o fallback Flatpak `~/.var/app/org.mozilla.firefox/.local/share/firefoxpwa/config.json`; `None` quando nenhum existe; errors: —; sideEffects: —.
- **@constraints** fallback Flatpak entra somente quando a raiz não está declarada (`PWM_EXTERNAL_HOME` ausente) — com raiz declarada o fallback não é candidato.

### `read_config(path: Path | None = None) -> dict`

- **@purpose** ler o config completo do firefoxpwa.
- **@contract** inputs: path opcional (default: `find_config_path()`); outputs: dict do JSON, ou `{}` quando ausente/ilegível; errors: —; sideEffects: `log.warning` em falha de parse/leitura.
- **@constraints** `{}` = config indeterminado; consumer decide o comportamento.

### `read_sites(path: Path | None = None) -> dict`

- **@purpose** extrair o mapa de sites instalados.
- **@contract** inputs: path opcional do config; outputs: valor da chave `sites` do config (dict `app_id -> dados do site`), `{}` quando ausente; errors: —; sideEffects: —.

### `site_ids() -> set[str]`

- **@purpose** enumerar os app_ids instalados no firefoxpwa.
- **@contract** inputs: —; outputs: conjunto das chaves de `read_sites()`; errors: —; sideEffects: —.
- **@example**

```python
from pwm.firefoxpwa import site_ids
instalados = site_ids()
```

### `cli_path() -> str | None`

- **@purpose** localizar o binário `firefoxpwa` no PATH.
- **@contract** inputs: —; outputs: caminho do executável via `shutil.which`, ou `None` quando indisponível; errors: —; sideEffects: —.

### `list_profiles_cli() -> list[str] | None`

- **@purpose** listar os ids de profile existentes via `firefoxpwa profile list`.
- **@contract** inputs: —; outputs: lista ordenada de ids (tokens alfanuméricos de 20+ caracteres extraídos da saída), ou `None` quando a CLI não está disponível, falha, timeout (5s) ou returncode != 0; errors: —; sideEffects: `log.warning` em falha de execução.
- **@constraints** complementa a leitura do `config.json`: detecta profiles sem sites instalados e é resiliente a mudanças de schema do arquivo.
- **@example**

```python
from pwm.firefoxpwa import list_profiles_cli, site_ids
ids_cli = list_profiles_cli() or []
sem_sites = set(ids_cli) - site_ids()
```
