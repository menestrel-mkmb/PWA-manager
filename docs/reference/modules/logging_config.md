# pwm/logging_config

- **@purpose** Configurar logging estruturado centralizado para CLI e adapter, com saída em stderr e arquivo rotacionado sob `DATA_DIR`.

- **@constraints (regra de ouro)** nunca logar senhas, chaves AES ou conteúdo de perfis — apenas metadados (IDs, tamanhos, timestamps, status). **v3/D6**: labels humanos (nomes de sites, URLs, títulos) também NÃO entram no log — ids (ULID/reason) no lugar; o `pwm.log` é plaintext permanente com essa disciplina, e labels seguem apenas para HTTP/SSE/UI.

## Funções

### `setup_logging(level: str | None = None) -> None`

- **@purpose** configurar os loggers root+pwm do processo.
- **@contract** inputs: nível opcional; outputs: —; errors: —; sideEffects: `logging.basicConfig(..., force=True)` — idempotente, reconfigura handlers existentes; anexa `StreamHandler(stderr)` sempre e `RotatingFileHandler` em `DATA_DIR / "pwm.log"` (1 MB por arquivo, 3 backups, UTF-8) somente quando `DATA_DIR` existe.
- **@constraints** nível: argumento → env `PWM_LOG_LEVEL` → `"INFO"` (case-insensitive, valor inválido cai em `INFO`); formato `%(asctime)s [%(levelname)s] %(name)s: %(message)s` com data em `%Y-%m-%dT%H:%M:%S`; o file handler é lazy — `DATA_DIR` não é criado como efeito colateral (ex.: `--help`); loggers de bibliotecas verbosas reduzidos a WARNING: `uvicorn.access`, `cryptography`.

### `get_logger(name: str) -> logging.Logger`

- **@purpose** fornecer o logger de módulo padronizado.
- **@contract** inputs: nome do módulo; outputs: logger `pwm.<name>`; quando `name` já inicia com `pwm`, o nome é usado como está; errors: —; sideEffects: —.
- **@example**

```python
from pwm.logging_config import get_logger
log = get_logger("crypto")  # logger "pwm.crypto"
```
