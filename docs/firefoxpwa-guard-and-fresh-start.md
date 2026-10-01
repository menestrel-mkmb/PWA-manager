# Guard do runtime firefoxpwa + fresh-start + modal de sessão expirada

> Origem: pedido do usuário (2026-09-29), três pedidos encadeados:
> **(a)** existe alguma barreira que evite subir o manager quando o runtime
> **firefoxpwa** (PWAsForFirefox) não está instalado? → resposta: **não**;
> **(b)** lista de comandos de **fresh start** para instalar num usuário novo
> e num computador novo;
> **(c)** *addendum* do mesmo dia: **modal de expiração de sessão** — hoje a
> falha 401 aparece só como linha vermelha no log e o usuário fica configurando
> sem perceber; quer um modal **"Sua sessão expirou / Por favor, entre
> novamente"** que, ao clicar em **OK**, volte para a tela de senha.
>
> Escopo fechado com o usuário (2026-09-29): guarda em **hard block**
> (não sobe sem o binário) **+** aviso no preflight do installer **+**
> campo na API + banner na UI **+** checagem no smoke-test; o gap do
> `pwm init` é **corrigido no installer** (auto); a lista de fresh start vira
> `docs/fresh-start.md`, **distribuição-agnóstica**; e o **modal de sessão
> expirada** (Parte C) puramente no frontend.
>
> Status: **executado (2026-09-29)** — G1–G13 implementados · T1–T16 verdes ·
> `ruff` · `mypy pwm adapter` · `pytest` (332) · `bash -n` ·
> `systemd-analyze --user verify` limpos. **Pendente:** push (FG-14) e os
> testes manuais T10/T11/T12.

---

## 0. Estado atual e evidências (só-leitura, máquina real 2026-09-29)

### 0.1 O guarda existe? **Não — nenhuma camada checa**

| ID | Camada | Achado | Evidência |
| :-- | :--- | :--- | :--- |
| FG-1 | Resolução do binário | `shutil.which("firefoxpwa")` → `None`, engolido | `pwm/firefoxpwa.py:60-61` (`cli_path`), `:70-72` (`if not exe: return None`), `:81-85` (`OSError`/`TimeoutExpired`/`returncode != 0` → `log.warning` + `None`) |
| FG-2 | Chamadores reais | `cli_path()`/`list_profiles_cli()` **não têm nenhum chamador de produção** — só `tests/test_firefoxpwa.py:53,56,63,64,72,74` | grep `cli_path\|list_profiles_cli` em `pwm/` + `adapter/` → só a definição. O app **nunca executa** o binário: lê/grava `config.json` e `profiles/` |
| FG-3 | Pre flight do installer | **zero** ocorrências de `firefoxpwa` no arquivo | `scripts/install-service.sh:132-154` checa só `systemctl` (`:135-136`), `python ≥ 3.11` (`:140-141`), git (`:143-149`), pypi (`:151-153`), porta (`:156+`) |
| FG-4 | Smoke test | **zero** ocorrências de `firefoxpwa` | `scripts/smoke-test.sh` → service (`:58`), API (`:65`), DB (`:71`), crypto (`:75`), UI (`:79`), journal (`:83-91`) |
| FG-5 | Unit / `ExecStartPre` | binário-agnóstico | `systemd/pwa-manager.service:37-38` → `pwm recovery --full-scan --strict` + `pwm db verify-integrity`. As menções a firefoxpwa (`:64,69,72`) são `ReadWritePaths` de **diretórios**, com `-` = ignorado se ausente |
| FG-6 | Boot do adapter | tudo best-effort | `adapter/main.py:29-30,37-38,48-49,57-58` → `except Exception` + `print("⚠️ …")`; `:66-88` watcher `except Exception: pass`. Nunca derruba o server |
| FG-7 | API | sem campo de dependência | `adapter/routes/system.py:402-409` `/status` devolve só `reconcile_pending` + `pending`. Não há `/health` nem `/ready` |
| FG-8 | UI | banner nenhum para isso | `ui/components/Dashboard.js:78-83` só tem o banner de reconciliação (F10-D4) |
| FG-9 | Docs | requisitos não citam o runtime | `cmds.txt:5-9` lista só Python ≥3.11 (+ jq opcional); não existe `README*` no repo |

### 0.2 O que acontece hoje sem firefoxpwa (modo silencioso)

| ID | Sintoma | Evidência |
| :-- | :--- | :--- |
| FG-10 | Serviço sobe **verde**, smoke **PASSA**, UI carrega | FG-3/FG-4/FG-5/FG-6 — nenhuma camada falha |
| FG-11 | Sync/Apply viram **no-op** silencioso | `pwm/catalog.py:63-65` `if not path: return None` (escrita de catálogo descartada) · `pwm/sync.py:112-113` `if fw_config_path:` → detecção de stale-site pulada · `pwm/effective.py:384,484` "catálogo é best-effort" |
| FG-12 | Único retorno ao usuário é sobre o **arquivo**, não o binário | `adapter/routes/system.py:230-232` `{"error": "config.json do firefoxpwa não encontrado"}` |
| FG-13 | Mesma classe de falha do `RP-6` | `docs/runtime-production.md:24` — falha silenciosa sob hardening; aqui é dependência ausente em vez de write negado |

