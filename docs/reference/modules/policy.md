# pwm/policy

- **@purpose** Gerenciar entradas `ExtensionSettings` em `runtime/distribution/policies.json` para instalação silenciosa de add-ons, com registro das entradas gerenciadas e remoção restrita a elas.

## Exceções

### `class PolicyError(RuntimeError)`

- **@purpose** sinalizar falha ao ler a policy do runtime.
- **@contract** inputs: —; outputs: exceção com mensagem contendo o caminho e a causa; errors: —; sideEffects: —.
- **@constraints** lançada quando `policies.json` não existe (`policy_path()` sem arquivo) ou é ilegível/corrompido.

## Funções

### `policy_path() -> Path`

- **@purpose** resolver o caminho da policy do runtime.
- **@contract** inputs: —; outputs: `pwm/external.runtime_dir() / "distribution" / "policies.json"`; errors: —; sideEffects: —.
- **@constraints** efetivo para TODOS os perfis do runtime (Firefox não lê policies por perfil).

### `add_extension_setting(addon_id: str, install_url: str | None, installation_mode: str = "normal_installed") -> str`

- **@purpose** inserir/merge de `ExtensionSettings[addon_id]` na policy, registrando a entrada como gerenciada.
- **@contract** inputs: id do add-on, URL de instalação, modo de instalação; outputs: `"added"` (entrada criada e registrada em `data/addon-policy.json`), `"already-managed"` (entrada gerenciada existe) ou `"already-foreign"` (entrada pré-existente de terceiro, intacta e não registrada); errors: `PolicyError` quando a policy está ausente/ilegível; `HostStoreBlockedError` (ES-8, via `external.assert_writable`) sem autorização de escrita; sideEffects: backup timestampado em `data/policy-backups/policies-<ts>.json` antes de escrever; escrita atômica da policy (mode 0o644); gravação de `data/addon-policy.json` com `{"ts", "install_url"}` da entrada.
- **@constraints** idempotente para entrada gerenciada (retorno sem escrita); entrada de terceiro NUNCA é sobrescrita — a instalação via policy dela já acontece sem intervenção; serialização com `indent=4`.
- **@example**

```python
from pwm.policy import add_extension_setting
resultado = add_extension_setting(
    "ublock-origin@raymondhill.net", "https://example.com/xpi.xpi"
)
# resultado in ("added", "already-managed", "already-foreign")
```

### `remove_extension_setting(addon_id: str) -> bool`

- **@purpose** remover `ExtensionSettings[addon_id]` da policy quando — e somente quando — a entrada é gerenciada pelo manager.
- **@contract** inputs: id do add-on; outputs: `True` quando removida (ou ausente da policy mas registrada como gerenciada); `False` quando não gerenciamos a entrada (policy de terceiro permanece intocada); errors: `PolicyError` quando a policy existe mas é ilegível; sideEffects: backup timestampado, escrita atômica da policy (mode 0o644), remoção do registro em `data/addon-policy.json`.
- **@constraints** registro ausente em `data/addon-policy.json` → retorno `False` sem tocar na policy (o manager nunca remove o que não adicionou).

### `managed_entry(addon_id: str) -> dict | None`

- **@purpose** consultar o registro de gerenciamento de um add-on.
- **@contract** inputs: id do add-on; outputs: dict do registro (`{"ts", "install_url"}`) ou `None` quando não gerenciado; errors: —; sideEffects: —.

## Interações

- Guarda de escrita: `add_extension_setting`/`remove_extension_setting` chamam `external.assert_writable` sobre `policy_path()` (ES-8, `pwm/external`).
- Escrita atômica delegada a `pwm/addons._atomic_write_text` (mode 0o644).
- Registros de gerenciamento em `data/addon-policy.json` sob `DATA_DIR` (`pwm/config`).
