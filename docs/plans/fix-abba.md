# Plano: fix ABBA do VFS (open×close concorrentes no SQLCipher) + watchdog/timeout + logs de fase

> **Status: EXECUTADO (2026-10-15)** — Fases 1–6 implementadas; gates do §8
> verdes (ruff limpo, pytest completo verde, `node --check` ok; mypy mantém os
> 2 erros pré-existentes de `pwm/addons.py`). Deploy (§9) pendente — executado
> pelo usuário. Registro da execução no §11.
> Data: 2026-10-15 · Origem: incidente de travamento total do serviço em produção
> (PID congelado, `curl` → 000, SIGKILL necessária) — diagnóstico completo via
> `gdb` no processo travado.
> Decisões fechadas com o usuário:
> **(F1) guard global do ciclo de conexão** — sem hierarquia de privilégio na
> reserva de recurso finito não existem semáforos cruzados (ABBA) em sistema
> async; · **(F2) sweep `to_thread`** — espera cooperativa otimista de promessa
> nunca pode acontecer num sistema com eventos async modulares; ·
> **(F3) watchdog + timeout → 409** — sem cancelamento/timeout não há como
> definir falha e permitir nova tentativa; · **(F4) logs de fase —
> prioritário** (logs atuais insuficientes para reconstruir o incidente); ·
> **(F5) prova de chave em streaming (latente)**; · **(F6) testes + docs +
> deploy**.

---

## 0. Diagnóstico do incidente (já verificado — `gdb` no processo travado)

### 0.1 Timeline (2026-10-15)

| Hora | Evento |
| :--- | :--- |
| antes | Drift de config; usuário restaurou perfil ausente por **cópia manual do backup** para `firefoxpwa/profiles` (estado `unmanaged_decrypted`). |
| 14:58 | Trava inicial ao ativar persona → apply + polling da UI; aba recarregada nunca carrega ("esperando localhost"). |
| 15:02:43 | `bfcbc7e misc(pwm): normalize ui for personas;` — **exonerado** (incidente começou antes; serviço roda a cópia instalada). |
| 15:17:36 | Kill manual (`status=9/KILL`) — **não OOM** (pico de RSS 55 MB; menores `.aes` 19–33 MB; teoria derrubada). |
| 15:17:52 | Boot seguinte (PID 174142) — congelou de novo; **a corrida se refaz a cada apply + polling**, o restart não protege. |
| +25 min | Servidor ainda vivo e mudo; `gdb` captura a causa. |

### 0.2 Evidências coletadas

- `curl -m 3 http://127.0.0.1:8765/` → `000`; `ps TIME 00:00:00`.
- Todas as 11 threads em `futex_do_wait`.
- fds abertos: `.op.lock` (11, `uW`), `persona_manager.db` (15, 18), `db-shm` (17), `db-wal` (19); sockets em CLOSE-WAIT.
- Sem logs novos desde o warmup; `SIGTERM` não consumido → SIGKILL.
- Reproduzido no sandbox de desenvolvimento: rename de persona pendurado para
  sempre, apply parado em "16/28" com 0,2% de CPU — mesma assinatura.

### 0.3 Causa raiz: ABBA dentro do VFS do SQLCipher (`gdb -batch "thread apply all bt"`)

| Thread | Pilha (condensada) | Papel |
| :--- | :--- | :--- |
| **MainThread 174142** (event loop) | `pysqlite_connection_close` → `sqlite3Close` → `sqlite3PagerClose` → **`sqlite3WalClose`** → `unixLock(EXCLUSIVE)` → `unixIsSharingShmNode` → **`unixEnterMutex`** (mutex global do VFS) | loop fechando conexão — saiu de um `with get_connection()` dentro de um handler `async` |
| **174241** (executor do apply) | `sqlite3.connect()` → `openDatabase` → `unixOpen` → **`findReusableFd`** → espera mutex de inode (heap) | worker abrindo conexão (`set_runtime_state` do apply) |
| 174217–174225 (9 threads) | `sem_wait` na fila do ThreadPoolExecutor | pool ocioso (normal) |

- **Inversão de ordem**: caminho de *close* pega `inode-lock → mutex-global`
  (`unixIsSharingShmNode`); caminho de *open* pega `mutex-global → inode-lock`
  (`findReusableFd`) → **semáforos cruzados sem hierarquia de privilégio**.
- **Gatilho estrutural**: `pwm/db.py get_connection()` abre e fecha uma conexão
  SQLCipher **por operação**, concorrentemente em (a) handlers `async` no loop,
  (b) o worker do apply, (c) o pool. Com apply ativo + polling da UI a corrida é
  quase certa.
