# pwm/oplock

- **@purpose** Serializar operações de mutação sobre profiles entre threads do processo e entre processos (CLI × adapter), evitando escrita concorrente sobre o mesmo profile.

## Constantes

| Nome | Significado |
|---|---|
| `LOCK_FILENAME` | nome do arquivo de lock inter-processo: `.op.lock`, sob `DATA_DIR` |

## Funções

### `profile_ops() -> Iterator[None]` (context manager)

- **@purpose** delimitar seção crítica de mutação de profiles.
- **@contract** inputs: —; outputs: contexto `None` adquirido com exclusividade mútua em dois níveis; errors: —; sideEffects: cria `data/.op.lock` (mode 0o600) se inexistente; mantém um fd cacheado no módulo; aplica `flock(LOCK_EX)` na entrada e `flock(LOCK_UN)` na saída.
- **@constraints**
  - nível inter-thread: `threading.RLock` — o mesmo thread pode reentrar;
  - nível inter-processo: `flock` exclusivo no fd — o mesmo fd não se autobloqueia, então reentrância no mesmo thread é segura;
  - o fd é reaberto quando o caminho do lock muda (ex.: monkeypatch de `DATA_DIR` em testes);
  - consumidor obrigatório para `apply_state`/`lock_all`/`lock_profile` vindos de qualquer fonte concorrente (toggle de persona, SSE, retry, close, shutdown) e para o selo dos metadados (`pwm/meta.py` `seal_all`/`unseal_all`, v3 — as duas direções tocam snapshots/config vivo/diários compartilhados com `publish_config`/addons).
- **@example**

```python
from pwm.oplock import profile_ops

with profile_ops():
    ...  # mutação de profile sob exclusão mútua
```

### `reset_for_tests() -> None`

- **@purpose** liberar o fd cacheado quando o sandbox de teste trocou `DATA_DIR`.
- **@contract** inputs: —; outputs: —; errors: —; sideEffects: fecha o fd (erros de fechamento ignorados) e zera o cache de fd/caminho.
- **@constraints** uso restrito a testes; não altera locks já adquiridos por outros processos.
