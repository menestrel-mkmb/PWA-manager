# Plano — output da instalação do serviço

> Status: IMPLEMENTADO. Escopo: reformular o output/fluxo de
> `scripts/install-service.sh` e as mensagens do `pwm init` que aparecem
> durante a instalação, conforme decisões registradas abaixo.

## Decisões (confirmadas)

| Tema | Decisão |
|---|---|
| Smoke test na instalação de prod | Padrão: NÃO roda. Roda apenas com a flag nova `--smoke-test` |
| Linger | Remover a etapa do installer (não habilita, não reporta) |
| Linha `origem: ... @ commit` | Remover do output do terminal; commit entra só no resumo logado no journal |
| Senhas admin/mestre | Continuam perguntando quando não há hash/cofre (único input não-defaultável) |
| Escopo de emojis | Fluxo de instalação inteiro: `install-service.sh`, `smoke-test.sh`, mensagens de `pwm init`/`crypto-test`; resto do CLI fica como está |
| Porta ocupada (modo padrão) | Kill automático do uvicorn do checkout (era a resposta default "s"); outro processo → troca de porta silenciosa (8766..8790) |

## Arquivos afetados

1. `scripts/install-service.sh` — principal
2. `pwm/cli.py` — `init()` e `crypto_test()`
3. `scripts/smoke-test.sh`
4. `pyproject.toml`
5. `tests/test_vault_v1.py`
6. `docs/reference/runtime.md`, `cmds.txt`

---

## 1. `scripts/install-service.sh`

### 1a. Sem emojis — hierarquia textual

Helpers de saída com prefixos alinhados (coluna fixa):

```bash
ok()   { echo "  ok    $1"; }
info() { echo "  info  $1"; }
warn() { echo "  aviso $1"; }   # + journal, ver 1h
fail() { echo "  erro  $1"; jlog "ERRO: $1"; exit 1; }
```

Exemplo de output alvo:

```
PWA Manager — instalacao de producao
  Requerimentos encontrados: systemd --user, python 3.11, rede pypi, firefoxpwa
  info  porta: 8765
  info  DATA_DIR: /home/user/.local/share/pwa-manager
  info  ENV_FILE: /home/user/.config/pwa-manager/.env
  ok    pwa-manager instalado
  ok    hash gravado em ... (0600)
  ok    estrutura inicializada (DB + dirs)
  ok    unit renderizada: ... (porta 8765)
  ok    servico ATIVO (http://127.0.0.1:8765)
  ok    CLI global: /home/user/.local/bin/pwm

Instalacao concluida
  servico : systemctl --user {start|stop|restart|status} pwa-manager
  ...
```

- Títulos de seção sem emoji: `PWA Manager — instalacao de producao`,
  `Instalacao concluida`.
- `🚧 Porta ocupada` → `aviso porta 8765 ocupada (pid N, uvicorn); ...`.
- Remover as linhas `🔍`, `🧪 Pos-validacao`, `🎉`.

### 1b. Flags novas

```
--custom-install   # só aqui os prompts interativos aparecem (porta/paths/symlink/kill)
--smoke-test       # roda smoke-test.sh + apply e2e (PWM_TEST_PASSWORD)
--yes | -y         # mantido como alias sem efeito (padrão já não pergunta)
```

Parsing em `usage()` e no loop de args (hoje linhas 49-64). Atualizar o
comentário-cabeçalho (linhas 2-22): novo fluxo, sem etapa de linger, smoke
apenas com flag.

### 1c. Padrões executados, não perguntados

- `prompt()` e `ask_yesno()` só leem input quando `--custom-install` +
  interativo + TTY; caso contrário retornam o default **sem imprimir** a
  linha `(auto)`.
- Porta: default → usa 8765 se livre. Ocupada:
  - listener é uvicorn (checkout dev): mata (era a resposta default "s") e
    reusa 8765;
  - outro processo: sugere a primeira livre 8766..8790 silenciosamente
    (`aviso` de uma linha).
- DATA_DIR/ENV_FILE: defaults XDG ou flags `--data-dir=`/`--env-file=`.
- Symlink `repo/data -> DATA_DIR`: default "n" (não cria) fora de
  `--custom-install`.
- Senha admin (hash ausente) e senha mestra (cofre novo): **sempre pedem**
  (via `prompt_secret` / `pwm init`), como hoje.

### 1d. Requerimentos

Preflight coleta os itens verificados em uma lista. Dois desfechos:

- Todos ok → uma linha:
  `Requerimentos encontrados: systemd --user, python 3.11, rede pypi, git, firefoxpwa`