- **Efeito colateral (não causa)**: o `.op.lock` aparecia segurado — era só o
  apply residente em `profile_ops` no momento da colisão; a pilha do `gdb`
  descartou `_guard`/`flock` como a trava.
- Quando o loop perde o ABBA, o servidor inteiro morre (não só a request):
  `SIGTERM` não é consumido e nada responde — por isso SIGKILL obrigatória.

### 0.4 O que o incidente expôs de lacuna

1. O loop executa I/O síncrono de DB inline em handlers `async` (corrida + risco
   de bloqueio).
2. Não existe watchdog nem timeout em `profile_ops`/`get_connection` — um
   travamento vira espera infinita sem falha/retry.
3. Os logs de fase (empacotar/extrair) são insuficientes: nada entre o warmup e
   o congelamento explica o estado — Fase 4 nasce daí.

---

## 1. Escopo

### ✅ Nesta rodada

1. **Fase 1** — serializar o ciclo de conexão (elimina o ABBA na nossa camada).
2. **Fase 2** — event loop nunca executa DB/FS/lock síncrono (sweep `to_thread`).
3. **Fase 3** — watchdog + `timeout` em `profile_ops` → 409 nas rotas
   interativas (falha + retry definidos).
4. **Fase 4** — logs de fase nas operações de perfil + logs de espera/hold.
5. **Fase 5** — `key_opens_any_archive` em streaming (latente, barato).
6. **Fase 6** — testes, gates, doc de deploy.

### ❌ Fora de escopo

- `addons.py` (arquivo e driver distintos — não compartilham o inode do
  `persona_manager.db`).
- Conexões thread-local persistentes (rejeitado: quebraria o invariante de que
  nada de plaintext/cipher vivido fica em RAM entre operações; ver §2.4).
- Timeout/fetch cooperativo no **cliente** (store) — ver Pendências.
- Envolver em `to_thread` os blocos curtos de DB já seguros pela Fase 1
  (`personas.py`, `sites.py:38`, `actions.py:84`) — higiene futura, latência
  µs–ms.
- Mudança de UI (nenhuma).

---

## 2. Fase 1 — serialização do ciclo de conexão (`pwm/db.py`)

### 2.1 Guard global

```python
# pwm/db.py — ordem de locks documentada: _migration_lock -> _conn_guard -> _db_key_lock
_conn_guard = threading.RLock()

@contextmanager
def get_connection() -> Generator[Any, None, None]:
    ensure_directories()
    with _conn_guard:            # cobre connect() -> PRAGMs -> yield -> close()
        ...                      # (código atual de db.py:212-233, inalterado)
        try:
            yield conn
        finally:
            conn.close()
```

- RLock: aninhamento no mesmo thread (ex.: `managed_persona_ids()` dentro do
  bloco de `run_sync`) continua funcionando; entre threads, **nunca dois
  ciclos open/close coexistem** → o ABBA deixa de ser alcançável, independente
  da ordem interna do VFS.
- Custo: nossas ops de DB são curtas (µs–ms) — serialização desprezível.
- Invariante de segurança **mantido**: conexão por operação, nada de
  plaintext persistindo em RAM entre blocos (mesmo motivo da rejeição do
  thread-local).

### 2.2 Conexões cruas do `DB_PATH` também sob o guard

Toda conexão que toca `persona_manager.db` fora de `get_connection()` entra no
mesmo `_conn_guard` (RLock, aninhamento seguro):

| Local | Uso |
| :--- | :--- |
| `pwm/db.py:101` | `key_opens_database` |
| `pwm/db.py:295,299,314` | `migrate_db_to_cipher` (main + sanity; ordem `_migration_lock` → `_conn_guard`) |
| `pwm/db.py:454,463` | `backup_db` (`464` é o destino, mas manter no bloco por simplicidade) |

### 2.3 Auditoria de blocos longos (obrigatória antes do guard entrar em produção)

O guard amplia qualquer bloqueio de conexão para **todos** os usuários. Varredura
exigida:

- `pwm/sync.py:56` — `run_sync` segura `with get_connection()` durante o scan
  de FS completo. **Refatorar**: coletar as linhas do DB no início do bloco,
  fechar a conexão, e só então varrer o FS com sets em Python.
- `grep -rn "with get_connection()" pwm adapter` → nenhum bloco pode conter
  I/O de FS, `profile_ops` ou operação longa por dentro (proibido por
  convenção: **nunca chamar `profile_ops` dentro de um bloco de conexão** —
  manteria `*_lock → _conn_guard` e exigiria a ordem inversa em outro caminho).