### 0.3 Fresh start: 3 bloqueios achados

| ID | Bloqueio | Evidência |
| :-- | :--- | :--- |
| FG-14 | **Código não está no remote** — `feat/runtime-production` está 2 commits à frente e carrega **todo** o runtime de produção | `git log --oneline origin/docs/fase-11..HEAD` → `640cec6`, `d8233ec`; `git ls-tree origin/main` → só `docs/`. Diff: `scripts/dev.sh` (novo), `install-service.sh` +366/−31, `smoke-test.sh` +37, `cmds.txt` +56, `systemd/pwa-manager.service` +45, `pyproject.toml` (wheel), `ui/lib/api.js` (same-origin) |
| FG-15 | **`pwm init` obrigatório antes do installer** — e não está em lugar nenhum | `data/` e `.env` são gitignored (`.gitignore:3-4`) → clone fresco não tem DB → `ExecStartPre` `pwm recovery --strict` → `pwm/recovery.py:41` `db_ok = DB_PATH.exists() and size > 0` → `:128-130` `if strict and not db_ok: raise SystemExit(1)` → `install-service.sh:302-307` `fail "servico nao subiu"`. O installer **não** tem nenhuma chamada a `init` (grep) — mas **cria o `.env` sozinho** (`:271-285`) |
| FG-16 | **Instalação do firefoxpwa não documentada** | grep em `docs/`, `cmds.txt`, `scripts/` → zero comandos de install (deb/rpm/cargo/flatpak) |

> Verificado na máquina atual (existe, mas não prova nada para a máquina nova):
> `command -v firefoxpwa` → `/usr/bin/firefoxpwa`; `~/.local/share/firefoxpwa/`
> tem `config.json`, `profiles/`, `runtime/`.

### 0.4 Expiração de sessão: por que o usuário só percebe depois

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| FG-17 | **TTL curto e duplo**: JWT 15 min no login, key-store 15 min no unlock | `adapter/routes/auth.py:16-17` `JWT_TTL_MINUTES = 15` / `COOKIE_MAX_AGE_SECONDS = 900`; `pwm/config.py:44` `session_ttl_seconds: int = 900`; `adapter/dependencies.py:17`. Cookie: `httponly=True`, `samesite="strict"`, `max_age=900`, `secure=False` (`auth.py:72-80`) |
| FG-18 | **401 é o único retorno** em 4 variantes de `detail` | `adapter/dependencies.py:30` `"Não autenticado"` (sem cookie) · `:46-47` `"Sessão expirada"` (JWT `exp` passou) · `:50-51`/`:54-55` `"Token inválido"` · `:62` `"Chave não derivada para esta sessão"`. **403** separado: `:70` `"Chave mestre não disponível. Faça unlock."` |
| FG-19 | **`api.js` perde o status** — o chamador não distingue 401 de 500 | `ui/lib/api.js:33-36` `throw new Error(error.detail \|\| \`HTTP ${resp.status}\`)` — só a string viaja; não há `err.status` nem ramo de 401 |
| FG-20 | **Não existe sinal de "não autorizado"** na UI | grep `401` em `ui/` → zero. `emitLog` (`api.js:38-46`) dispara no `finally` com `ok: status < 400`, mas só alimenta o ActionLog (`dashboard.js:65-68`) |
| FG-21 | **`streamSSE` é um 2º caminho sem instrumentação** | `ui/lib/api.js:60-70` → `if (!resp.ok ...) throw new Error(\`HTTP ${resp.status}\`)`; descarta o body e **nem passa pelo `emitLog`** → `dashboard.js:380,386` mostra `Erro no lock: HTTP 401` |
| FG-22 | **Nada reencaminha para o login** | `ui/stores/auth.js:8` `const state = ref("login")` — só `login()`/`unlock()`/`onLockComplete()` mudam `state`; nenhum handler de falha de auth. `ui/app.js:17-21` só troca por `<component :is="auth.currentView" />` |
| FG-23 | **Sintoma exato do usuário**: linha vermelha crua no log | `ui/components/ActionLog.js:31-33` `:class="entry.ok ? 'text-info' : 'text-danger'"` → `GET /personas → 401`, sem explicação |
| FG-24 | Pior: **`addLog` de erro sai VERDE** (hardcoded `ok: true`) | `ui/stores/dashboard.js:69-79` fixa `ok: true` (`:75`) → `addLog(\`Falha ao criar persona: ${e.message}\`)` (`:189`) renderiza `text-success` mesmo com payload `"Sessão expirada"` |
| FG-25 | Vários 401 são **engolidos** e nem chegam ao log | `dashboard.js:136-138` três `.catch(() => …)`; `auth.js:48` `Api.get("/recovery/manifest").catch(() => null)`; `UnlockView.js:21` `.catch(() => {})` |
| FG-26 | `store.error` é setado e **nunca exibido** | `dashboard.js:130,157-159` → grep `store.error` em `ui/` em templates = **zero**. No meio de sessão, `load()` (`Promise.all`, `:132-138`) rejeita e o Dashboard fica **stale em silêncio** |
| FG-27 | Sem polling/keepalive → só descobre na **próxima ação** | único intervalo é o cooldown do `PendingPanel.js:39` e o TTL de toast do `dashboard.js:30`. Nada verifica o cookie proativamente |
| FG-28 | A lacuna já está **documentada** como "fluxo normal" | `docs/troubleshooting.md:37-42` → `## UI mostra "Sessão expirada" repetidamente` → TTL 15 min, re-login esperado |
| FG-29 | **Não há teste de JWT expirado** | `tests/` não constrói token com `exp` no passado; `tests/test_auth_flow.py:19-27` só fixa `max-age=900` no cookie |
| FG-30 | Não há `/logout` nem endpoint de probe de sessão | rotas: `auth.py` tem só `/login` e `/unlock`; "logout" é `POST /api/actions/lock` (SSE, `actions.py:172`) que apaga o cookie (`actions.py:14,255`) |

