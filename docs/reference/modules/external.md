# pwm/external

- **@purpose** Resolver os caminhos dos stores de host que ficam fora de `DATA_DIR` e aplicar a guarda de escrita (`assert_writable`) sobre eles.

## Crazes base

Stores de host gerenciados por este módulo:

| ID | Store | Resolver default |
|---|---|---|
| ES-3 | profiles reais do firefoxpwa | `firefoxpwa/profiles/` sob a raiz |
| ES-4 | catálogo do firefoxpwa | `firefoxpwa/config.json` |
| ES-5 | launchers do menu | `applications/` |
| ES-6 | config vivo do manager | `.config/pwa-manager/config.json` |
| ES-7 | template do firefoxpwa | `firefoxpwa/template/*.template` |
| ES-8 | runtime do firefoxpwa | `firefoxpwa/runtime/` |

Resolução de raiz e override por store convivem em duas camadas: raiz única (`PWM_EXTERNAL_HOME`) e overrides finos por store. A guarda de escrita é consultada por toda mutação de store de host aplicada por `pwm/catalog`, `pwm/desktop`, `pwm/merge` e `pwm/policy`.

Sobre a resolução de `$XDG_DATA_HOME`: é usada somente quando a raiz é a default (sem `PWM_EXTERNAL_HOME`); com raiz declarada, os stores ancoram em `<raiz>/.local/share`.

## Constantes

| Nome | Significado | Variável |
|---|---|---|
| `EXTERNAL_HOME_ENV` | env que ancora a raiz única dos stores de host | `PWM_EXTERNAL_HOME` |
| `HOST_STORES_ENV` | env que autoriza escrita direta em todos os stores (= `"1"`) | `PWM_HOST_STORES` |
| `ENV_REAL_PROFILES` | override fino do ES-3 | `PWM_REAL_PROFILES_DIR` |
| `ENV_FIREFOX_CONFIG` | override fino do ES-4 | `PWM_FIREFOX_CONFIG` |
| `ENV_APPS_DIR` | override fino do ES-5 | `PWM_APPS_DIR` |
| `ENV_LIVE_CONFIG` | override fino do ES-6 | `PWM_LIVE_CONFIG` |
| `ENV_TEMPLATE_DIR` | override fino do ES-7 | `PWM_TEMPLATE_DIR` |

## Exceções

### `class HostStoreBlockedError(PermissionError)`

- **@purpose** sinalizar tentativa de escrita em store de host não autorizado.
- **@contract** inputs: —; outputs: exceção com mensagem contendo caminho bloqueado e as duas correções possíveis; errors: —; sideEffects: registra `log.error` quando lançada por `assert_writable`.
- **@constraints** herda de `PermissionError`: quem chama pode capturar qualquer uma das duas.

## Funções

### `external_home_declared() -> bool`

- **@purpose** indicar se a raiz única veio explícita da env.
- **@contract** inputs: —; outputs: `True` quando `PWM_EXTERNAL_HOME` está setada (valor não vazio); errors: —; sideEffects: —.
- **@constraints** valor vazio conta como não declarado.

### `external_home() -> Path`

- **@purpose** devolver a raiz dos stores de host.
- **@contract** inputs: —; outputs: valor de `PWM_EXTERNAL_HOME` ou `Path.home()`; errors: —; sideEffects: —.
- **@example**

```python
from pwm import external
raiz = external.external_home()
```

### `is_authorized() -> bool`

- **@purpose** indicar autorização universal de escrita nos stores de host.
- **@contract** inputs: —; outputs: `True` somente quando `PWM_HOST_STORES == "1"`; errors: —; sideEffects: —.
- **@constraints** lido direto de `os.environ` (nunca do `Settings`, que é `extra="forbid"` e derrubaria o boot com chave desconhecida).

### `real_profiles_dir() -> Path`

- **@purpose** resolver o caminho dos profiles reais do firefoxpwa.
- **@contract** inputs: —; outputs: override `PWM_REAL_PROFILES_DIR` quando definido; senão `firefoxpwa/profiles/` sob `XDG_DATA_HOME` (raiz default) ou `<raiz>/.local/share/`; errors: —; sideEffects: —.

### `template_dir() -> Path | None`

