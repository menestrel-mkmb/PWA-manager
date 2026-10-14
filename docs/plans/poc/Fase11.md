# Fase 11 — Consistência do lock, logout opcional e ocultação de presença

> Origem: auditoria de completude em três eixos pedidos (2026-09-24) e o
> incidente de perda de login do PoC (2026-09-20/24):
>
> 1. **Eixo 1 — personas em regime estático**: ~70% (funciona, mas com lacunas).
> 2. **Eixo 2 — proteção anti-hijack de cookies/logins**: ~50% (proteção era
>    indireta e havia uma **corrida que destruía o profile**).
> 3. **Eixo 3 — privacidade**: **0%**. Reinterpretado pelo usuário: privacidade
>    = *ocultar a presença do app* (persona "freela X" com Atlassian; ao
>    desativar, o app some e ninguém pergunta "por que você tem esse app").
>
> A Fase 11 fecha a causa-raiz da perda de login (F1/F2), torna opcional o
> "cifrar tudo ao encerrar" (F3), impede que o catálogo perca sites instalados
> depois do snapshot (F4) e documenta/seleciona o que a ocultação de presença
> cobre de verdade (F5).

---

## 0. Causa-raiz e evidências (forense)

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| E2-1 | **Corrida entre `lock_profile` concorrentes** — o último `encrypt_profile` sobrescreve o `.aes` completo com um pacote parcial, feito no meio do `rmtree` do outro | `data/pwm.log:797-804`: duas cifras simultâneas de `01M11QV2P2GXCRR1WWFTP0V015` com **136.069.120 B** no mesmo segundo e, na sequência, um segundo pack de **15.575.040 B** (o `.aes` final). |
| E2-2 | O padrão se repete em **todo** o lote de 13:02–13:05: 2–4 `Encrypting` do mesmo id ao mesmo tempo | `pwm.log:886-900` (`01KVKX8FFQXYES98FE3XGKV0F6` 4× com 165.621.760 B), `pwm.log:1080-1104` (`01M086P392MJA753KX6VV08R1R` 4× em 13:04:51, `01KVNDFM6JDBAR0MCG4AXJF7F9` 4× em 13:04:54). |
| E2-3 | Perda confirmada de cookies | `01M11QV2P2GXCRR1WWFTP0V015` = **Hotmart - Mandarim**: 436 arquivos / 19M, **sem** `cookies.sqlite`, sem `storage/default`, sem `webappsstore.sqlite` (vs. 136 MB no pacote). |
| E2-4 | **`chmod` não é a causa** (chute descartado) | `tarfile` com `filter="data"` faz `mode &= 0o755` **ou** `mode \|= 0o600` e ignora modo de diretórios/symlinks — nunca remove acesso do dono. |
| E2-5 | Duas perdas são **anteriores** a qualquer evento do app no log | `01KVNDFM6JDBAR0MCG4AXJF7F9` (Vercel Sameca - Camarada) e `01KVNDHTEXB9Y4ZQEVF0FBGF2C` (Neon Sameca) sem `cookies.sqlite` desde 16/09 e 12/09; o log só tem entradas 08-26, 09-02, 09-19, 09-20, 09-24. Causa não explicada pelo lock (Fase 6/7 só entrou no ar em 19–20/09). |
| E2-6 | Catálogo **não** perdeu sites | `config.json` e `config.json.pwm.bak` (criado em 11/09) têm os mesmos **87 sites**; 89 sites/92 profiles no DB. Risco latente: o backup é criado **uma única vez** (corrigo em F4). |
| — | `logins.json` **não existe em nenhum** dos 89 perfis | Login = cookies/sessão; `cookies.sqlite` presente em 85; `data/real-profiles/` vazio; 17 personas todas `enabled=1`. |

**Causa-raiz (E2):** `apply_state`, `lock_all`, toggle de persona, `retry` e
shutdown rodam em `asyncio.to_thread`/`run_in_executor` **sem serialização** —
todos passam na checagem `aes_path.exists()`, empacotam em paralelo e o último
vencedor grava um `.aes` truncado. O unlock seguinte restaurava esse `.aes`
"válido" (o GCM conferia!) sem `cookies.sqlite`.

---

