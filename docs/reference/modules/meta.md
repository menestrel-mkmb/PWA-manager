# pwm/meta

- **@purpose** Selo dos metadados do manager (Fase 3 do mestre, `docs/plans/vault-n-backup-v3.md`): cifra/descifra (PWM2) o inventário declarativo de artefatos privativos do manager em repouso — envelopes de add-on, diários, snapshots, config vivo, `policy-backups/` e backups de add-on (por diretório). Filesystem é o estado do selo (plain = aberto; `.aes` = selado); conflitos são honestos; nenhuma cópia única é apagada sem prova.

## Constantes

### `META_INFO`

- **@purpose** Domínio HKDF da `meta_key` (`b"pwm-meta"`) — material distinto da `db_key` (Cryptography separação de propósitos).
- **@constraints** `meta_key = HKDF-SHA256(vault_key, salt=None, info=META_INFO, len=settings.aes_key_size)`; vive só na RAM no ciclo unlock↔lock (adapter) ou no tempo de vida do processo (CLI).

### `META_FILES` / `ENVELOPES_DIR` / `POLICY_BACKUPS_DIR` / `ADDON_STORE_DIRNAME` / `TAR_AES_SUFFIX`

- **@purpose** Inventário declarativo (I6 — auditado contra o mapa do filesystem de `data-model.md`): arquivos soltos do `DATA_DIR` (`addon-state.json`, `addon-install.json`, `addon-policy.json`, `config.complete.json`, `config.last_valid.json`), `addon-envelopes/*.json`, `policy-backups/*.json`, `LIVE_CONFIG_PATH` (config vivo) e backups de add-on em `backups/addon-store/<pid>/<aid>/<ts>/`.
- **@constraints** Diretório de backup é selado por TAR único (`<ts>.tar.aes`), com 1 PBKDF2 por backup. Fora do selo (R8/D6): `addon-xpi/`, `vault.json`, `key-sentinel.aes` (+ par), `pwm.log`, `firefoxpwa/*`, launchers, dirs de perfil; já protegidos: `backups/persona_manager.*.db` (SQLCipher) e `backups/*.aes` (PWM2 sob a vault key).

## Funções

### `derive_meta_key(vault_key: bytes) -> bytes`

- **@purpose** Subchave HKDF da vault key com domínio dedicado (`pwm-meta`) — mesma receita de `pwm.db.derive_db_key`.
- **@contract** outputs: chave de `settings.aes_key_size` bytes; determinística. errors: os do HKDF padrão da biblioteca.

### `_aes_path(plain) -> Path` / `_file_targets() -> list[Path]` / `_dir_pairs() -> list[tuple[Path, Path]]`

- **@purpose** Navegação do inventário: par `.aes` do plaintext (`<nome>.aes` ao lado do original), candidatos de arquivo (lado PLAIN **e** lado `.aes` de `addon-envelopes/`+`policy-backups/`, pois após o selo o plaintext não existe) e pares de diretório de backup com acesso dinâmico a `pwm/config` (respeita monkeypatch/env nos testes).

### `sealed_any() -> bool`

- **@purpose** True quando qualquer artefato do inventário está `.aes` — base da recusa honesta do `pwm vault export/import` sem chave (v3/D12).

### `conflicts() -> list[Path]`

- **@purpose** Pares com plaintext e `.aes` coexistindo (D4 não resolvido) — precondição do `pwm vault change-master-password`.

### `unseal_all(vault_key: bytes) -> dict[str, list[Any]]`

- **@purpose** Desela TODO o inventário que estiver `.aes` (warm-up pós-unlock, gate do CLI, fases da troca de senha, restore-backup).
- **@contract** outputs: `{sealed, plain, conflicts, failed}` — `sealed`: plaintext promovido; `plain`: já aberto (no-op); `conflicts`: coexistência resolvida **preferindo o `.aes`** (D4, conteúdo idêntico do crash de selo); `failed`: `{id, error}` — QUAQUER exceção preserva o `.aes` intacto (I3).
- **@sideEffects** Arquivo: `decrypt_profile_to_file` → `<plain>.tmp` → `replace` → `chmod 0600` → `unlink(.aes)` (a tag GCM autentica ANTES da promoção); diretório: decrypt do tar → `safe_extractall` → remove `.tar.aes`.
- **@constraints** Roda sob `profile_ops()` (I4); derivação costuma custar PBKDF2 600k por arquivo (~0,06 s).

### `seal_all(vault_key: bytes, only: set[Path] | None = None) -> dict[str, list[Any]]`

- **@purpose** Sela TODO o inventário plaintext (lock SSE, shutdown, `pwm lock`, re-selo de CLI, fase reencrypt da troca de senha).
- **@contract** inputs: vault key; `only` (D10/I7): re-selo RESTRITO ao conjunto deselado pelo processo CLI (nunca sela em cima de sessão alheia); outputs: `{sealed, skipped, failed}` — `skipped`: CONFLITO D4 (plaintext e `.aes` coexistem = recusa, plaintext preservado); `failed`: cifragem/prova falhou (output próprio removido, plaintext intacto).
- **@sideEffects** Arquivo: `encrypt_profile_from_file` (atômico, 0600) → prova `decrypt_check` → `unlink(plaintext)`; diretório: tar → PWM2 streaming → prova → remove `<ts>.tar` + `rmtree(<ts>/)`.
- **@constraints** Roda sob `profile_ops()` (I4); resíduos `*.tmp` dos alvos são removidos no passe (§4.3 do plano v3); idempotente (`.aes` já existente sem plaintext = no-op).

## Interações

- Consumidores: `adapter/warmup.post_unlock_warmup` (deselo PRIMEIRO passo do unlock), `adapter/routes/actions.py` (lock SSE, incondicional), `adapter/main.py` (_lifespan_shutdown, incondicional), `pwm/cli._ensure_db_key` (D10: unseal + atexit re-selo; `seal=False` para change-master-password), `pwm/vault.run_password_switch` (D9: unseal com `meta_key_old` na fase decrypt; `seal_all(meta_key_new)` na reencrypt), `adapter/routes/setup.py` (restore-backup: unseal com a chave postada ANTES de extrair).
- Guarda: `pwm/oplock.profile_ops` (flock inter-processo); criptografia: `pwm/crypto` (PWM2), extração segura: `pwm/vault.safe_extractall`.