---

## 1. Decisões (fechadas com o usuário, 2026-09-29)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| FG-D1 | Onde mora a guarda | **5 pontos**: hard block na unit + preflight warn no installer + campo na API + banner na UI + check no smoke-test. O aviso no *boot* (jornal) vem de graça do hard block (`ExecStartPre` que falha escreve no journal) |
| FG-D2 | O que bloqueia | **Só o binário** (`shutil.which("firefoxpwa")`). `config.json` ausente = **warn**, porque é criado no primeiro uso do firefoxpwa e não deve impedir o start |
| FG-D3 | Escape hatch | `PWM_SKIP_DEP_FIREFOXPWA=1` lido de **`os.environ` direto**, nunca do `Settings` (`config.py:46` `extra="forbid"` → chave desconhecida derruba o boot, `RP-10`) |
| FG-D4 | Gap do `pwm init` | **Auto no installer** — rodar `"$VENV_BIN/pwm" init` logo após o bloco de senha (`:285`); hash já existe → não interativo, `initialize_db()` idempotente. Instalação fresca vira **1 comando** |
| FG-D5 | Doc de fresh start | `docs/fresh-start.md`, **distribuição-agnóstica** (só requisitos genéricos + link oficial do PWAsForFirefox) |
| FG-D6 | Pré-requisito de código | **Push de `feat/runtime-production`** antes de qualquer teste em máquina nova (FG-14) |
| FG-D7 | Gatilho do modal | **HTTP 401 em qualquer chamada**, exceto `POST /auth/login` (senha errada ≠ sessão expirada). Sem analisar a string do `detail` — as 4 variantes (`FG-18`) significam a mesma coisa para o usuário: cookie morto |
| FG-D8 | **Não** abrir modal no 403 | `403 "Chave mestre não disponível"` (`dependencies.py:70`) = sessão viva, key ausente → caminho atual (unlock). Fora do escopo desta rodada |
| FG-D9 | Quando o estado muda | Só **no OK do modal**. O `Dashboard` fica montado atrás do backdrop; ao clicar OK → `auth.state = "login"` (LoginView), `sessionExpired = false`, `errorMessage` limpo |
| FG-D10 | Mount point | `ui/app.js` raiz (ao lado de `<component :is>`), **não** dentro de `Dashboard.js` — precisa sobreviver à troca de view e ficar acessível a partir de qualquer estado |
| FG-D11 | Backend | **Zero mudança.** TTL, cookie e mensagens continuam como estão; só o frontend passa a reagir ao 401 |
| FG-D12 | Idempotência | 3 requests do `load()` falham em paralelo → modal abre **uma vez** (`sessionExpired` já `true` → no-op) |

---

## 2. Parte A — guarda do runtime firefoxpwa

Ordem de implementação: **G1 → G2 → G3 → G4 → G5** (G1 é pré-requisito: os
outros quatro só existem porque o comando existe).

### G1 · `pwm deps-check` (novo comando de CLI)

Arquivo: `pwm/cli.py` (ao lado de `crypto-test`, `:54`).

```python
@app.command(name="deps-check")
def deps_check():
    """Verifica dependências externas obrigatórias (firefoxpwa runtime)."""
    if os.environ.get("PWM_SKIP_DEP_FIREFOXPWA") == "1":
        console.print("[yellow]⚠️  deps-check pulado (PWM_SKIP_DEP_FIREFOXPWA=1)[/]")
        return
    if shutil.which("firefoxpwa") is None:
        console.print("[red]✗ firefoxpwa não encontrado no PATH[/]")
        console.print("  Instale o PWAsForFirefox: https://pwasforfirefox.filips.si/installation")
        raise typer.Exit(1)
    # config.json = warn, nunca bloqueia (FG-D2)
    if firefoxpwa.find_config_path() is None:
        console.print("[yellow]⚠️  config.json do firefoxpwa ainda não existe (ok na 1ª execução)[/]")
    console.print("[green]✓ firefoxpwa ok[/]")
```