- Faltando:
  - hard (systemd --user, python >= 3.11, rede pypi ou `--offline`/`--dev`)
    → `fail` com a remediação (como hoje);
  - soft (firefoxpwa) → informa cada um ausente com URL
    (`https://pwasforfirefox.filips.si/installation`) e o contorno
    (`Environment=PWM_SKIP_DEP_FIREFOXPWA=1` na unit) — mesmo conteúdo de
    hoje (linhas 160-168), só reorganizado.

### 1e. Instalação anterior → mensagem única

- Detectar `UPGRADE=1` **antes** de migrar: `$DATA_DIR/persona_manager.db`
  existe **ou** `$ENV_FILE` já tem `ADMIN_PASSWORD_HASH`.
- Em upgrade: migração de `repo/data` e `repo/.env` roda como hoje, mas
  **silenciosa** (sem `info "migrando..."`, sem `warn "... migracao pulada"`,
  sem `info "hash mantido"`).
- Após `pwm init` + `verify-integrity` OK, imprimir **uma** linha:

  ```
    Instalacao de atualizacao, contemplando configuracao anterior: DB,
    configuracao, metadados, arquivo env carregados com sucesso.
  ```

- Instalação fresca: linhas de status atuais (sem as de upgrade).

### 1f. Smoke test apenas com `--smoke-test`

- Padrão: após `enable --now` + `is-active`, checagem inline mínima — um
  `curl` em `http://127.0.0.1:$PORT/` registrando o código HTTP
  (`ok "API responde (HTTP <code>)"`). Nada de `smoke-test.sh`.
- `--smoke-test`: bloco de pós-validação atual (linhas 364-408) —
  `smoke-test.sh` + apply e2e com `PWM_TEST_PASSWORD` — inalterado em
  conteúdo, só sem a linha `🧪`.
- `--dev` NÃO roda smoke automaticamente (decisão: exclusivamente a flag).

### 1g. Linger removido

- Bloco 339-346 (`loginctl enable-linger`).
- Check final 410-412 (`Linger=yes`).
- Menção no cabeçalho (linha 20: `10. linger ...`).
- Efeito: o serviço nasce no login do usuário (comportamento do
  `systemd --user` sem linger); operação manual (`loginctl enable-linger`)
  segue documentada em `docs/reference/operations.md`.

### 1h. Persistência no journal

Helper:

```bash
jlog() { printf '%s\n' "$*" | systemd-cat --user -t pwa-install 2>/dev/null \
         || logger -t pwa-install "$*" || true; }
```

- `warn()` envia cada aviso ao journal no momento em que ocorre.
- `fail()` envia o erro ao journal antes do `exit 1`.
- Requerimentos faltantes (soft) também via `warn` → journal.
- Ao final, o **resumo completo** vai ao terminal **e** ao journal:
  porta, DATA_DIR, ENV_FILE, unit, shim, modo (fresca/upgrade), commit,
  requerimentos ausentes (se houver), status do serviço. Leitura:
  `journalctl --user -t pwa-install`.

### 1i. Remoção da linha de origem

- Remover `info "origem: $REPO_DIR @ $COMMIT$DIRTY"` (linha 150).
- A variável `COMMIT` continua existindo e entra no resumo do journal (1h)
  para reprodutibilidade.

---

## 2. `pwm/cli.py` — `init()` e `crypto_test()`

- **Sentinel/.aes (linha 190-194)** → frase única:

  ```
  Arquivos criptografados encontrados, você deve usar a mesma senha da
  instalação anterior; pelo zero knowledge é impossível recuperar sem ela.
  ```

- **Bloqueio (176-188)**: mantém conteúdo e exit 1; só perde `⛔`/formatação
  rich colorida de emoji → texto puro.
- **Painel `🏗️ Foundation inicializada` (linha 249)**: removido (o instalador
  já imprime `ok estrutura inicializada (DB + dirs)`; `pwm init` solo termina
  com as linhas de estado relevantes).
- Demais prints de `init`: `⏳ DB adiada ao unlock (...)`,
  `⚠️ ADMIN_PASSWORD_HASH não encontrado`, `✅ Hash gerado...`,
  `✅ .env já configurado`, `✅ Cofre criado...` → texto puro sem emoji
  (`DB adiada ao unlock (...)`, etc.).
- `crypto_test()` (252-269): `✅ Crypto round-trip OK` /
  `❌ Crypto FAILED` → `Crypto round-trip OK` / `Crypto FAILED: <e>`.
- Fora do escopo (mantidos como estão): `deps-check` (✓/✗, ExecStartPre),
  `⛔ Recusado` do gate de senha, comandos JSON-providers.

## 3. `scripts/smoke-test.sh`

