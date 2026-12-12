# Plano de implementação — Must fix da auditoria ponytail

> **Status: IMPLEMENTADO (2026-10-28) — branch `misc/audit-security`.**
> Origem: [summary.md](summary.md) §3 (PA-01 … PA-07). Commits por fase em
> §6; o F8 (gates) rodou verde (`pytest`, `ruff`).
> Regra: **uma fase = um commit verde** (`pytest` + `ruff`), sem dependência
> nova, sem camada nova, sem refatoração fora do escopo. Ordem escolhida para
> fechar primeiro os caminhos que perdem chave/dado; as fases são independentes
> e podem ser reordenadas, exceto F4 antes de F5 (protege a janela).

---

## 0. Decisões de implementação (revisáveis)

| # | Decisão | Escolha | Motivo |
| :-- | :--- | :--- | :--- |
| D1 | PA-01: remover `load_dotenv` ou atualizar o env? | **Atualizar `os.environ` em `_persist_admin_hash`** (1 linha). Remover `load_dotenv` fica como limpeza opcional. | Corrige o fluxo mesmo se alguém exportar o hash na unit; não muda a inicialização. |
| D2 | PA-02: vault existente mas ilegível | **Recusar sempre** (não tentar reparar/sobrescrever). | O arquivo pode ser recuperável; sobrescrever é irreversível. |
| D3 | PA-03: provar contra o DB | **Só quando `db_file_encrypted()`**. | Instalação nova (sem DB/sentinel) mantém o comportamento atual dos testes. |
| D4 | PA-04: `seal_all` levanta ou devolve erro? | **Devolve `failed=[vault_key]`** (mesma assinatura). | Os três callers já tratam `failed`; evita `try/except` novo no CLI. |
| D5 | PA-05: `wipe()` total | **Sim**, no sucesso da troca. `any_key()` não muda. | Remove a chave velha da RAM; sem código extra no shutdown. |
| D6 | PA-06: tamanho do chunk | **1 MiB**, igual a `crypto.CHUNK_SIZE`. | Mesmo padrão de streaming do resto do repo. |
| D7 | PA-07: restart | `enable` + `restart` (não `enable --now`). | `restart` inicia se estiver parado e troca o processo se estiver ativo. |

---

## 1. Ordem e dependências

| Ordem | Fase | Finding | Depende de | Arquivos principais |
| :---: | :--- | :--- | :--- | :--- |
| 1 | F1 | PA-01 | — | `pwm/config.py`, `tests/test_config.py`, `tests/test_vault_api.py` |
| 2 | F2 | PA-02 | — | `pwm/vault.py`, `adapter/routes/system.py`, `adapter/routes/setup.py`, `tests/test_vault_v1.py` |
| 3 | F3 | PA-03 | — | `adapter/routes/auth.py`, `tests/test_auth_flow.py` |
| 4 | F4 | PA-04 | — | `pwm/meta.py`, `tests/test_meta_v3.py` |
| 5 | F5 | PA-05 | F4 (proteção) | `adapter/routes/vault.py`, `tests/test_vault_api.py` |
| 6 | F6 | PA-06 | — | `adapter/routes/setup.py`, `tests/test_vault_v1.py` |
| 7 | F7 | PA-07 | — | `scripts/install-service.sh`, `tests/test_enable_on_boot.py` |
| 8 | F8 | gates | F1…F7 | — |

---

## 2. Fases

### F1 — PA-01: a troca de senha de admin passa a valer no processo atual

**Arquivos:** `pwm/config.py:68-84`, `tests/test_config.py`,
`tests/test_vault_api.py`.

**Mudança** (`pwm/config.py`, em `_persist_admin_hash`):

```python
ENV_FILE.write_text(f"ADMIN_PASSWORD_HASH={hashed}\n")
os.chmod(ENV_FILE, 0o600)
os.environ["ADMIN_PASSWORD_HASH"] = hashed   # <- nova linha
get_settings.cache_clear()
```

Opcional (não necessário para o aceite): remover `load_dotenv(ENV_FILE)` e o
import; `Settings(_env_file=...)` já lê o arquivo. Só fazer se o teste de
regressão continuar verde.

**Testes a adicionar:**

1. `tests/test_config.py::test_overwrite_admin_hash_wins_over_loaded_env`
   - grava `.env` com hash antigo, `monkeypatch.setenv("ADMIN_PASSWORD_HASH", old)`,
     `get_settings.cache_clear()`, chama `overwrite_admin_hash("new-password")`;
   - afirma `bcrypt.checkpw(b"new-password", get_settings().admin_password_hash.encode())`.
2. `tests/test_vault_api.py::test_admin_password_change_applies_without_restart`
   - replica o cenário do teste atual, mas com `ADMIN_PASSWORD_HASH` no ambiente
     (o fixture `api_env` apaga; o teste seta de volta antes do POST);
   - depois do 200, `POST /auth/login` com a senha nova → 200, com a antiga → 401,
     **sem** reiniciar o processo.

