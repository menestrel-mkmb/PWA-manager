# pwm/security

- **@purpose** Fornecer o segredo de assinatura do JWT, gerado aleatoriamente e persistido no `runtime_state` do DB — nunca no `vault.json`, que é exportado em bundles de rescue.

## Constantes

| Nome | Significado |
|---|---|
| `JWT_SECRET_KEY` | chave do segredo em `runtime_state`: `"jwt_secret"` |

## Funções

### `get_jwt_secret() -> str`

- **@purpose** retornar o segredo de assinatura do JWT, criando-o na primeira chamada.
- **@contract** inputs: —; outputs: string base64 de 32 bytes aleatórios (primeira chamada) ou o valor persistido (chamadas seguintes); errors: —; sideEffects: `initialize_db()` (idempotente, garante a tabela `runtime_state`), gravação via `set_runtime_state` na primeira geração, `log.info`.
- **@constraints** valor gerado por `os.urandom(32)` + `base64`; persistência exclusivamente em `runtime_state` (`pwm/db`), que não sai em exports/rescue.
- **@example**

```python
from pwm.security import get_jwt_secret
token = jwt.encode(payload, get_jwt_secret(), algorithm="HS256")
```