- Reaproveita `firefoxpwa.find_config_path()` (`pwm/firefoxpwa.py:18`) e não
  inventa path novo.
- `PWM_SKIP_DEP_FIREFOXPWA` lido de `os.environ` (**FG-D3**).

### G2 · Hard block na unit

Arquivo: `systemd/pwa-manager.service:37` — virar o **primeiro** `ExecStartPre`
(motivo rápido e legível aparece antes de recovery/db):

```ini
ExecStartPre=@@VENV_BIN@@/pwm deps-check
ExecStartPre=@@VENV_BIN@@/pwm recovery --full-scan --strict
ExecStartPre=@@VENV_BIN@@/pwm db verify-integrity
```

- systemd aborta o start no 1º `ExecStartPre` que falha → o serviço **não sobe**
  e a mensagem + URL caem no `journalctl --user -u pwa-manager`.
- Dependente de `@@VENV_BIN@@` já existir (renderização do installer).

### G3 · Aviso no preflight do installer + mensagem de falha útil

Arquivo: `scripts/install-service.sh`.

1. Logo após o check de rede (`:151-153`), dentro do preflight (`:132`):

   ```bash
   if ! command -v firefoxpwa >/dev/null; then
     warn "firefoxpwa (PWAsForFirefox) nao encontrado — o servico NAO vai subir sem ele"
     info "instale: https://pwasforfirefox.filips.si/installation"
     info "(contorno: PWM_SKIP_DEP_FIREFOXPWA=1 na unit)"
   fi
   ```

2. No caminho de falha de start (`:302-307`), reconhecer a causa para não morrer
   com `servico nao subiu` cru:

   ```bash
   if journalctl --user -u pwa-manager.service -n 30 --no-pager 2>/dev/null \
        | grep -q "firefoxpwa não encontrado"; then
     fail "servico nao subiu: runtime firefoxpwa ausente → https://pwasforfirefox.filips.si/installation"
   fi
   ```

### G4 · Campo na API + banner na UI

| Arquivo | Mudança |
| :-- | :--- |
| `adapter/routes/system.py:406-409` | acrescentar `"firefoxpwa_ok": bool(firefoxpwa.cli_path())` (importar `cli_path` de `pwm.firefoxpwa`; o import já é local/barato) |
| `ui/stores/dashboard.js:20` | `const firefoxpwaOk = ref(true);` |
| `ui/stores/dashboard.js:138` | `.catch(() => ({ reconcile_pending: false, firefoxpwa_ok: true }))` — default `true` para não alarmar no dev sem o binário |
| `ui/stores/dashboard.js:145` | `firefoxpwaOk.value = st.firefoxpwa_ok !== false;` |
| `ui/stores/dashboard.js:413` | exportar `firefoxpwaOk` no retorno do store |
| `ui/components/Dashboard.js` | banner novo **acima** do de reconciliação (`:78`), espelhando o padrão já existente |

Template sugerido (mesmo idioma visual do banner F10-D4):

```html
<!-- FG: runtime do Firefox PWA ausente -->
<div v-if="!store.firefoxpwaOk"
     class="alert alert-danger rounded-0 mb-0 py-2 px-3 d-flex align-items-center gap-2">
  <i class="bi bi-exclamation-triangle-fill"></i>
  <span class="flex-grow-1">
    Runtime do Firefox PWA (firefoxpwa) não encontrado — Sync/Apply não funcionam.
    <a href="https://pwasforfirefox.filips.si/installation" target="_blank" rel="noopener">Instalar PWAsForFirefox</a>
  </span>
</div>
```

- `/status` é protegido por `Depends(get_aes_key)` (`system.py:402`) → banner só
  aparece logado, como os demais.

### G5 · Checagem no smoke-test

Arquivo: `scripts/smoke-test.sh`, logo **depois** do bloco `service active`
(`:58-63`):

```bash
# 1.5 Runtime firefoxpwa presente (hard dependency — ver docs/firefoxpwa-guard-and-fresh-start.md)
if [ "${PWM_SKIP_DEP_FIREFOXPWA:-0}" = "1" ]; then
  echo "  ℹ️  firefoxpwa check pulado (PWM_SKIP_DEP_FIREFOXPWA)"
elif command -v firefoxpwa >/dev/null; then
  ok "firefoxpwa runtime presente ($(command -v firefoxpwa))"
else
  fail "firefoxpwa ausente — https://pwasforfirefox.filips.si/installation"
fi
```

---

## 3. Parte B — fresh start (usuário novo + máquina nova)

### G6 · Installer auto-cria o DB (fecha FG-15)

Arquivo: `scripts/install-service.sh`, inserir **entre** o bloco de senha
(`:285`, fim do `fi`) e o bloco `unit + start` (`:287`):

```bash
# ------------------------------------------------- inicializacao (fresca) ---
# DB e diretorios; idempotente (hash acima ja existe → nao interativo).
# Sem isto o ExecStartPre --strict aborta (pwm/recovery.py:41,128-130)
# e o installer morre em "servico nao subiu".
"$VENV_BIN/pwm" init || fail "pwm init falhou"
ok "estrutura inicializada (DB + dirs)"
```