- Warn de observabilidade: em `get_connection`, se a espera pelo `_conn_guard`
  passar de 2 s (`time.monotonic`), `log.warning("Aguardando _conn_guard há
  %.1fs…")` pós-aquisição (parte da Fase 3/F4).

### 2.4 Investigação de upgrade (defesa extra, não substitui o guard)

- `pyproject.toml:16` fixa `sqlcipher3-wheels==0.5.7` — conferir a versão do
  SQLite/SQLCipher embutida e o changelog upstream em relação aos bugs de
  ordem de mutex em `findReusableFd` × `unixIsSharingShmNode`.
- Se houver release com o fix: atualizar a pinagem **e manter o guard**
  (dependência externa não é garantia de imunidade).

---

## 3. Fase 2 — o event loop nunca bloqueia (sweep `to_thread`)

Princípio: **espera cooperativa otimista por uma promessa não pode existir num
sistema com eventos async modulares** — nenhum handler `async` executa I/O
síncrono de DB/FS/lock. Padrão de referência já no código:
`actions.py:134` (`loop.run_in_executor`), `system.py:90,160,378`
(`asyncio.to_thread`).

| Arquivo | Handler | Hoje (inline no loop) | Mudança |
| :--- | :--- | :--- | :--- |
| `adapter/routes/recovery.py:34-35` | `GET /recovery/manifest` | `run_sync()` | `await asyncio.to_thread(run_sync, …)` |
| `adapter/routes/recovery.py:45` | `POST /recovery/resolve` | dispatch inteiro (`archive_profile`, `resolve_*`, `rmtree`…) | extrair corpo para função síncrona `_resolve(body, key)` + `await asyncio.to_thread(...)` |
| `adapter/routes/recovery.py:140+` | `POST /recovery/finalize` | `run_sync()` + passos seguintes | idem |
| `adapter/routes/system.py:23-25` | `GET /system/sync` | `run_sync()` | `await asyncio.to_thread(run_sync, …)` |
| `adapter/routes/system.py:380` | `sync_sites` | `_sync_live_config()` | `await asyncio.to_thread(_sync_live_config)` |

- `except PermissionError → 409` do `resolve_anomaly` permanece no handler
  `async` (envolvendo o `to_thread`), mais o mapeamento novo da Fase 3
  (`OpLockTimeout → 409`).

---

## 4. Fase 3 — watchdog + timeout → falha e retry (nunca espera infinita)

Sem cancelamento nem timeout não há como **definir falha** e **permitir nova
tentativa** — o ABBA tornaria qualquer espera ilegítima mesmo com o guard.

### 4.1 `pwm/oplock.py`

```python
_WAIT_WARN_S = 2.0          # parametrizável p/ testes
_HOLD_WARN_S = 5.0

class OpLockTimeout(TimeoutError):
    """Não obteve profile_ops dentro do timeout — rota traduz em 409."""

@contextmanager
def profile_ops(*, timeout: float | None = None) -> Iterator[None]:
    # 1. _guard.acquire(timeout=...) -> OpLockTimeout no estouro
    # 2. flock: LOCK_NB em poll de 50 ms até deadline (timeout) ou
    #    LOCK_EX bloqueante quando timeout=None
    # 3. espera > _WAIT_WARN_S  -> log.warning("Aguardando profile_ops há %.1fs…")
    # 4. finally: LOCK_UN + hold > _HOLD_WARN_S -> log.warning(
    #    "profile_ops segurou %.1fs (%s)", duração, nome_do_caller)
    ...
```

- `timeout=None` (default) = comportamento atual — para os fluxos longos.

### 4.2 Aplicação do timeout (≈ 10 s nas rotas interativas)

| Fluxo | Timeout | Superfície |
| :--- | :--- | :--- |
| Interativas (falha → 409 → retry) | `ops_timeout=10.0` | `recovery/resolve` (`archive_profile`…), `actions` restore/retry/close |
| Apply SSE, secure-lock/logout | `None` (esperam) | `actions.py` `run_in_executor` |

- `pwm/session.py`: `archive_profile`/`lock_profile`/`unlock_profile`/
  `restore_profile` ganham `ops_timeout: float | None = None` repassado ao
  `profile_ops(timeout=...)`.
- Adapter: `except OpLockTimeout as e: raise HTTPException(409, str(e))` com
  mensagem orientando novo clique (ex.: "apply em curso — tente novamente").
- `_conn_guard`: WARN pós-aquisição > 2 s (§2.3) — visibilidade sem timeout
  (ops são curtas; espera longa = sintoma).