**Aceite:**

- `pytest tests/test_config.py tests/test_vault_api.py -q`;
- o teste atual `test_admin_password_change` continua verde;
- troca manual na UI: Segurança → trocar senha de admin → relogar sem restart
  funciona com a senha nova.

**Risco/rollback:** baixo. Se algum operador depender de `ADMIN_PASSWORD_HASH`
exportado na unit, a linha nova apenas o mantém coerente. Reverter = remover a
linha e o teste.

---

### F2 — PA-02: nunca criar salt novo sobre um `vault.json` ilegível ou um DB cifrado

**Arquivos:** `pwm/vault.py:113-135`, `adapter/routes/system.py:37-53`,
`adapter/routes/setup.py:232-247`, `tests/test_vault_v1.py`.

**Mudança** (`load_or_create_vault`, depois de `_migrate_from_db()` e antes de
gerar o salt):

```python
path = _vault_path()
if path.exists():
    raise VaultMissingError(
        f"{VAULT_MISSING} — vault.json existe mas está ilegível; "
        "restaure-o do backup (não gere um salt novo)."
    )
if _local_db_is_encrypted():
    raise VaultMissingError(
        f"{VAULT_MISSING} — DB cifrado sem vault.json; "
        "restaure o vault.json do backup."
    )
```

Com um helper lazy para não criar ciclo:

```python
def _local_db_is_encrypted() -> bool:
    from pwm import config, db
    return config.DB_PATH.exists() and db.db_file_encrypted()
```

Mapear o erro para 409 (mensagem genérica) em:

- `adapter/routes/system.py::crypto_params` — envolver
  `get_vault_iterations()` + `get_session_salt()` em `try/except VaultMissingError`;
- `adapter/routes/setup.py::setup_initialize` — `except VaultMissingError` em
  volta do `to_thread(load_or_create_vault)`.

**Testes a adicionar** (`tests/test_vault_v1.py`):

1. `test_load_or_create_vault_refuses_corrupt_vault` — escreve JSON inválido,
   captura `VaultMissingError`, afirma que os bytes do arquivo **não** mudaram.
2. `test_load_or_create_vault_refuses_new_salt_over_cipher_db` — cria DB
   SQLCipher (helpers de `tests/db_helpers.py`/`test_fase2_db.py`), remove
   `vault.json`, captura `VaultMissingError`, afirma que o arquivo não nasceu.
3. `test_crypto_params_409_when_vault_unreadable` — `client` + vault corrompido →
   409 (não 500).
4. Manter verdes: `test_load_or_create_vault_creates_normally_without_archives`,
   `test_load_or_create_vault_raises_with_archives_no_vault`.

**Aceite:** os quatro cenários acima + `pytest tests/test_vault_v1.py
tests/test_auth_flow.py -q`. O `pwm init` em instalação virgem (sem DB, sem
vault) continua criando normalmente.

**Risco/rollback:** um usuário com `vault.json` realmente corrompido passa a ver
409 em vez de perder o cofre. O runbook deve ganhar uma linha: "guarde
`vault.json` antes de remover". Reverter = remover os dois `if`.

---

### F3 — PA-03: provar a chave contra o DB cifrado antes de criar o sentinel

**Arquivos:** `adapter/routes/auth.py:190-196`, `tests/test_auth_flow.py`.

**Mudança** (ramo `elif body.confirmed`):

```python
archives = await asyncio.to_thread(archived_profiles)
if archives:
    if not await asyncio.to_thread(key_opens_any_archive, aes_key, archives):
        raise HTTPException(409, ARCHIVE_KEY_MISMATCH)
elif await asyncio.to_thread(_local_db_rejects_key, aes_key):
    raise HTTPException(401, "Senha mestre incorreta.")
await asyncio.to_thread(create_sentinel, aes_key)
```

Helper no mesmo módulo:

```python
def _local_db_rejects_key(aes_key: bytes) -> bool:
    from pwm import db
    if not db.db_file_encrypted():
        return False
    return not db.key_opens_database(db.derive_db_key(aes_key))
```

**Testes a adicionar** (`tests/test_auth_flow.py`):

1. `test_unlock_without_sentinel_rejects_wrong_key_on_cipher_db`
   - usa `_cipher_db_and_simulate_restart()` (DB cifrado, 0 `.aes`, sem
     sentinel);
   - `_login`, `POST /auth/unlock` com chave errada e `confirmed=true` → 401;
   - afirma `not sentinel_exists()` e `get_session_store().get_key(sid) is None`;
   - repete com a chave certa → 204 + sentinel criado.
2. Manter verdes os testes de instalação nova sem sentinel
   (`tests/test_auth_flow.py:268+`, `tests/test_vault.py:223`).