- **Depois** da migração (`:211-236`) → um `repo/data/` migrado é preservado
  (`initialize_db` é idempotente).
- `PWM_DATA_DIR`/`PWM_ENV_FILE` já exportados (`:203-204`) → `init` opera no
  mesmo alvo do serviço.
- `--dev` funciona (usa `$REPO_DIR/.venv/bin`).

### G7 · `docs/fresh-start.md` (novo)

Conteúdo planejado (distribuição-agnóstica, `FG-D5`):

```
# Fresh start — máquina nova / usuário novo

## 0. Pré-requisitos (genéricos)
   - Linux com systemd + sessão de usuário (systemctl --user, loginctl)
   - Python >= 3.11   · git   · curl
   - opcionais: jq (validate_phase1/2), desktop-file-utils (reload de menu)
## 1. Código
   git clone <url> && cd PWA-manager
   ⚠  exige feat/runtime-production no remote (FG-14)
## 2. Runtime firefoxpwa (PWAsForFirefox)
   - binário nativo + extensão no Firefox + `firefoxpwa runtime install`
   - verifique: command -v firefoxpwa && firefoxpwa profile list
   - doc oficial: https://pwasforfirefox.filips.si/installation
   - SEM ele o serviço não sobe (hard block) — é proposital
## 3. Instalação de produção (1 comando; cria DB + senha + unit + linger + shim)
   ./scripts/install-service.sh            # interativo (porta/senha/paths)
   ./scripts/install-service.sh --yes      # só com ADMIN_PASSWORD_HASH pré-existente
   flags: --dev · --offline (--wheelhouse) · --uninstall · --keep-original
          --port= --data-dir= --env-file=
## 4. Verificação
   systemctl --user status pwa-manager
   loginctl show-user "$USER" -p Linger
   systemd-analyze --user verify ~/.config/systemd/user/pwa-manager.service
   PWM_TEST_PASSWORD='<admin>' ./scripts/smoke-test.sh
   ~/.local/bin/pwm db verify-integrity
## 5. Operação diária / dev
   systemctl --user {start|stop|restart|status} pwa-manager
   journalctl --user -u pwa-manager -f
   PWM_PORT=8770 ./scripts/dev.sh
## 6. Qualidade
   pytest · ruff check . · mypy pwm/
```

> **Fora do fresh start:** `scripts/validate_phase1.sh` é **destrutivo**
> (`rm -rf data .env /tmp/pwm-*`, gated só por `PWM_ALLOW_RESET=1` em
> `scripts/validate_phase1.sh:4-16`) — nunca rodar contra dados de produção.

### G8 · Sincronia de docs

| Arquivo | Mudança |
| :-- | :--- |
| `cmds.txt:5-9` | requisitos += `firefoxpwa (PWAsForFirefox)` + linha de verificação |
| `cmds.txt` §2.1 | linkar `docs/fresh-start.md`; acrescentar `pwm deps-check` e `PWM_SKIP_DEP_FIREFOXPWA` |
| `docs/runtime-production.md:186-187` | preflight do passo 1 += firefoxpwa |
| `docs/runtime-production.md` §10 | checklist += G1–G13 |
| `docs/troubleshooting.md:37-42` | seção "Sessão expirada" → agora descreve o modal + `PWM_SKIP_DEP_FIREFOXPWA` fica no item de `deps-check` |
| `docs/troubleshooting.md` | item "serviço não soba / `deps-check` falhou" com a URL |

---

## 4. Parte C — modal de expiração de sessão (G9–G13)

Objetivo (pedido literal do usuário): quando a sessão expirar, um modal diz
**"Sua sessão expirou" / "Por favor, entre novamente"**; ao clicar em **OK**,
volta para a tela de senha. Nada de ficar configurando e só perceber depois
(`FG-23`…`FG-26`).

Ordem: **G9 → G10 → G11 → G12** (G9 é pré-requisito: sem o sinal, não há
o que o modal ouça). G13 é opcional.

### G9 · `ui/lib/api.js` — dar status ao erro + emitir sinal de sessão expirada

Duas mudanças no mesmo arquivo.

**1. Anexar o status ao erro lançado** (`:33-36`), para o `catch` de qualquer
chamador distinguir 401 de 500:

```js
if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: resp.statusText }));
    const err = new Error(error.detail || `HTTP ${resp.status}`);
    err.status = resp.status;          // NOVO
    err.detail = error.detail;         // NOVO
    throw err;
}
```

**2. Sinal dedicado de sessão expirada**, espelhando o barramento já existente
de log (`:12-19`):

```js
const authListeners = new Set();
function emitSessionExpired() { authListeners.forEach(fn => fn()); }
export function onSessionExpired(cb) {
    authListeners.add(cb);
    return () => authListeners.delete(cb);
}

// dentro de request(), antes do throw, e igual em streamSSE():
function maybeSessionExpired(path, status) {
    // 401 = cookie morto. Exceção: senha errada no login NÃO é expiração.
    if (status === 401 && !path.startsWith("/auth/login")) emitSessionExpired();
}
```