- `ok()`/`fail()` com os mesmos prefixos do instalador.
- `🔍 PWA Manager Smoke Test` → `PWA Manager Smoke Test`;
  `🎉 Smoke test PASSED` → `Smoke test PASSED`.
- Check do firefoxpwa (`command -v` + `PWM_SKIP_DEP_FIREFOXPWA`) preservado
  (contrato de `tests/test_deps_check.py:94-102`).

## 4. `pyproject.toml`

- `"typer[all]>=0.9.0"` → `"typer>=0.9.0"` — elimina o
  `WARNING: typer 0.27.2 does not provide the extra 'all'` no build.
  `rich` já é dependência explícita (linha 13); nada mais muda.

## 5. Testes

- `tests/test_vault_v1.py:64` — assertion de `"Restauração detectada"` →
  `"Arquivos criptografados encontrados"`.
- `tests/test_deps_check.py` — guarda verificado: `pwm init` antes de
  `enable --now` (76-79), `command -v firefoxpwa` + URL no installer
  (82-92), smoke cita `firefoxpwa`/`PWM_SKIP_DEP_FIREFOXPWA` (94-102),
  shim `PWM_HOST_STORES:-1` (167-178). Todos permanecem verdadeiros.
- Possíveis novos guards (opcionais, no espírito dos atuais):
  - installer contém `--custom-install` e `--smoke-test`;
  - installer NÃO contém `loginctl enable-linger`;
  - installer contém `systemd-cat`/`pwa-install`.

## 6. Docs

- `docs/reference/runtime.md:41` — bandeiras: adicionar `--custom-install`,
  `--smoke-test`; smoke e apply end-to-end apenas com flag; sem linger.
- `docs/reference/runtime.md:36,113` — menções a `Linger=yes` como garantia
  do installer: reescrever (linger é operação manual).
- `cmds.txt` §2.1 (linhas ~196-253) — fluxo descrito sem etapa de linger
  "feito pelo instalador"; smoke como passo opcional.
- `docs/reference/operations.md` — já trata linger como manual; sem mudança.

## Verificação (após implementação)

1. `bash -n scripts/install-service.sh scripts/smoke-test.sh`
2. `pytest` (suite inteira)
3. `ruff check` e `mypy` (se aplicável ao escopo Python tocado)
4. Instalação real de atualização sobre a base existente: conferir mensagem
   única de upgrade, ausência de prompts, `journalctl --user -t pwa-install`
   com o resumo.

---

## Amendamentos (pós-implementação)

### A1 — Tradução para en-us e refinamento de output

- Saída de todo o fluxo (`install-service.sh`, `smoke-test.sh`, mensagens de
  `pwm init`/`crypto-test` exibidas na instalação) em **en-us**.
- Prefixos: `  [ok]    `, `  [info]  `, `  [warn]  `, `  [error] `.
- Cabeçalho: `PWA Manager — install v<versão> (<commit>)` — versão do
  `pyproject.toml` (tomllib); commit só com git, sem marcador "SUJO".
- Removidas as linhas intermediárias de porta/CLI/unit: validação virou
  `[ok] healthcheck: <unit> (status 200)` + `[ok] Web interface at <url>`.
- Sumário indentado (`  Summary`), `mode: fresh|update`, **sem** linha de
  commit (versão prevalece; commit quase irrelevante).
- Frase de restauração (em-us): "Encrypted files found: you must use the
  same master password as the previous installation; with zero knowledge,
  recovery without it is impossible."

### A2 — "DB deferred to unlock" removido por completo

SQLCipher é **sempre** cifrada em repouso — a mensagem "DB deferred to
unlock / unlock necessário antes de usar" é sempre verdadeira e inútil em
stdout **e** em log. O `try/except` do `initialize_db()` no ramo de
instalação existente agora engole silenciosamente; `db_fresh` e o import de
`DB_PATH` saíram do `init`.

### A3 — en-us no fluxo completo + abort estruturado

- Prompts do `pwm init` traduzidos:
  `Master password (creates the vault: it cannot be recovered without it)`,
  `Master password (encrypted database)` (gate), `Denied: ...`.
- `deps-check`, prints de `recovery` e logs do gate traduzidos (aparecem no
  `journalctl` derramado quando o start falha).
- **Abort com `.aes` > 0**: se `vault.json` / `key-sentinel.aes` / `.env`
  (hash admin) estiver ausente, `pwm init` aborta listando o status das
  **TRÊS** peças + `Solution:` com um bullet por peça faltante (+ escape
  hatch de start-over). `.env` ausente com cripto íntegra em TTY faz
  bootstrap com prompt (não aborta); em não-interativo aborta.
  Instalador envolve com `[error] install aborted: see the cause and
  solution above`.