**Aceite:** `pytest tests/test_auth_flow.py tests/test_vault.py -q`.

**Risco/rollback:** um `key_opens_database` extra no unlock (abre o DB e faz
`SELECT count(*) FROM sqlite_master`; custo desprezível). Se o DB estiver
legado/plaintext, o helper retorna `False` e nada muda. Reverter = remover o
`elif` e o helper.

---

### F4 — PA-04: `seal_all` recusa chave que não corresponde ao cofre

**Arquivos:** `pwm/meta.py:246-292`, `tests/test_meta_v3.py`.

**Mudança** (início de `seal_all`, antes de derivar `meta_key`):

```python
from pwm.vault import VaultKeyMismatch, assert_key_matches_archives
try:
    assert_key_matches_archives(vault_key)
except VaultKeyMismatch as e:
    log.warning("Selo abortado (chave divergente): %s", e)
    return {
        "sealed": [],
        "skipped": [],
        "failed": [{"id": "vault_key", "error": str(e)}],
    }
```

Os callers (`adapter/routes/actions.py:294`, `adapter/main.py:155`,
`pwm/cli.py:611`) já imprimem/ignoram `failed`; nenhuma mudança neles.

**Testes a adicionar** (`tests/test_meta_v3.py`):

1. `test_seal_all_refuses_key_that_does_not_match`
   - cria sentinel com chave A e um `config.complete.json` plaintext;
   - `meta.seal_all(B)` → `failed[0]["id"] == "vault_key"`, nenhum `.aes` criado,
     plaintext intacto;
   - `meta.seal_all(A)` → sela normalmente.
2. `test_seal_all_allows_new_install` — sem sentinel e sem `.aes`, qualquer chave
   sela (comportamento atual preservado).

**Aceite:** `pytest tests/test_meta_v3.py tests/test_phase5_cli.py -q`. O lock
normal (chave correta) continua selando; o lock com chave errada não apaga
plaintext.

**Risco/rollback:** `assert_key_matches_archives` faz uma prova de sentinel
(PBKDF2 600k, ~0,35 s) por lock/shutdown. É o mesmo custo que `lock_all` já
paga; aceitável. Reverter = remover o bloco.

---

### F5 — PA-05: troca de senha mestra encerra todas as sessões

**Arquivos:** `adapter/routes/vault.py:320-326`, `tests/test_vault_api.py`.

**Mudança** (no sucesso de `run_password_switch`):

```python
if result.get("complete"):
    store.wipe()          # antes: store.wipe(session_id)
    result = {**result, "reauth_required": True, "message": _REAUTH_MESSAGE}
```

A sessão que rodou o wizard também é wipeada (comportamento atual preservado).
Nenhuma mudança em `SecureSessionStore.any_key()`.

**Testes** (estender `tests/test_vault_api.py::test_saga_backup_verify_switch`):

1. Cria um segundo `AsyncClient` com cookie jar próprio, faz login + unlock com a
   chave antiga.
2. Executa a troca pelo primeiro client.
3. Afirma que o segundo client recebe **403** em `GET /api/personas` (JWT ainda
   válido, chave ausente) e que `get_session_store().get_key(sid_b)` é `None`.
4. O primeiro client continua recebendo 401/403 em
   `/vault/password-switch/status` (já coberto).

**Aceite:** `pytest tests/test_vault_api.py -q`; duas abas reais: trocar a senha
em uma, a outra cai no próximo request.

**Risco/rollback:** nenhum fluxo legítimo depende de manter a chave antiga.
Reverter = voltar a `wipe(session_id)`.

---

### F6 — PA-06: restore grava o upload em streaming

**Arquivos:** `adapter/routes/setup.py:86-107,129-155`,
`tests/test_vault_v1.py` (ou `tests/test_vault_api.py`).

**Mudança:** helper único no módulo:

```python
async def _spool_upload(bundle: UploadFile, dest: Path) -> None:
    with dest.open("wb") as out:
        while chunk := await bundle.read(1024 * 1024):
            out.write(chunk)
```

Substituir `data = await bundle.read(); src.write_bytes(data)` nas duas rotas
por `await _spool_upload(bundle, src)`.

**Testes:**

1. Manter verdes os testes de inspect/restore existentes
   (`tests/test_vault_v1.py::test_setup_restore_backup_wrong_key_409_generic`
   e vizinhos).
2. `test_setup_inspect_large_bundle_streams` — monta um bundle válido com um
   membro `README` de ~5 MB, faz `POST /setup/inspect` e afirma 200; o objetivo é
   exercitar o caminho multi-chunk (a memória não é medida no teste).
3. Gate de código em F8: `grep -rn "bundle.read()" adapter/routes/setup.py` deve
   sair vazio.