- `request()` → chamar `maybeSessionExpired(path, resp.status)` no ramo `!resp.ok`.
- `streamSSE()` (`:60-70`) → **também** (é o caminho que hoje nem passa pelo
  `emitLog`, `FG-21`; é por ele que vêm `apply`/`lock`/`close`).
- Excluir `/auth/login` (`FG-D7`).

> ⚠️ **Restrição de teste**: `tests/test_ui_static.py:16-27` exige
> **exatamente 1** ocorrência de `http://127.0.0.1:8765/api` e a presença do
> ramo `=== "5173"`. Não mexer no topo do arquivo.

### G10 · `ui/stores/auth.js` — estado + assinatura

Novo ref + dois métodos, exportados (`:69-72`):

```js
const sessionExpired = ref(false);

function onSessionExpiredSignal() {
    if (state.value === "login") return;   // já está no login: nada a avisar
    if (sessionExpired.value) return;      // idempotente (FG-D12)
    sessionExpired.value = true;           // estado só muda no OK (FG-D9)
}
function ackSessionExpired() {
    sessionExpired.value = false;
    errorMessage.value = "";
    state.value = "login";                 // volta para a tela de senha
}

onSessionExpired(onSessionExpiredSignal);  // assinatura no topo do store
```

- `auth.js` **já importa** `Api, onLog` de `../lib/api.js` (`:4`) → adicionar
  `onSessionExpired` à mesma linha. Sem circular import (`api.js` não importa
  store nenhum).
- Não mexer em `login()`/`unlock()`/`currentView`.

### G11 · `ui/components/SessionExpiredModal.js` (novo) + montagem

Componente novo espelhando `ui/components/PendingPanel.js:98-141` (único modal
real do projeto — Bootstrap **CSS only**, `ui/index.html:19-20`; não há
`bootstrap.bundle`, por isso as classes `pwm-modal-*` são manuais).

```js
// SessionExpiredModal: avisa expiração e reencaminha pro login
import { useAuthStore } from "../stores/auth.js";

export default {
    name: "SessionExpiredModal",
    setup() {
        const auth = useAuthStore();
        return { auth };
    },
    template: `
      <div v-if="auth.sessionExpired" class="pwm-modal-backdrop">
        <div class="pwm-modal" style="width: min(420px, 92vw)">
          <div class="pwm-modal-header">
            <span><i class="bi bi-clock-history me-2"></i>Sessão expirada</span>
          </div>
          <div class="pwm-modal-body text-center py-4">
            <p class="mb-1 fw-semibold">Sua sessão expirou</p>
            <p class="mb-0 text-secondary">Por favor, entre novamente</p>
          </div>
          <div class="pwm-modal-footer justify-content-center">
            <button class="btn btn-primary" @click="auth.ackSessionExpired()">OK</button>
          </div>
        </div>
      </div>
    `,
};
```

Ponto-chave do fluxo: **só o `OK` troca de estado** (`FG-D9`) — enquanto isso
o backdrop (`inset: 0`, `z-index: 1050`, `ui/index.html:73-75`) cobre a tela
inteira e bloqueia cliques no Dashboard.

Fiação:

| Arquivo | Mudança |
| :-- | :--- |
| `ui/app.js:10` | `import SessionExpiredModal from "./components/SessionExpiredModal.js";` |
| `ui/app.js:12` | adicionar `SessionExpiredModal` ao objeto `components` |
| `ui/app.js:17-21` | `<SessionExpiredModal />` **depois** de `<component :is="auth.currentView" />` no template |
| `ui/index.html:114-126` | acrescentar `<script type="module" src="./components/SessionExpiredModal.js"></script>` (padrão dos 12 já listados) |

### G12 · Testes (entram na §5 como T13–T16)

| # | O quê | Como |
| :-- | :--- | :--- |
| T13 | `api.js` tem sinal de 401 | extensão de `tests/test_ui_static.py` (ler `src`): asserta `onSessionExpired` + `err.status = resp.status` + que o ramo `5173` e a contagem `== 1` de `http://127.0.0.1:8765/api` continuam válidos |
| T14 | **JWT expirado → 401 `"Sessão expirada"`** (hoje **não** testado, `FG-29`) | em `tests/test_auth_flow.py`: `jwt.encode({sub, exp: passado}, get_jwt_secret())` → cookie → `GET /api/personas` → `401` + `resp.json()["detail"] == "Sessão expirada"` (template: `tests/test_security.py:47-56`) |
| T15 | Modal registrado na raiz | asserta estática de que `ui/app.js` importa e monta `SessionExpiredModal` (padrão `test_ui_static.py`) |
| T16 | Texto pedido existe | asserta `"Sua sessão expirou"` e `"Por favor, entre novamente"` no componente + `ackSessionExpired` no store |

### G13 · (opcional) `addLog` de erro em vermelho — fecha `FG-24`