## 1. Decisões de arquitetura (fechadas)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| F11-D1 | Serialização | `profile_ops()` (`pwm/oplock.py`): `threading.RLock` **+** `flock(LOCK_EX)` em `data/.op.lock`. Envolve `lock_profile`/`unlock_profile`/`restore_profile`/`archive_profile`/`secure_lock` **e** os chamadores `apply_state`, `lock_all`, `retry_pending`. |
| F11-D2 | Pacote verificado | Antes de cifrar: manifesto do disco `(nº de arquivos, bytes)`; depois: manifesto extraído do tar. Se divergirem → `ProfileIntegrityError`, **nenhum `.aes` é gravado**, plaintext intacto. Recheck do disco **pós-cifra**: se o profile mudou, `.aes` é removido e o erro sobe. |
| F11-D3 | Unlock verificado | Extração em `tmp/` + conferência do manifesto contra o conteúdo do tar. Falha → `tmp` apagado, **`.aes` preservado**, destino não tocado. Restore/archive/`secure_lock` seguem a mesma regra. |
| F11-D4 | `lock_on_logout` | **Default ligado** (comportamento histórico). Desligado: logout/shutdown **não cifram nada**, mas a sessão ainda termina (chave sai da RAM, cookie invalidado). A cifra dos perfis **inativos** no apply/toggle continua — é o anti-hijack com o PC ligado. |
| F11-D5 | Ocultação de presença | Desativar esconde **launchers** (`.desktop` → `.deskcrypt` **0600**) e **suspende o catálogo** do firefoxpwa. Metadados do manager ficam sob `data/` (**0700**). Lacunas explícitas em §6. |
| F11-D6 | Snapshot do catálogo | `config.json.pwm.bak` é a única fonte de reativação de um site suspenso. Com **nada suspenso**, o snapshot é regenerado a partir do catálogo completo (`desired`), para que sites instalados depois da 1ª escrita entrem nele antes de qualquer suspensão. |

---

## 2. F1 — Serialização de operações de profile (F11-D1)

`pwm/oplock.py`:

- `profile_ops()` — context manager: `RLock` por processo + `flock(LOCK_EX)` em
  `data/.op.lock` (reentrante; libera no `finally`).
- `_lock_path()`, `_open_fd()`, `reset_for_tests()`, `LOCK_FILENAME`.
- O `flock` cobre **processos** (CLI `pwm lock` + API) e o `RLock` cobre
  **threads** (executor do FastAPI) — eram as duas vias da corrida.

`pwm/session.py` — todo o corpo de `lock_profile`, `unlock_profile`,
`restore_profile`, `archive_profile` e `secure_lock` roda dentro de `with
profile_ops()`.

`pwm/effective.py` — `apply_state` roda inteiro dentro do guard e `lock_all`
delega para `_lock_all_locked` já sob o guard (assim `/actions/apply`,
`/personas/{id}/toggle`, `/actions/retry`, `/actions/close`, SSE
`/actions/lock` e o shutdown do adapter disputam o **mesmo** lock).

Falha de limpeza (`rmtree` lançando `OSError`) vira
`ProfileActionResult("conflict", id, "cleanup_failed")` em vez de apagar dados.

---

## 3. F2/F3 — Verificação de manifesto (F11-D2/D3)

Helpers novos em `pwm/session.py`:

| Helper | Papel |
| :--- | :--- |
| `_dir_manifest(dir)` | `(nº de arquivos+symlinks, soma de bytes)` da árvore no disco |
| `_snapshot_dir(dir)` | manifest **+ soma dos `mtime_ns`** (detecta conteúdo alterado com o mesmo tamanho) |
| `_tar_manifest(blob)` | o mesmo manifesto a partir do tar in-memory |
| `_verify_pack(blob, esperado, id)` | compara tar × disco; levanta `ProfileIntegrityError` |
| `ProfileIntegrityError` | erro de integridade (nunca sigiloso: sobe para o log/UI) |

Fluxo de `lock_profile`: snapshot → pack → snapshot de novo (mutação ⇒ erro) →
verificar tar × disco → cifrar → **recheck** do disco (mudou ⇒ apaga o `.aes`
recém-escrito) → `rmtree`.

Fluxo de `unlock_profile`: decriptar → extrair em `tmp/` → conferir
`_dir_manifest(tmp) == _tar_manifest(blob)` → só então `tmp.replace(dest)` e
apagar o `.aes`. Qualquer passo falhando **mantém o `.aes`** (única cópia).

---

## 4. F4 — `lock_on_logout` (F11-D4, eixo E1)

O usuário não quer "criptografar a criptografia": com LUKS, o cifrar-tudo ao
sair é opcional; o que importa é a cifra **enquanto o PC está ligado**.

- `adapter/routes/system.py` — `LOCK_ON_LOGOUT_KEY` + `GET/POST
  /api/settings/lock-on-logout` (padrão `install-mode`; default `True` quando
  não há estado gravado).
- `adapter/routes/actions.py` — `POST /actions/lock` só dispara `lock_all` se a
  flag estiver ligada; senão emite `complete` com `disabled: true` e **ainda**
  faz `store.wipe(session_id)` + cookie expirado.
- `adapter/main.py` — no shutdown, a flag é lida antes do lock de emergência
  (leitura falhando ⇒ **cifra**, default seguro).