---

## 5. Fase 4 — logs de fase (prioritário: reconstruir o incidente sem `gdb`)

Hoje: nada loga a fase "empacotando/extraindo" — entre o warmup e o congelamento
os logs não dizem em que pé estava o sistema. Regras: **início e fim em
`INFO`** (visível no `journalctl --user -u pwa-manager`), com **duração** e
**contagem/tamanho**; reaproveitar manifestos já calculados (custo zero).

| Função (início) | Log de início (antes da operação) | Log de fim (ampliar o existente) |
| :--- | :--- | :--- |
| `lock_profile` `session.py:410` | `Empacotando perfil %s: %d arquivos, %.1f MB…` (de `_pack_manifest`/`_snapshot_dir` já no fluxo de verify) | ampliar `:459` → `Profile real criptografado: %s (%.1f MB, %.1fs)` |
| `archive_profile` `:355` | `Arquivando perfil %s…` (usa `before_pack` já calculado em `:357`) | novo: `Perfil %s arquivado → %s (%.1f MB, %.1fs)` |
| `unlock_profile` `:474` | `Extraindo perfil %s (%.1f MB)…` (tamanho do `.aes`) | ampliar `:504` → `… descriptografado: %s (%d arquivos extraídos, %.1fs)` (n do manifesto do tar) |
| `restore_profile` `:236` | `Extraindo perfil %s → %s…` | ampliar `:257` com contagem/duração |
| `secure_lock` `:546` | já tem início + total | promover `:602` debug → `info` (`Locked %s (%d/%d)`), `:610` já resume |

- Esperas/holds de `profile_ops` e `_conn_guard` (Fase 3) completam o quadro:
  `Aguardando profile_ops há Xs…` / `profile_ops segurou Xs` — WARN.
- Custo: iteração leve; **nunca** log por arquivo.
- `time.monotonic()` para durações (relógio monotônico, não `time.time`).

---

## 6. Fase 5 — prova de chave em streaming (latente, barata)

- `pwm/vault.py:267 key_opens_any_archive` usa `decrypt_profile` (RAM one-shot
  ≈ 3×N do arquivo) — trocar por `decrypt_check` (`pwm/crypto.py:208`, mesmo
  ciclo do `decrypt_profile_to_file` escrevendo em `/dev/null`).
- Semântica idêntica (`PermissionError`/`ValueError` = "não abriu"), a assinatura
  do `key_opens_all_archives` (`vault.py:311-317`) já faz exatamente isso.
- Elimina o risco de OOM remanescente na prova de `assert_key_matches_archives`.

---

## 7. Testes (Fase 6)

| Teste | Fase | O que cobre |
| :--- | :--- | :--- |
| serialização determinística | 1 | thread A dentro de `with get_connection()` (segurada por `threading.Event`); thread B precisa **esperar** e só entrar após release; `join(timeout)` → falha por timeout em vez de pendurar o pytest |
| stress open×close | 1 | 8 threads × N ciclos `with get_connection(): SELECT 1` em DB **cipher**; alarma de 30 s (pré-fix reproduzia o ABBA) |
| invariante de fechamento | 1 | conexão fechada ao sair do bloco; nova chamada reabre (nada de conexão persistente em RAM) |
| lock-order | 1 | `get_connection` nunca é reentrado por fora de `profile_ops` (asserção/uso interno; convenção documentada) |
| loop responsivo | 2 | monkeypatch de `run_sync`/resolve com `sleep(2)`; com o `client` ASGITransport (`tests/conftest.py:117`), outro endpoint responde **durante** o sleep |
| `OpLockTimeout` → 409 | 3 | outra thread segura `profile_ops`; rota interativa com `ops_timeout=0.2` → 409; apply-route com `None` segue esperando |
| caplog de espera | 3 | `_WAIT_WARN_S` parametrizado baixo → `Aguardando profile_ops` / `Aguardando _conn_guard` em WARNING |
| caplog de fases | 4 | lock/unlock/archive/restore de fixture pequeno → `Empacotando`/`Extraindo` + `em X.Xs` em INFO |
| streaming da prova | 5 | `key_opens_any_archive` em `.aes` grande não materializa RAM (spy de `decrypt_profile` não chamado; `decrypt_check` chamado) |

- Testes afetados: `test_db`, `test_fase2_db`, `test_recovery`,
  `test_phase5_resolutions`, `test_session*`, `test_sync`, `test_vault*`,
  `test_converge`/`chaos`.

---

## 8. Gates (repo)