`ui/stores/dashboard.js:69-79` fixa `ok: true` (`:75`) → "Falha ao criar
persona: Sessão expirada" sai **verde**. Corrigir para `ok: !isError` nos
`catch` (`:189`, `:254`, `:385`, …). Independente do modal, mas é parte do
mesmo sintoma ("só percebe depois"). Recomendado; se quiser escopo mínimo,
fica de fora sem quebrar nada.

---

## 5. Testes e verificação

| # | O quê | Como |
| :-- | :--- | :--- |
| T1 | `deps-check` exit 1 sem binário | novo `tests/test_deps_check.py` (ou em `tests/test_cli.py`): `monkeypatch.setattr(shutil, "which", lambda *_: None)` → `result.exit_code == 1` |
| T2 | `deps-check` exit 0 com binário | mesmo, `which` → `"/usr/bin/firefoxpwa"` → exit 0 |
| T3 | escape hatch | `monkeypatch.setenv("PWM_SKIP_DEP_FIREFOXPWA", "1")` + `which → None` → exit 0 |
| T4 | `config.json` ausente só avisa | `find_config_path → None` + binário ok → exit 0 com warning |
| T5 | `/api/system/status` expõe `firefoxpwa_ok` | padrão de `tests/test_phase4_api.py` |
| T6 | banner na UI | asserção estática (padrão de `tests/test_ui_static.py`) de que `Dashboard.js` referencia `firefoxpwaOk` |
| T7 | installer: `pwm init` presente antes do start | grep/guard no script (heir de FG-15) |
| T8 | lint/tipo/suite | `ruff check .` · `mypy pwm/` · `pytest` |
| T9 | unit válida | `systemd-analyze --user verify systemd/pwa-manager.service` |
| T10 | hard block real | com `firefoxpwa` fora do PATH (PATH alterado) → `systemctl --user start` falha + mensagem no journal |
| T11 | smoke-test | `./scripts/smoke-test.sh` verde com runtime; vermelho sem |
| T12 | fresh start ponta a ponta | usuário novo real: clone → installer → §4 de `docs/fresh-start.md` (valida G6 ao mesmo tempo) |

**T13–T16 — modal de sessão expirada:** tabela completa no **§4, G12**
(T13 sinal 401 no `api.js` · T14 JWT expirado → 401 `"Sessão expirada"` ·
T15 modal registrado na raiz · T16 textos pedidos + `ackSessionExpired`).

---

## 6. Riscos e notas

| Risco | Mitigação |
| :-- | :-- |
| Hard block impede usar o manager **só** para ver/desbloquear dados | escape hatch `PWM_SKIP_DEP_FIREFOXPWA=1` na unit (FG-D3); documentado no troubleshooting |
| Usuário instala o manager **antes** do firefoxpwa (ordem natural) | preflight warn com a URL (G3) + banner na UI (G4) + mensagem de falha específica no start (G3.2) |
| `PWM_SKIP_DEP_FIREFOXPWA` no `.env` derruba o boot (`extra="forbid"`, RP-10) | ler só de `os.environ`; **nunca** documentar como chave de `.env` — só como `Environment=` da unit |
| Smoke-test vira vermelho em caixa sem firefoxpwa | é o comportamento pedido (hard block); `PWM_SKIP_DEP_FIREFOXPWA=1` respeitado no check também |
| `pwm init` no installer mexe em DB existente | `initialize_db()` idempotente e roda **depois** da migração; só cria se faltar |
| Fresh start falha porque o código não está no remote | FG-14 → **push de `feat/runtime-production` é passo 0** do doc (FG-D6) |
| Binário em path não-padrão (`~/.cargo/bin`, Flatpak) | `shutil.which` respeita o PATH da sessão do systemd; se não resolver, o escape hatch cobre. Path fixo via config = fora do escopo |
| 3 requests do `load()` falham juntos → modal duplicado | `sessionExpired` idempotente (`FG-D12`); o sinal é emitido no `api.js` **antes** do throw, então funciona mesmo quando o chamador engole o erro (`.catch(() => …)` de `FG-25`) |
| Senha errada no login abriria o modal por engano | `maybeSessionExpired` **exclui** paths `/auth/login` (`FG-D7`) |
| Toaster (`z-index: 1080`) fica **acima** do backdrop (`1050`) | aceito — toasts somem sozinhos e o modal é modal de verdade (bloqueia cliques); se incomodar, subir `.pwm-modal-backdrop` para `1070` (`ui/index.html:73`) |
| Usuário com `403 "Chave mestre não disponível"` continua sem caminho | decidido como fora do escopo (`FG-D8`); é o fluxo unlock atual, não expiração de cookie |
| `api.js` editado quebra `test_ui_static.py` | T13 roda junto e fixa: contagem `== 1` de `http://127.0.0.1:8765/api` + ramo `5173` preservados |
| Modal só aparece na **próxima ação** (sem polling) | é o comportamento pedido; cobre exatamente o caso relatado ("tô configurando e dá errado no log"). Keepalive proativo = fora do escopo |
| `addLog` de erro continua verde se G13 for cortado | G13 marcado **opcional**; o modal resolve o problema principal sozinho |