### A4 — Amostras de output por fluxo

**Fresh install** (sem prompts de senha — first-run web; a senha admin/mestre
nasce na UI em `POST /api/setup/initialize`):

```
PWA Manager — install v0.1.0 (4f22ffa)
  [info]  Requirements found: systemd --user, python 3.12.3, git, pypi network, firefoxpwa
  [info]  DATA_DIR: /home/user/.local/share/pwa-manager
  [info]  ENV_FILE: /home/user/.config/pwa-manager/.env
  [info]  no admin hash yet — created in the web onboarding (first-run)
  [ok]    structure initialized (service + dirs, no secrets)
  [ok]    healthcheck: /home/user/.config/systemd/user/pwa-manager.service (status 200)
  [ok]    Web interface at http://127.0.0.1:8765
  [info]  first-run: open http://127.0.0.1:8765 to create your passwords

  Summary
  mode    : fresh
  service : systemctl --user {start|stop|restart|status} pwa-manager
  logs    : journalctl --user -u pwa-manager -f
  CLI     : /home/user/.local/bin/pwm (pwm ...)
  data    : /home/user/.local/share/pwa-manager
  secret  : /home/user/.config/pwa-manager/.env
  port    : 8765
  first-run: http://127.0.0.1:8765 (create your passwords)
```

**Update** (sem prompts; com `.aes` a linha amarela de senha mestra
antecede `.env found`):

```
PWA Manager — install v0.1.0 (4f22ffa)
  [info]  Requirements found: systemd --user, python 3.12.3, git, pypi network, firefoxpwa
  [warn]  uvicorn old process on port 8765 329491 stopped
  [info]  DATA_DIR: /home/user/.local/share/pwa-manager
  [info]  ENV_FILE: /home/user/.config/pwa-manager/.env
Encrypted files found: you must use the same master password as the previous installation; with zero knowledge, recovery without it is impossible.
.env found
  [ok]    Old installation detected, updating. Previous config: DB, service, metadata, env successfully loaded.
  [ok]    healthcheck: /home/user/.config/systemd/user/pwa-manager.service (status 200)
  [ok]    Web interface at http://127.0.0.1:8765

  Summary
  mode    : update
  service : systemctl --user {start|stop|restart|status} pwa-manager
  logs    : journalctl --user -u pwa-manager -f
  CLI     : /home/user/.local/bin/pwm (pwm ...)
  data    : /home/user/.local/share/pwa-manager
  secret  : /home/user/.config/pwa-manager/.env
  port    : 8765
```

**Abort** (todas as peças faltantes listadas + solução por peça; saída real
do `pwm init` em sandbox, seguida do wrap do instalador):

```
Locked: 2 encrypted profile(s) (.aes) found but the restore state is incomplete
  vault.json        : missing
  key-sentinel.aes  : missing
  .env              : missing (ADMIN_PASSWORD_HASH)
Solution:
  - Restore `vault.json` + `key-sentinel.aes` from the
    backup of the previous installation — zero knowledge:
    without them the `.aes` files are unrecoverable, by
    anyone, ever.
  - Restore `.env` from the backup (it only holds the
    admin password hash), or run `pwm init` in a terminal
    to set a new admin password.
  - To start over instead (discarding the `.aes`): stop
    the service, remove the data directory and run `pwm init`
    again.
  [error] install aborted: see the cause and solution above
```

Caso só o `.env` falte (cripto íntegra): mesmo formato, status
`present`/`present`/`missing` e só os bullets de `.env` + start-over.
Observação: se o start do serviço falhar depois do abort de unidade
(deps-check etc.), o instalador derrama os últimos 30 linhas do
`journalctl --user -u pwa-manager` — mensagens já em en-us.

### A5 — migração do checkout: opt-in e nunca destrutiva

Plano completo em `docs/plans/runtime-production-v2.md`. O instalador de
prod **não consome mais `repo/data`/`repo/.env` por default** — sem a
flag, ambos são ignorados com `warn` ("checkout data/ found — ignored;
production uses DATA_DIR (run with --migrate-checkout to copy)"). A flag
nova `--migrate-checkout` **copia** (`cp -a`, nunca `mv`), só em
DATA_DIR sem DB; sem flag → aviso de skip. `--keep-original` virou no-op
deprecado e a pergunta de symlink `repo/data → DATA_DIR` foi removida.
Novos guards em `tests/test_deps_check.py`:
`test_installer_migrate_checkout_is_opt_in` e
`test_installer_migrate_checkout_uses_copy_never_move` (proíbe `mv -t` e
a assinatura antiga `migrating $REPO_DATA`).