```bash
.venv/bin/ruff check .
.venv/bin/mypy pwm adapter
.venv/bin/python -m pytest
node --check ui/components/*.js        # sem mudança de UI, só higiene
```

---

## 9. Deploy (após implementação — executado pelo usuário)

```bash
# 0. se o PID antigo ainda estiver congelado (forense encerrada):
kill -9 <pid>; systemctl --user reset-failed pwa-manager
# 1. reinstalação no venv do serviço (código rodado ≠ repo):
./scripts/install-service.sh           # reinstala + restart
```

- Verificação pós-deploy:
  - `systemctl --user status pwa-manager` + `curl -m3` em rota de status;
  - `journalctl --user -u pwa-manager -f` mostrando as fases novas
    (`Empacotando`/`Extraindo`/`Aguardando profile_ops`) — prova da Fase 4;
  - smoke: login → unlock → ativar persona → apply (SSE) **termina** com a UI
    aberta e polindo — sem freeze (regressão direta do incidente);
  - `pwm recovery --full-scan --strict` e `pwm db verify-integrity` limpos.

---

## 10. Pendências futuras (fora desta rodada)

1. **Fetch cooperativo no cliente**: o store ainda espera promessas de `fetch`
   sem timeout — se o servidor morrer fora de todo watchdog (OOM de outra
   origem), a UI fica na mesma espera indefinida. Camada cliente de defesa em
   profundidade (AbortController + retry) — decisão pendente.
2. **`to_thread` de higiene** nos blocos curtos de DB do loop
   (`personas.py`, `sites.py:38`, `actions.py:84`) — a Fase 1 já torna-os
   seguros de corrida; mover é só alinhamento ao princípio da Fase 2.
3. **Upgrade do `sqlcipher3-wheels`** caso a investigação da §2.4 encontre
   release com o fix upstream — pinagem nova + manter o guard.
4. **Thread-local connections** (modernização de performance) — só se o modelo
   de RAM/lock mudar; hoje rejeitado (§2.1).

---

## 11. Registro da execução (2026-10-15)

| Fase | O que aterrissou |
| :--- | :--- |
| 1 | `pwm/db.py`: `_conn_guard` (RLock global, ordem `_migration_lock -> _conn_guard -> _db_key_lock`, WARN > 2 s pós-aquisição) cobrindo `get_connection`, `key_opens_database`, `migrate_db_to_cipher` e `backup_db`; `pwm/sync.py run_sync` refatorado (estado do DB coletado em conexão curta; scan de FS fora do bloco). |
| 2 | `to_thread` em `recovery/manifest`, `recovery/resolve` (corpo extraído para `_resolve` síncrono), `recovery/finalize`, `system/sync` e `system/sites/sync` (`_sync_live_config`). |
| 3 | `pwm/oplock.py`: `OpLockTimeout`, `profile_ops(*, timeout=...)` (RLock com timeout + flock em poll de 50 ms até o deadline), WARN de espera > 2 s e de posse > 5 s; `ops_timeout` repassado em `lock/unlock/archive/restore_profile` (+ batches `restore_*`) e em `apply_state`/`retry_pending`; rotas interativas (recovery/resolve, actions restore/retry/close) devolvem 409 com `OpLockTimeout` — batches de restore PROPAGAM o timeout (não viram `failed`); apply SSE/secure-lock seguem `None`. |
| 4 | Logs de fase em INFO com contagem/tamanho/duração: `Empacotando`/`Arquivando`/`Extraindo` + fins ampliados (`em X.Xs`); `Locked %s (%d/%d)` promovido de debug para info. |
| 5 | `vault.key_opens_any_archive` usa `decrypt_check` (streaming p/ `/dev/null`) — nada de plaintext em RAM na prova. |
| 6 | `tests/test_abba_fix.py` (12 testes: serialização, stress cipher 8×20 com alarma de 30 s, fechamento, lock-order, loop responsivo, timeout→409 nas duas rotas, espera `None`, caplogs de espera e de fases, prova em streaming). |

- **§2.4 (investigação de upgrade)**: `sqlcipher3-wheels==0.5.7` é a ÚLTIMA
  release no PyPI; o binário embute SQLite 3.51.1. Sem release com fix upstream
  para comparar → pinagem mantida **e guard mantido** (defesa extra não
  substitui a serialização).
- Verificação de sanidade executada: `ruff check .` limpo; `mypy pwm adapter`
  só com os 2 erros pré-existentes de `pwm/addons.py` (presentes antes deste
  trabalho); `pytest` completo verde; `node --check ui/components/*.js` ok
  (sem mudança de UI).