---

## 7. Fora do escopo (registrado)

- **Instalar o firefoxpwa pelo installer** (baixar DEB/RPM/cargo) — o doc só
  **aponta** para a instalação oficial; empacotar terceiro é decisão nova.
- **Detectar a variante Flatpak** do runtime — `pwm/firefoxpwa.py:29-36` já lê
  o `config.json` Flatpak, mas `profiles_io.py:26-29` só resolve o path nativo
  (`docs/runtime-production.md:282`), comportamento pré-existente.
- **Hard block por `config.json` ausente** — decidido como warn (FG-D2).
- **Criar/publishar branch** — o push de `feat/runtime-production` é ação do
  usuário, listada aqui como pré-requisito (FG-14), não como tarefa de código.
- **Polling/keepalive de sessão** — o modal só dispara quando uma chamada
  acontece (`FG-27`); checar o cookie proativamente seria feature nova.
- **Modal para o 403 de unlock** (`dependencies.py:70`) — decidido em `FG-D8`;
  hoje cai no fluxo `UnlockView` existente.
- **Endpoint de logout / probe de sessão** (`FG-30`) — não é necessário para
  o modal; `POST /api/actions/lock` continua sendo o "sair".
- **Diferenciar as 4 strings de 401** (`FG-18`) no cliente — todas tratadas
  igual (`FG-D7`).
- **Mudança de backend** (TTL, cookie, mensagens) — `FG-D11`: zero.

---

## 8. Ordem de execução e checklist

Ordem: **push (FG-14) → G1…G5 (Parte A) → G6…G8 (Parte B) → G9…G13
(Parte C) → T1–T16**

- [ ] Push para o remote (FG-14) — código de produção já está em
      `origin/feat/ffpwa-guard-n-fresh-start-docs`; **bloqueia T12** (máquina nova)
- [x] **Parte A** — G1 `pwm deps-check` (+ escape hatch `os.environ`)
- [x] **Parte A** — G2 `ExecStartPre` primeiro na unit
- [x] **Parte A** — G3 preflight warn + mensagem de falha com URL
- [x] **Parte A** — G4 `/api/system/status.firefoxpwa_ok` + banner no Dashboard
- [x] **Parte A** — G5 check no `smoke-test.sh`
- [x] **Parte B** — G6 `pwm init` automático no installer (fecha FG-15)
- [x] **Parte B** — G7 `docs/fresh-start.md`
- [x] **Parte B** — G8 sincronia (`cmds.txt`, `runtime-production.md`, `troubleshooting.md`)
- [x] **Parte C** — G9 `api.js`: `err.status` + `onSessionExpired` (+ `streamSSE`)
- [x] **Parte C** — G10 `auth.js`: `sessionExpired` + `ackSessionExpired` + assinatura
- [x] **Parte C** — G11 `SessionExpiredModal.js` + montagem em `app.js`/`index.html`
- [x] **Parte C** — G13 (opcional) `addLog` de erro em vermelho
- [x] T1–T9 `ruff` · `mypy pwm adapter` · `pytest` (332) · `bash -n` ·
      `systemd-analyze --user verify`
- [ ] T10 hard block real (start sem binário → falha legível no journal)
- [ ] T11 smoke vermelho sem runtime / verde com
- [ ] T12 fresh start ponta a ponta em usuário + máquina novos
- [x] T13–T16 modal de sessão (sinal 401 · JWT expirado → 401 · modal na raiz · textos)
- [ ] **Manual:** login → esperar/passar o TTL de 15 min → clicar numa ação →
      modal "Sua sessão expirou / Por favor, entre novamente" → **OK** →
      LoginView (senha)

---

## 8.1 Causa raiz do incidente de 2026-09-29 (pós-execução)

Este plano fechou o **runtime ausente** (`firefoxpwa` no PATH). A perda de
dados de 29/09/2026 veio de outra direção: os 4 stores que vivem **fora de
`DATA_DIR`** (profiles reais do firefoxpwa, catálogo, launchers, config
vivo) sobrevivem a qualquer `PWM_DATA_DIR` — uma segunda instância em
`/tmp` cifrou os `.aes` para o próprio sandbox e apagou os diretórios
reais; o `rm -rf` levou a cópia junto.

Corrigido em **`docs/external-stores-isolation.md`** (`E1`…`E9`, `T1`…`T8`):

- **raiz única** `PWM_EXTERNAL_HOME` ancora os 4 stores (padrão `$HOME` =
  caminhos idênticos aos de hoje);
- **guarda dura** `assert_writable()` em **10** pontos de escrita, com
  escape hatch `PWM_HOST_STORES=1` (unit + shim + `dev.sh`);
- o **`pwm deps-check` (G1) virou também** o hard block dessa guarda
  (ES-D7): imprime os 4 caminhos e dá `exit 1` sem autorização.

`pytest` 332 → **356**; `ES-18`…`ES-22` registram erros de especificação do
próprio plano que a implementação corrigiu.