- **@purpose** resolver o diretório de template do firefoxpwa copiado na criação de perfis.
- **@contract** inputs: —; outputs: diretório `*.template` mais recente por mtime sob `firefoxpwa/template/` (override `PWM_TEMPLATE_DIR` vence), ou `None` quando não há template válido; errors: —; sideEffects: —.
- **@constraints** `None` significa "sem template": quem consome desabilita ações que dependem dele. Com override definido, path inexistente → `None`; com raiz declarada, `XDG_DATA_HOME` não é usado.

### `firefoxpwa_config_path() -> Path`

- **@purpose** resolver o caminho do catálogo `config.json` do firefoxpwa.
- **@contract** inputs: —; outputs: override `PWM_FIREFOX_CONFIG` ou `<share>/firefoxpwa/config.json`; errors: —; sideEffects: —.
- **@constraints** não verifica existência (para isso use `pwm/firefoxpwa.find_config_path`).

### `runtime_dir() -> Path`

- **@purpose** resolver o diretório do runtime (binário Firefox/LibreWolf + `distribution/`).
- **@contract** inputs: —; outputs: `<share>/firefoxpwa/runtime/`; errors: —; sideEffects: —.
- **@constraints** é onde vive `distribution/policies.json`, efetivo para TODOS os perfis do runtime (consumo por `pwm/policy`).

### `apps_dir() -> Path`

- **@purpose** resolver o diretório de launchers `.desktop`/`.deskcrypt`.
- **@contract** inputs: —; outputs: override `PWM_APPS_DIR` ou `<share>/applications/`; errors: —; sideEffects: —.

### `live_config_path() -> Path`

- **@purpose** resolver o caminho do config vivo consumido pelo sync.
- **@contract** inputs: —; outputs: override `PWM_LIVE_CONFIG` ou `<raiz>/.config/pwa-manager/config.json`; errors: —; sideEffects: —.
- **@constraints** não usa `XDG_CONFIG_HOME` — o caminho default fixa em `.config/pwa-manager/`.

### `store_paths() -> dict[str, Path]`

- **@purpose** enumerar os quatro stores de host resolvidos.
- **@contract** inputs: —; outputs: dict com chaves `"real_profiles"`, `"firefoxpwa_config"`, `"apps"`, `"live_config"`; errors: —; sideEffects: —.
- **@example**

```python
from pwm import external
for nome, caminho in external.store_paths().items():
    print(nome, caminho)
```

### `can_write(path: Path | str) -> bool`

- **@purpose** verificar se uma escrita sobre `path` está autorizada.
- **@contract** inputs: caminho-alvo qualquer; outputs: `True` com autorização universal, ou quando o caminho está sob `DATA_DIR`, ou sob a raiz declarada; errors: —; sideEffects: —.
- **@constraints** comparação por `realpath` (symlinks e `..` resolvidos); raiz não declarada autoriza somente o próprio `DATA_DIR`.

### `assert_writable(path: Path | str) -> None`

- **@purpose** bloquear a operação quando `can_write` recusa o caminho.
- **@contract** inputs: caminho-alvo; outputs: —; errors: `HostStoreBlockedError` (subclasse de `PermissionError`) quando a escrita não está autorizada; sideEffects: registra `log.error` no bloqueio.
- **@constraints** a mensagem embute as duas correções possíveis: declarar `PWM_EXTERNAL_HOME=$HOME` ou setar `PWM_HOST_STORES=1`. Guarda aplicada por `pwm/catalog.save_catalog`/`backup_catalog`/`restore_catalog`, `pwm/desktop.toggle_visibility`, `pwm/merge.publish_config` e `pwm/policy.add_extension_setting`/`remove_extension_setting`.
- **@example**

```python
from pwm import external

try:
    external.assert_writable("/qualquer/caminho")
except external.HostStoreBlockedError as e:
    print(e)  # mensagem contém o hint de correção
```

### `status() -> dict[str, Any]`

- **@purpose** expor o estado da guarda para diagnóstico (`pwm deps-check`).
- **@contract** inputs: —; outputs: dict com `external_home`, `external_home_declared`, `host_stores_flag`, `authorized` (flag global OU todos os stores writable) e `stores` (dict `nome -> {"path", "writable"}`); errors: —; sideEffects: —.

## Interações

- `pwm/config` importa este módulo no topo (para `LIVE_CONFIG_PATH`); em contrapartida `can_write` resolve `DATA_DIR` de forma lazy — o ciclo é quebrado pela importação adiada dentro da função.
- `status()` alimenta o comando `pwm deps-check`; demais módulos (`pwm/catalog`, `pwm/desktop`, `pwm/merge`, `pwm/policy`) chamam `assert_writable` nos pontos de escrita.
