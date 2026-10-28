# pwm/config

- **@purpose** Definir os caminhos base do manager, carregar as configurações de `.env`/env e criar a estrutura de diretórios com permissões restritas.

## Constantes (paths)

| Nome | Significado | Env | Default |
|---|---|---|---|
| `BASE_DIR` | raiz do repositório (pai do pacote `pwm/`) | — | derivada de `__file__` |
| `DATA_DIR` | diretório de dados do app | `PWM_DATA_DIR` | `BASE_DIR / "data"` |
| `PROFILES_DIR` | cópias gerenciadas dos profiles | `PWM_PROFILES_DIR` | `DATA_DIR / "profiles"` |
| `BACKUP_DIR` | backups de DB | `PWM_BACKUP_DIR` | `DATA_DIR / "backups"` |
| `DB_PATH` | banco SQLite | `PWM_DB_PATH` | `DATA_DIR / "persona_manager.db"` |
| `ENV_FILE` | arquivo `.env` carregado no import | `PWM_ENV_FILE` | `BASE_DIR / ".env"` |
| `VAULT_PATH` | descritor NÃO-secreto do cofre (salt/KDF); co-locado aos profiles para recuperação em outra máquina com senha + arquivos | `PWM_VAULT_PATH` | `DATA_DIR / "vault.json"` |
| `SENTINEL_PATH` | canário de verificação do unlock: ciphertext AES-GCM mínimo sob a vault key, sem guardar a senha | `PWM_SENTINEL_PATH` | `DATA_DIR / "key-sentinel.aes"` |
| `REAL_ARCHIVE_DIR` | arquivos `.aes` dos profiles REAIS do firefoxpwa, sob `data/` para entrar no bundle de rescue | `PWM_REAL_ARCHIVE_DIR` | `DATA_DIR / "real-profiles"` |
| `LIVE_CONFIG_PATH` | config vivo consumido/validado pelo sync; resolvido por `pwm/external.live_config_path()` (raiz única `PWM_EXTERNAL_HOME` + override `PWM_LIVE_CONFIG`) | `PWM_LIVE_CONFIG` | `<raiz>/.config/pwa-manager/config.json` |

- **@constraints** os overrides por env permitem sandbox de subprocessos (testes de caos) sem monkeypatch; os caminhos são fixados no import do módulo; `load_dotenv(ENV_FILE)` executa no import.

## Classes

### `class Settings(BaseSettings)`

- **@purpose** carregar configurações de ambiente/`.env` com validação.
- **@contract** campos: `admin_password_hash: str = ""`, `pbkdf2_iterations: int = 600_000`, `aes_key_size: int = 32` (256 bits), `session_ttl_seconds: int = 900` (15 min — fonte única do prazo: claim `exp` do JWT, `max_age` do cookie e TTL da chave no `SecureSessionStore`); errors: falha de boot com variável de configuração desconhecida (`extra="forbid"`); sideEffects: —.
- **@constraints** fonte de dados vinculada na instanciação (`_env_file`), não na classe — permite redirecionar para um `.env` temporário nos testes via patch de `ENV_FILE` + `get_settings.cache_clear()`.

## Funções

### `get_settings() -> Settings`

- **@purpose** fornecer a instância única das configurações.
- **@contract** inputs: —; outputs: `Settings` instanciado com `_env_file=str(ENV_FILE)`; errors: mesma validação de `Settings`; sideEffects: memoizado (`lru_cache`) — invalidar com `get_settings.cache_clear()` em testes.

### `ensure_directories() -> None`

- **@purpose** criar a estrutura de dados idempotente.
- **@contract** inputs: —; outputs: —; errors: —; sideEffects: cria `DATA_DIR`, `PROFILES_DIR`, `BACKUP_DIR` e `REAL_ARCHIVE_DIR` com `mkdir(parents=True, exist_ok=True, mode=0o700)` e aplica `chmod 0o700` — endurece diretórios pré-existentes com permissão frouxa.
- **@example**

```python
from pwm.config import ensure_directories, DATA_DIR
ensure_directories()
assert DATA_DIR.is_dir()
```

## Interações

- Importa `pwm/external` no topo para `LIVE_CONFIG_PATH`; `pwm/external` resolve `DATA_DIR` de forma lazy — o ciclo é quebrado pela importação adiada.
- `assert_writable` (`pwm/external`) libera caminhos sob `DATA_DIR` independentemente de flags — o isolamento do próprio data dir é responsabilidade de `PWM_DATA_DIR`.