**Aceite:** `pytest tests/test_vault_v1.py -q`; restore manual de um bundle de
>100 MB com o serviço sob `MemoryMax=512M` não é morto por OOM.

**Risco/rollback:** baixo; o arquivo temporário continua dentro do
`TemporaryDirectory`. Reverter = voltar ao `read()`.

---

### F7 — PA-07: instalação/upgrade reinicia o serviço

**Arquivos:** `scripts/install-service.sh:379-386`,
`tests/test_enable_on_boot.py:31-36`.

**Mudança:**

```bash
systemctl --user disable pwa-manager.service 2>/dev/null || true
systemctl --user enable pwa-manager.service
systemctl --user restart pwa-manager.service
sleep 2
```

Atualizar o teste `test_installer_purges_stale_enablement`:

```python
assert script.index("systemctl --user disable pwa-manager.service") < script.index(
    "systemctl --user enable pwa-manager.service"
)
assert "systemctl --user restart pwa-manager.service" in script
```

**Aceite:** `bash -n scripts/install-service.sh`; `pytest
tests/test_enable_on_boot.py -q`; instalação por cima de uma existente mostra
`ActiveEnterTimestamp` novo e o processo carrega o código novo (ex.:
`pwm --version`/um log de boot novo).

**Risco/rollback:** durante o restart o serviço fica alguns segundos fora; o
`Restart=on-failure` já cobre falhas. Reverter = voltar ao `enable --now`.

---

## 3. F8 — gates e verificação final

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
bash -n scripts/install-service.sh
grep -rn "bundle.read()" adapter/routes/setup.py    # deve sair vazio
```

Manual, em sandbox (`PWM_DATA_DIR` temporário):

| Fase | Verificação manual |
| :--- | :--- |
| F1 | trocar senha de admin na UI e relogar **sem** restart; senha antiga → 401 |
| F2 | corromper uma cópia de `vault.json`; `crypto-params` → 409; arquivo intacto |
| F3 | DB cifrado sem sentinel; senha errada no unlock → 401; sentinel não nasce |
| F4 | cofre com sentinel A; `meta.seal_all(B)` → `failed`, plaintext intacto |
| F5 | duas abas; troca na aba 1; aba 2 → 403 no próximo request |
| F6 | restaurar bundle de >100 MB com `MemoryMax=512M` ativo |
| F7 | reinstalar sobre instalação existente; processo novo em execução |

**Critério de saída:** 7 commits verdes, nenhum teste existente alterado sem
necessidade (exceção: F7 atualiza o teste do instalador), `ruff` limpo,
`mypy pwm adapter` executado (baseline não medido na auditoria).

---

## 4. Fora de escopo (não fazer neste ciclo)

- PA-08 (vendorizar UI/CDN), PA-09 (rate limit), PA-10 (config atômica),
  PA-11 (72 bytes), PA-12 (restore salt), PA-13 (retenção de backups) e os Nice.
- Qualquer refatoração de `secure_lock`/`restore_profiles` (PA-14).
- Trocar `load_dotenv` por outra camada de configuração; a correção é uma linha.
- Novas dependências, novas abstrações, novos endpoints.

---

## 5. Riscos transversais

| Risco | Mitigação |
| :--- | :--- |
| F2 bloqueia um usuário com vault realmente corrompido | Mensagem 409 genérica + runbook "restaure o vault.json do backup; não apague o arquivo". |
| F4 adiciona ~0,35 s ao lock/shutdown | É o mesmo custo de `lock_all`; medir no teste de 75 perfis (`scripts/benchmark_phase5.py`) se necessário. |
| F6 muda o parse do multipart | Os testes de restore existentes cobrem o contrato; o helper não altera o `UploadFile`. |
| F7 reinicia o serviço durante o install | `Restart=on-failure` + healthcheck; o installer já falha visivelmente se a unit não subir. |
| Regressão silenciosa em senha/sessão | Cada fase tem teste de regressão próprio; rodar a suíte inteira antes de cada commit. |

---

## 6. Execução

| Fase | PA | Commit | Observação |
| :--- | :--- | :--- | :--- |
| F1 | PA-01 | `e568bc6` | `_persist_admin_hash` atualiza `os.environ`. |
| F2 | PA-02 | `69dfc3b` | Guard de vault ilegível/DB cifrado + 409. |
| F3 | PA-03 | `be3c6d0` | Prova da chave contra o DB no unlock sem sentinel. |
| F4 | PA-04 | `cb0277d` | `seal_all` valida a chave antes de selar. |
| F5 | PA-05 | `00f372f` | `store.wipe()` total no sucesso da troca. |
| F6 | PA-06 | `896a138` | Upload em chunks de 1 MiB. |
| F7 | PA-07 | `7b3265e` | Installer faz `enable` + `restart`. |
| — | descoberta | `e2fb2f4` | Warm-up não cifra DB plaintext sem `vault.json`. |
