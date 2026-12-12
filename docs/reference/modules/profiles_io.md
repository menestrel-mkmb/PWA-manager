# pwm/profiles_io

- **@purpose** Acessar os profiles reais do firefoxpwa (store do host), detectar se um profile está em uso e encerrar os processos que o utilizam.

## Constantes

| Nome | Significado |
|---|---|
| `REAL_PROFILES_DIR` | raiz dos profiles reais, resolvida por `pwm/external.real_profiles_dir()` (ES-3); constante de módulo para permitir monkeypatch em testes |

## Funções

### `profile_path(profile_id: str) -> Path`

- **@purpose** compor o caminho do diretório real de um profile.
- **@contract** inputs: id do profile real; outputs: `REAL_PROFILES_DIR / profile_id`; errors: —; sideEffects: —.

### `archive_path(profile_id: str) -> Path`

- **@purpose** compor o caminho do arquivo `.aes` cifrado do profile real.
- **@contract** inputs: id do profile real; outputs: `REAL_ARCHIVE_DIR / "<profile_id>.aes"` (sob `data/real-profiles/`); errors: —; sideEffects: —.
- **@constraints** mantido dentro de `data/` para integrar o bundle de rescue; o plaintext fica no store real do firefoxpwa. Consumo por `pwm/crypto` (encrypt/restore) e `pwm/recovery`.

### `running_profile_dirs() -> frozenset[Path]`

- **@purpose** listar os diretórios reais com processo Firefox vivo apontando para eles.
- **@contract** inputs: —; outputs: conjunto de paths resolvidos detectados pelo scan de `/proc` (`--profile <dir>`, formato `--profile <dir>` ou `--profile=<dir>`); errors: —; sideEffects: —.
- **@constraints** cache interno com TTL de 2 segundos (`_SCANNER_TTL`); argumentos lidos de `cmdline` com separador `\x00`; paths inexistentes são descartados; falha de leitura de `/proc` devolve conjunto vazio.

### `clear_scanner_cache() -> None`

- **@purpose** zerar o cache do scan de `/proc`.
- **@contract** inputs: —; outputs: —; errors: —; sideEffects: reinicia o timestamp e o conjunto em cache; uso: testes e leitura imediata pós-mutação de processos.

### `is_profile_in_use(profile_id: str, use_lsof: bool = False) -> bool`

- **@purpose** detectar se o profile real está aberto pelo Firefox.
- **@contract** inputs: id do profile, flag opt-in de lsof; outputs: `True` quando (a) o diretório resolvido aparece em `running_profile_dirs()`, (b) o `.parentlock` existe e o `flock` exclusivo não é obtido, ou (c) `use_lsof=True` e o `lsof +D` reporta saída; `False` em qualquer outra condição, inclusive diretório inexistente; errors: —; sideEffects: —.
- **@constraints** existência de `.parentlock`/`lock` NÃO indica uso (marcadores deixados em todo profile já aberto); sem acesso ao arquivo de lock → assumido ocupado (conservador); lsof ausente/timeout → `False` e a decisão fica com as fontes (a) e (b); `_lock_is_free` fecha o fd que adquiriu, liberando o flock.
- **@example**

```python
from pwm import profiles_io
if profiles_io.is_profile_in_use("<profile_id>"):
    raise RuntimeError("profile aberto: operação de cifragem recusada")
```

### `profile_processes(profile_id: str) -> list[int]`

- **@purpose** listar os PIDs que referenciam o profile real por `--profile <dir>`.
- **@contract** inputs: id do profile; outputs: lista ordenada de PIDs (vazia se diretório inexistente ou nenhum processo); errors: —; sideEffects: —.
- **@constraints** scan de `/proc` sem cache (distinto de `running_profile_dirs`).

### `terminate_profile(profile_id: str, force: bool = False, timeout: float = 3.0) -> dict`

- **@purpose** encerrar os processos do PWA do profile real.
- **@contract** inputs: id do profile, flag de força, janela de espera; outputs: dict `{"pids": [...], "closed": bool, "forced": bool}`; `closed=True` quando nenhum processo com `--profile <dir>` persiste ao final; `forced=True` somente quando SIGKILL foi aplicado; errors: —; sideEffects: envia `SIGTERM` a todos os PIDs (ignora `ProcessLookupError`); com `force=True` envia `SIGKILL` aos sobreviventes após `timeout` (polling a cada 0.1s).
- **@constraints** sem processos → `{"pids": [], "closed": True, "forced": False}`; sem `force` e timeout vencido → `closed=False` (caller decide escalonar).
- **@example**

```python
from pwm.profiles_io import terminate_profile
resultado = terminate_profile("<profile_id>", force=True)
assert resultado["closed"] is True
```
