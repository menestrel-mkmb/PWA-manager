# Plano de implementação — Should fix da auditoria ponytail

> **Status: IMPLEMENTADO (2026-10-28) — branch `misc/audit-security`.**
> Origem: [summary.md](summary.md) §4 (PA-08 … PA-13). Commits por fase em §6;
> S7 rodou verde (`pytest`, `ruff`, validador local sem rede).
> Pré-requisito recomendado: o ciclo [must-fix.md](must-fix.md) mergeado antes,
> porque S3/S5 tocam `pwm/merge.py`, `adapter/routes/setup.py` e
> `pwm/config.py` — os mesmos arquivos de F1/F2/F6. Sem dependência técnica
> dura; a ordem evita conflito de merge e retrabalho.
> Regra: **uma fase = um commit verde** (`pytest` + `ruff`), sem dependência
> nova, sem camada nova, sem mudança de contrato de API além do documentado.

---

## 0. Decisões de implementação (revisáveis)

| # | Decisão | Escolha | Motivo |
| :-- | :--- | :--- | :--- |
| S-D1 | PA-08: vendorizar ou manter CDN com SRI? | **Vendorizar os arquivos em `ui/vendor/`**, versões pinadas + `sha256` em `ui/vendor/README.md`. | SRI em import map não é suportado de forma confiável; vendor resolve offline e supply chain de uma vez. |
| S-D2 | PA-08: CSP agora? | **Adiar.** | O build browser do Vue compila templates com `new Function` (precisa `'unsafe-eval'`) e o import map é inline (precisa nonce/hash). CSP sem nonce dinâmico dá falsa sensação. Fica como follow-up. |
| S-D3 | PA-09: bloquear ou atrasar? | **429 + `Retry-After`** após 5 falhas; bloqueio de 30 s, dobrando até 15 min; reset no sucesso. Estado em RAM. | Testável sem `sleep`, não segura a request, e não bloqueia o event loop. |
| S-D4 | PA-10: onde pegar o lock? | **Dentro de `publish_config`**, com `profile_ops()`. `_sync_live_config` passa a delegar para `publish_config`. | Um único ponto de escrita; a ordem `profile_ops → get_connection` já é a documentada. |
| S-D5 | PA-11: 422 do pydantic ou 400 da rota? | **400 com mensagem clara**, via helper compartilhado. | O `Api.request` da UI renderiza `detail` string; 422 vira lista e mostra "HTTP 422". |
| S-D6 | PA-12: bloquear no domínio ou na rota? | **Na rota `_restore_bundle`** (web). A CLI mantém o `--yes` explícito. | A CLI já pede confirmação; a rota web é o buraco. Não muda o contrato de `import_bundle`. |
| S-D7 | PA-13: quantos backups manter? | **5 por add-on e 5 por `user.js`.** | Limita o crescimento sem perder o rollback recente; constante única, fácil de ajustar. |

---

## 1. Ordem e dependências

| Ordem | Fase | Finding | Depende de | Arquivos principais |
| :---: | :--- | :--- | :--- | :--- |
| 1 | S1 | PA-08 | — | `ui/index.html`, `ui/vendor/**`, `scripts/validate_phase4.sh`, `tests/test_ui_static.py`, docs |
| 2 | S2 | PA-09 | — | `adapter/routes/auth.py`, `tests/test_login_throttle.py` (novo) |
| 3 | S3 | PA-10 | must F1 (opcional) | `pwm/merge.py`, `adapter/routes/system.py`, `tests/test_merge.py` |
| 4 | S4 | PA-11 | must F1 (mesmo arquivo) | `pwm/config.py`, `adapter/routes/setup.py`, `adapter/routes/vault.py`, `pwm/cli.py`, tests |
| 5 | S5 | PA-12 | must F2, S4 | `adapter/routes/setup.py`, `tests/test_vault_v1.py`, `docs/reference/operations.md` |
| 6 | S6 | PA-13 | — | `pwm/addons.py`, `pwm/profiles.py`, tests, `docs/reference/modules/` |
| 7 | S7 | gates | S1…S6 | — |

---

## 2. Fases

### S1 — PA-08: UI 100% local, sem CDN