- UI — `ui/components/LockOnLogoutToggle.js` (navbar), `store.lockOnLogout` /
  `setLockOnLogout`, e `runLock` distingue a mensagem "sem cifrar perfis".

---

## 5. F5 — Snapshot do catálogo regenerável (F11-D6)

`pwm/catalog.py::apply_catalog` passa a regenerar `config.json.pwm.bak` quando
`inactive` é vazio, usando `desired` (o catálogo **reativado** completo). Com
algo suspenso o backup não é tocado — é ele quem guarda os suspensos.

Guarda: `tests/test_catalog.py::test_backup_picks_up_sites_installed_after_first_snapshot`
(falhava sem o fix: APP3 sumia após suspender/reativar).

> **Fase 12 (F12-D4a)** completou a regra: mesmo com algo suspenso, cada
> entrada **que vai ser removida** entra no backup antes da remoção
> (`_extend_backup`), porque um site instalado depois do snapshot nunca esteve
> nele e a suspensão o faria sumir sem deixar rastro (incidente 24/09).

---

## 6. F6 — Ocultação de presença (F11-D5, eixo E3)

**Semântica acordada:** desativar a persona deve fazer o app (site) **sumir**
dos lugares óbvios, para não gerar perguntas. Não é screen-share técnico.

| Superfície | O que a desativação faz | Estado |
| :--- | :--- | :--- |
| Menu do DE (GNOME/KDE/Cinnamon) | `.desktop` → `.deskcrypt` + `update-desktop-database`; agora **0600** (o `Name=` não fica legível para outros usuários em `~/.local/share/applications`, que é 0755) | ✅ |
| Lista do Firefox PWA / `firefoxpwa profile list` | site removido de `config.json`; profiles esvaziados removidos (nunca o Default) — F9-D1 | ✅ |
| `config.json.pwm.bak` (fonte de reativação) | contém **todos** os sites, inclusive os suspensos → agora **0600** | ✅ novo |
| Profile em disco | vira `.aes` **0600** dentro de `data/` (**0700**); o diretório some do `~/.local/share/firefoxpwa/profiles/` | ✅ |
| Nome dos arquivos cifrados | ULID (`01M11QV…aes`), não nome de site | ✅ |
| Chave em RAM | sai no logout (`session_store.wipe`) e no shutdown; TTL da session store | ✅ |
| Metadados do manager (`data/persona_manager.db`, `data/pwm.log`) | em claro, mas sob `data/` **0700** (só o dono entra; verificado: log 0 ocorrências de senha/chave em 1524 linhas) | ⚠️ parcial |
| Persona **ativa** (histórico, cookies, processos, `ps`, caches) | inerente: o app está em uso | ❌ |
| Nome do site no `.deskcrypt` | o **arquivo** some do menu, mas o id (ULID) continua no nome | ⚠️ |
| DB/log **cifrados** | não implementado | ❌ lacuna |

**Lacunas conscientes (não implementadas):** cifrar DB/log; apagar rastros de
uso do perfil ativo; esconder o próprio gerenciador. Com LUKS, DB/log em claro
estão cobertos pelo disco cifrado; o anti-hijack com o PC ligado é feito pelo
`.aes` dos perfis.

---

## 7. Docs atualizadas nesta fase

| Doc | Correção |
| :--- | :--- |
| `docs/MacroImplementationPlan.md` | callout de status (302 testes, 87% cobertura); 30 milestones marcados; §4.2 anota o **`ExecStop` inexistente** (Fase 5); §4.3 anota a semântica real do `lock_all` + `lock_on_logout`; frase final sem o "pronto para execução". |
| `docs/Fase5.md` | §0 item 1 sem `ExecStop`; §7 tabela com **evidência real** (chaos tests, grep de senha, `pytest --cov` = 87%) e itens manuais marcados como manuais. |
| `docs/Fase2.md` | `pwm lock` descrito como está: todos os profiles gerenciados + menus + catálogo (não "perfis ativos + limpa cache + invalida sessão"). |
| `docs/Fase3.md` | amostras de `jwt.encode`/`jwt.decode` passam a usar `pwm.security.get_jwt_secret()` (Fase 6); armadilha do "segredo fraco" marcada como resolvida. |
| `docs/Fase1.md` | "Próximo Passo" sem referência a checkboxes inexistentes; estado real (87% de cobertura, **nenhuma tag criada**). |
| `docs/Fase11.md` | este documento. |

> `docs/Fase6.md` §7 continua com `⏳ Tag v1.0.0-stable — pendente de aprovação`
> — **correto**: `git tag` está vazio.

---

## 8. Estratégia de testes (guardas)