**Objetivo:** a UI abre offline e nenhum código que vê a senha mestra vem de
origem remota.

**Inventário do vendor** (versões atuais do `index.html`):

| Destino | Origem | Observação |
| :--- | :--- | :--- |
| `ui/vendor/vue.esm-browser.prod.js` | `unpkg.com/vue@3.4.38/dist/vue.esm-browser.prod.js` | arquivo único, sem imports |
| `ui/vendor/pinia.esm-browser.js` | `unpkg.com/pinia@2.2.2/dist/pinia.esm-browser.js` | importa `vue-demi` e `@vue/devtools-api` |
| `ui/vendor/vue-demi.index.mjs` | `unpkg.com/vue-demi@0.14.10/lib/index.mjs` | importa `vue` (bare, resolvido pelo mapa) |
| `ui/vendor/@vue/devtools-api/` | `unpkg.com/@vue/devtools-api@6.6.4/lib/esm/**` | **árvore inteira**: `index.js`, `env.js`, `const.js`, `proxy.js`, `plugin.js`, `time.js`, `api/**` — não é arquivo único |
| `ui/vendor/bootstrap.min.css` | `cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css` | — |
| `ui/vendor/bootstrap-icons/bootstrap-icons.min.css` | `cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.min.css` | referência relativa `fonts/...` |
| `ui/vendor/bootstrap-icons/fonts/bootstrap-icons.woff2` e `.woff` | mesmo pacote | manter o caminho relativo que o CSS espera |

**Mudanças:**

1. Baixar os arquivos acima e gravar `ui/vendor/README.md` com versão, URL de
   origem e `sha256` de cada um (o checksum substitui o SRI e torna a
   atualização deliberada).
2. `ui/index.html`: trocar o import map e os dois `<link>` para caminhos
   relativos `./vendor/...`. O resto do HTML não muda.
3. `scripts/validate_phase4.sh`:
   - extrair pares `"spec": "target"` sem exigir `https://`;
   - alvo local (`./` ou `/`): checar existência sob `ui/`, sem `curl`;
   - para cada `.js` em `ui/vendor`, checar que todo import relativo
     (`from './x.js'`) existe no disco (uma passada recursiva com limite de
     profundidade);
   - manter a checagem de bare specifiers contra o mapa;
   - trocar o `grep "vue.esm-browser.prod.js"` final por
     `vendor/vue.esm-browser.prod.js`.