| Guarda | Arquivo |
| :--- | :--- |
| Round-trip preserva `cookies.sqlite`/`logins.json`/symlink `.parentlock` + permissões 0600/0700 | `tests/test_session_integrity.py::test_lock_unlock_roundtrip_preserves_cookies_and_logins`, `::test_restored_files_keep_owner_access` |
| Pack incompleto (pack perde `cookies.sqlite`) **não** destrói plaintext nem deixa `.aes` | `::test_lock_aborts_when_pack_drops_cookies` |
| Fonte muda no meio da cifra (Firefox abrindo) ⇒ `.aes` descartado | `::test_lock_discards_archive_when_profile_changes_during_encrypt` |
| Extração incompleta **preserva** o `.aes` | `::test_unlock_keeps_archive_when_extraction_is_incomplete` |
| 4 threads × 3 ciclos lock/unlock concorrentes sem perder arquivo (sem `profile_ops()` o teste falha) | `::test_concurrent_lock_unlock_never_loses_files` |
| 3 × `apply_state` concorrentes ⇒ archive íntegro e restaurável | `::test_concurrent_apply_state_keeps_archive_complete` |
| Desativar/reativar persona mantém cookies (cenário do usuário) | `::test_disable_enable_persona_keeps_cookies` |
| `lock_on_logout` default/roundtrip, logout sem cifra, shutdown sem cifra | `tests/test_lock_on_logout.py` (4 testes) |
| `.deskcrypt` e `.pwm.bak` em 0600 | `tests/test_desktop.py::test_hidden_launcher_is_owner_only`, `tests/test_catalog.py::test_backup_is_owner_only`, `::test_existing_backup_is_hardened` |
| Snapshot do catálogo não perde site novo | `tests/test_catalog.py::test_backup_picks_up_sites_installed_after_first_snapshot` |

---

## 9. Critérios de aceite

1. Nenhum caminho consegue cifrar/desempacotar o mesmo profile em paralelo
   (threads **e** processos); a corrida do `pwm.log:797-804` é impossível.
2. Um `.aes` só existe se o pacote bater com o disco; extração só substitui o
   profile se bater com o tar — falha preserva a última cópia boa.
3. Desativar → reativar persona mantém `cookies.sqlite`/`logins.json` byte a
   byte.
4. `lock_on_logout` desligado: logout e shutdown não cifram, sessão ainda
   termina (RAM limpa + cookie morto); padrão **ligado** mantém o comportamento
   histórico.
5. Site instalado depois do `.pwm.bak` não é perdido ao ser suspenso/reativado.
6. Launchers ocultos e o backup do catálogo legíveis só pelo dono (0600).
7. Suíte verde, `ruff`/`mypy` limpos, cobertura ≥ 85% em `pwm`.

---

## 10. Riscos e mitigações

| Risco | Mitigação |
| :--- | :--- |
| `profile_ops()` serializar tudo e deixar o apply lento | O trabalho de crypto é feito **dentro** do lock (não há paralelismo perdido que fosse seguro); progresso via `progress_cb` mantém a UI viva |
| `ProfileIntegrityError` em perfil corrompido legado | Erro por perfil, vira pendência/log; nunca apaga `.aes` |
| Flag `lock_on_logout` desligada por engano = tudo em claro ao sair | Default ligado; UI mostra "Sem cifra ao sair"; documentado como decisão explícita |
| Perdas E2-5 (Vercel/Neon) continuarem sem explicação | Não relacionadas ao lock; documentadas; se recorrerem, é sintoma de outra causa (carving/backup) |
| DB/log em claro (E3) | Sob `data/` 0700 + LUKS; cifrar DB/log é escopo futuro |

---

## 11. Status de implementação

| Item | Status | Guardas / artefatos |
| :-- | :-- | :--- |
| F1 serialização `profile_ops()` | ✅ | `pwm/oplock.py`; `pwm/session.py`; `pwm/effective.py` |
| F2 verificação no pack/cifra | ✅ | `tests/test_session_integrity.py` (4 testes de falha) |
| F3 verificação no unlock/restore | ✅ | idem |
| F4 `lock_on_logout` (API + shutdown + UI) | ✅ | `tests/test_lock_on_logout.py`; `LockOnLogoutToggle.js` |
| F5 snapshot do catálogo | ✅ | `tests/test_catalog.py::test_backup_picks_up_sites_installed_after_first_snapshot` |
| F6 ocultação de presença (0600 + tabela de lacunas) | ✅ | `tests/test_desktop.py::test_hidden_launcher_is_owner_only` |
| Docs desatualizadas | ✅ | §7 |
| E2-5 (perdas anteriores ao log) | ⏳ sem ação | §0 |

**Verificação final:** suíte completa verde, `ruff`/`mypy` limpos,
`pytest --cov=pwm` ≥ 85% (87% em 2026-09-24).