4. Docs: `docs/reference/ui.md:3` ("CDN ESM" → "vendor ESM") e
   `docs/reference/operations.md:124` ("verifica CDN" → "verifica vendor +
   fechamento"). Registrar a decisão S-D2 (CSP adiada).

**Testes a adicionar** (`tests/test_ui_static.py`):

1. `test_ui_index_has_no_remote_assets` — lê `index.html` e afirma que não há
   `https://` em `src=` nem `href=` (o único permitido seria um link de
   documentação, que não existe hoje).
2. `test_ui_vendor_closure` — para cada alvo do import map, o arquivo existe;
   para cada alvo local `.js`, todo import relativo resolve. Pode reutilizar a
   lógica do validador em Python, sem rede.
3. Manter verdes os testes que leem `index.html` (componentes, CSS, modais).

**Aceite:**

- `./scripts/dev.sh` com a rede desligada → UI renderiza; DevTools Network só
  mostra `127.0.0.1`;
- `bash -n scripts/validate_phase4.sh` e o validador sem rede;
- `pytest tests/test_ui_static.py -q`.

**Risco/rollback:** o vendor adiciona ~1 MB ao wheel (`force-include ui`);
`@vue/devtools-api` precisa da árvore completa. Reverter = um commit que volta o
import map aos CDNs (não fazer parcial: mapa local + arquivo faltando = página
em branco).

**Não fazer neste ciclo:** CSP (S-D2), build step, troca de versões do
Vue/Pinia, remoção do Bootstrap.

---

### S2 — PA-09: throttle de login e bcrypt fora do event loop

**Objetivo:** impedir brute-force local e impedir que o bcrypt bloqueie o loop.

**Mudança** (`adapter/routes/auth.py`):

- Constantes de módulo: `LOGIN_MAX_FAILURES = 5`,
  `LOGIN_BLOCK_BASE_SECONDS = 30`, `LOGIN_BLOCK_MAX_SECONDS = 900`.
- Estado em RAM (dict simples; um worker): `_failures: int`,
  `_blocked_until: float` (monotonic), `_block_seconds: float`.
- No início do `login`:
  - se `time.monotonic() < _blocked_until` → `HTTPException(429, detail=...)`
    com header `Retry-After` (segundos restantes);
  - `bcrypt.checkpw` via `await asyncio.to_thread(...)` (hoje é síncrono no
    handler e bloqueia o loop por ~0,3 s por tentativa).
- Em falha: incrementa; se `>= LOGIN_MAX_FAILURES`, define
  `_blocked_until = now + _block_seconds` e dobra `_block_seconds` (cap 900).
  A resposta da falha que atinge o limite continua **401** (o usuário vê "senha
  incorreta"); a próxima tentativa dentro da janela recebe 429.
- Em sucesso: zera contador, bloqueio e `_block_seconds`.
- Não logar a senha nem o motivo detalhado; logar só "login bloqueado por N s".

**Testes** (`tests/test_login_throttle.py`, novo; usar `client` + `api_env`):

1. `test_five_failures_block_next_attempt` — 5×401, 6ª → 429 com `Retry-After`.
2. `test_block_expires_and_success_resets` — avança `time.monotonic` (monkeypatch)
   além do bloqueio; login correto → 200; contadores zerados.
3. `test_failure_after_block_doubles` — nova falha após o bloqueio aumenta o
   próximo `Retry-After` (não olhar valor exato, só `>` anterior).
4. Garantir que os testes existentes de login (`tests/test_auth_flow.py`,
   `tests/test_vault_api.py`) continuam verdes: cada teste reseta o estado
   (`auth._failures = 0`, `auth._blocked_until = 0.0`) num fixture/autouse.

**Aceite:** `pytest tests/test_login_throttle.py tests/test_auth_flow.py -q`;
6 tentativas erradas em sequência → 429; senha certa depois do bloqueio → 200.

**Risco/rollback:** um atacante local pode manter o usuário bloqueado (DoS de
30 s) — é o custo de impedir brute-force em loopback; documentar em
`docs/reference/operations.md` ("Login bloqueado"). Reiniciar o serviço zera o
estado. Reverter = remover o bloco e o `to_thread`.

---

### S3 — PA-10: config viva atômica, 0600 e sob `profile_ops`

**Objetivo:** uma queda no meio da escrita não trunca o config que o firefoxpwa
lê; um lock concorrente não apaga o plaintext novo.

**Mudança:**

1. `pwm/merge.py`:
   - helper `_atomic_copy(src, dest)`:
     ```python
     tmp = dest.with_name(dest.name + ".tmp")
     try:
         shutil.copy2(src, tmp)
         os.chmod(tmp, 0o600)
         tmp.replace(dest)
     finally:
         tmp.unlink(missing_ok=True)
     ```
   - `write_config`: `os.chmod(tmp, 0o600)` antes do `replace` do snapshot
     (hoje o arquivo nasce com o umask do processo; o docs promete 0600);
   - `publish_config`: envolver o corpo em `with profile_ops():` e usar
     `_atomic_copy(out, live)` no lugar do `shutil.copy2`.
2. `adapter/routes/system.py::_sync_live_config`:
   - ler o live com `try/except (OSError, ValueError)`; JSON inválido = drift,
     não 500;
   - se `current != expected`, chamar `publish_config()` (que já escreve
     snapshot + live de forma atômica) em vez de `write_text` próprio.
   - `set_install_mode`/watcher continuam chamando `_sync_live_config`; nenhum
     contrato muda.

**Ordem de locks:** `publish_config` passa a ser `profile_ops → get_connection`
(via `generate_config`), a ordem documentada. Não chamar `publish_config` de
dentro de um bloco `get_connection()` existente — checar os call sites antes
(`personas.py`, `sync.py`, `system.py` já chamam fora).

**Testes** (`tests/test_merge.py` + `tests/test_sync.py`):

1. `test_publish_config_is_atomic_on_copy_failure` — monkeypatch
   `merge._atomic_copy` (ou `shutil.copy2`) para levantar no meio; live antigo
   permanece byte-a-byte e não sobra `.tmp`.
2. `test_publish_config_runs_under_profile_ops` — monkeypatch
   `merge.profile_ops` por um contextmanager gravador; afirma que entrou/saiu.
3. `test_publish_config_sets_0600` — snapshot e live com modo `0600`.
4. `test_sync_live_config_delegates_to_publish` — cria drift, monkeypatch
   `pwm.merge.publish_config`, chama `_sync_live_config`, afirma a chamada.
5. `test_sync_live_config_tolerates_corrupt_live` — live inválido → reescreve,
   não levanta.

**Aceite:** `pytest tests/test_merge.py tests/test_sync.py
tests/test_personas_api.py -q`; toggles continuam publicando o live; `ls -l`
mostra `-rw-------` nos dois arquivos.

**Risco/rollback:** `publish_config` passa a esperar o lock de perfis; um toggle
durante um apply longa espera (comportamento desejado). Se algum call site
chamar dentro de conexão, o teste de deadlock do repo (`fix-abba`) deve pegar.
Reverter = voltar o `copy2`/`write_text` e remover o lock.

---

### S4 — PA-11: senha de admin acima de 72 bytes devolve 400

**Objetivo:** nenhum caminho de hash de senha pode estourar `ValueError` do
bcrypt e virar 500.

**Mudança:**

1. `pwm/config.py`:
   ```python
   MAX_BCRYPT_BYTES = 72
   def validate_admin_password(password: str) -> None:
       if len(password.encode("utf-8")) > MAX_BCRYPT_BYTES:
           raise ValueError("Senha muito longa: o máximo é 72 bytes (não caracteres).")
   ```
   Chamar no início de `overwrite_admin_hash`.
2. `adapter/routes/setup.py::_write_admin_hash`: capturar `ValueError` e
   `raise HTTPException(400, str(e))`. Cobre `initialize` e `admin-password`.
3. `adapter/routes/vault.py::admin_password_change`: capturar `ValueError` de
   `overwrite_admin_hash` → `HTTPException(400, ...)`.
4. `pwm/cli.py::init`: substituir o bloco inline
   `bcrypt.hashpw(...) + open(ENV_FILE,"w")` por `overwrite_admin_hash(pwd)`
   (mesma escrita, agora com validação + `os.environ` do PA-01 + chmod) e
   capturar `ValueError` → mensagem + `typer.Exit(1)`.
5. `PasswordBody`/`AdminPasswordBody` mantêm `max_length=72` (primeira barreira
   para ASCII); o helper cobre multibyte.

**Testes:**

1. `tests/test_config.py::test_validate_admin_password_rejects_multibyte` —
   `"😀" * 40` (160 bytes) levanta `ValueError`; `"a" * 72` passa.
2. `tests/test_vault_v1.py::test_initialize_rejects_password_over_72_bytes` —
   `fresh_client`, bootstrap, `POST /setup/initialize` com 40 emojis → **400**
   (não 422/500), sem `.env` e sem vault criados.
3. `tests/test_vault_api.py::test_admin_password_change_rejects_over_72_bytes` —
   após `_auth`, POST com 40 emojis → 400; hash antigo intacto.
4. Manter verde `test_initialize_short_password_rejected` (422 do pydantic).

**Aceite:** `pytest tests/test_config.py tests/test_vault_v1.py
tests/test_vault_api.py -q`; onboarding com emoji mostra mensagem clara.

**Risco/rollback:** ninguém tem hash >72 bytes (bcrypt nunca aceitou), então não
há migração. Reverter = remover o helper e os `except`.

---

### S5 — PA-12: restore recusa bundle que não abre os dados locais

**Objetivo:** restaurar um bundle de outra instalação não deixa o DB local (e os
`.aes` locais que não forem substituídos) sob um salt que não os abre.

**Mudança** (`adapter/routes/setup.py::_restore_bundle`, depois de decodificar
`aes_key` e antes de `import_bundle`):

```python
from pwm import db
from pwm.vault import archived_profiles, key_opens_any_archive

local_archives = archived_profiles()
if local_archives and not key_opens_any_archive(aes_key, local_archives):
    raise PermissionError(VAULT_MISMATCH)

if db.db_file_encrypted() and not db.key_opens_database(
    db.derive_db_key(aes_key)
):
    raise PermissionError(VAULT_MISMATCH)
```

- `PermissionError` já vira 409 genérico na rota; a mensagem não revela qual
  checagem falhou.
- **Não** mudar `import_bundle` nem a CLI: o `pwm vault import` continua com o
  prompt explícito de salt divergente (caminho deliberado).
- `archived_profiles()` é chamado no unlock também; aqui custa um `glob`.
- Documentar em `docs/reference/operations.md` (restauração): "bundle de outra
  instalação com DB local → 409; use o CLI apenas se for substituir o cofre de
  propósito".

**Testes** (`tests/test_vault_v1.py`):

1. `test_restore_refuses_bundle_that_does_not_open_local_db`
   - cria DB cifrado com chave A (`_cipher_db_and_simulate_restart`);
   - gera bundle com vault B (salt B) e 0 `.aes`;
   - `POST /setup/restore-backup` com a chave B → 409;
   - `vault.json` local continua A; `db.key_opens_database(derive_db_key(A))`
     continua `True`.
2. `test_restore_refuses_bundle_that_does_not_open_local_archives`
   - mantém um `.aes` local cifrado com A, bundle com B → 409.
3. `test_restore_accepts_matching_bundle` — mesmo vault/salt/chave → 204
   (o happy path atual continua verde).
4. Manter verdes `test_setup_restore_backup_probes_and_restores` e
   `test_setup_restore_backup_wrong_key_409_generic`.

**Aceite:** `pytest tests/test_vault_v1.py -q`; restaurar backup da mesma
instalação funciona; de outra instalação → 409 com a mensagem genérica.

**Risco/rollback:** um usuário que queria substituir tudo pela web passa a
precisar do CLI; é intencional. Reverter = remover os dois `if`.

---

### S6 — PA-13: retenção de backups de add-on e `user.js`

**Objetivo:** o disco e o bundle de resgate param de crescer sem limite.

**Mudança:**

1. `pwm/addons.py`:
   - `ADDON_BACKUP_KEEP = 5`;
   - `_prune_addon_backups(profile_id, addon_id)`:
     - raiz `config.BACKUP_DIR / "addon-store" / profile_id / addon_id.replace("/", "_")`;
     - agrupar por timestamp (`nome` sem sufixo `.tar.aes`), ordenar, apagar os
       grupos além dos 5 mais novos;
     - apagar **as duas formas** do mesmo ts (`<ts>/` e `<ts>.tar.aes`) para não
       deixar órfão selado;
   - chamar no fim de `backup_store` (que roda dentro do `profile_ops` de
     `import_addon`).
2. `pwm/profiles.py`:
   - `USERJS_BACKUP_KEEP = 5`;
   - em `_edit_at`, depois do `shutil.copy2`, apagar
     `sorted(backup_dir.glob("user.js.*"))[:-5]`.
3. Sem mudança de UI: a lista de rollback mostra o que existe.
4. Docs: uma linha em `docs/reference/modules/addons.md` e
   `docs/reference/modules/profiles_io.md` (ou `profiles.md`) sobre a retenção.

**Testes:**

1. `tests/test_addons*.py::test_backup_store_keeps_last_five` — cria 7 backups
   (ou chama `backup_store` 7 vezes com `ts` distintos via monkeypatch do clock),
   afirma 5 e que o mais novo está entre eles.
2. `test_prune_addon_backups_removes_sealed_pair` — cria `<ts>/` e
   `<ts>.tar.aes` antigos; afirma que ambos somem juntos.
3. `tests/test_userjs.py` (ou `test_scripts_api.py`) —
   `test_userjs_backups_keep_last_five`: pré-cria 6 `user.js.<data>` antigos,
   aplica uma mudança, afirma 5 restantes e o novo presente.
4. Garantir que `rollback_addon` ainda encontra o backup mais recente.

**Aceite:** `pytest tests/test_addons.py tests/test_addons_install.py
tests/test_userjs.py -q`; 7 imports deixam 5 pastas; 7 applies deixam 5
`user.js.*`.

**Risco/rollback:** backups antigos são apagados de propósito; 5 é a política.
Se o usuário precisar de mais, o número é uma constante. Reverter = remover as
chamadas de prune (os arquivos já apagados não voltam).

---

## 3. S7 — gates, docs e verificação manual

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
bash -n scripts/validate_phase4.sh
! grep -rn "https://unpkg.com\|https://cdn.jsdelivr.net" ui/index.html
node --check <arquivos JS alterados>   # ou o validador da fase 4
```

Manual:

| Fase | Verificação |
| :--- | :--- |
| S1 | desligar a rede, abrir a UI, hard refresh; Network só `127.0.0.1` |
| S2 | 6 logins errados seguidos → 429; após o bloqueio, senha certa → 200 |
| S3 | toggle de persona; `ls -l` do snapshot/live = `-rw-------`; config válido |
| S4 | onboarding com 40 emojis → 400 com mensagem; senha ASCII de 60 bytes → ok |
| S5 | bundle de outro vault + DB cifrado local → 409; bundle local → 204 |
| S6 | 7 imports de add-on → 5 pastas; 7 applies de script → 5 `user.js.*` |

**Docs a atualizar:** `docs/reference/ui.md`, `docs/reference/operations.md`
(S1/S2/S5), `docs/reference/architecture.md` (S3: config atômico/lock),
`docs/reference/modules/addons.md` + `profiles.md` (S6). O `summary.md` ganha
uma nota "implementado" por finding quando cada fase entrar.

---

## 4. Fora de escopo

- CSP com nonce/build (S-D2); SRI em import map; troca de versões de UI.
- Throttle por IP (todo o tráfego é loopback) ou persistência do bloqueio.
- Mudar o contrato de `import_bundle`/CLI; o `--yes` explícito continua.
- Apagar todos os backups antigos ou expor retenção na UI.
- Rate limit em `/unlock`, `/setup/*` ou nas rotas de add-on (o custo/benefício
  é diferente; avaliar depois).
- Qualquer refatoração de `secure_lock`/`restore_profiles` (PA-14).

---

## 5. Riscos transversais

| Risco | Mitigação |
| :--- | :--- |
| Vendor incompleto = UI em branco | Teste de fechamento de imports relativos + validador sem rede; um commit único. |
| Throttle vira DoS local | Bloqueio curto (30 s) e reset no sucesso; documentar; restart zera. |
| `publish_config` sob `profile_ops` cria espera em toggle | É o comportamento desejado; o teste de deadlock do `fix-abba` cobre a ordem. |
| Retenção apaga o backup que o usuário queria | Manter 5 + o mais recente sempre; documentar; constante ajustável. |
| Guard de restore bloqueia recuperação legítima | Mensagem genérica + caminho CLI documentado; o happy path da mesma instalação continua 204. |
| Regressão em senha/sessão | Cada fase tem teste próprio; rodar a suíte inteira antes de cada commit. |

---

## 6. Execução

| Fase | PA | Commit | Observação |
| :--- | :--- | :--- | :--- |
| S1 | PA-08 | `09b290c` | Vendor local (~1,1 MB), validador e testes sem rede; CSP adiada. |
| S2 | PA-09 | `6c52351` | 429 + `Retry-After` (5 falhas, 30 s→15 min) e bcrypt em thread. |
| S3 | PA-10 | `378b85e` | Live atômico/0600 + `profile_ops`; delega a `publish_config`. |
| — | ajuste S3 | `72848c0` | Teste do 404 de snapshot após o warm-up regenerar o live. |
| S4 | PA-11 | `74d2e47` | `validate_admin_password` (72 bytes) → 400; `pwm init` reusa o helper. |
| S5 | PA-12 | `01a50b6` | Restore recusa bundle que não abre DB/archives locais. |
| S6 | PA-13 | `ac3dd12` | Retenção de 5 backups de add-on e de `user.js`. |
