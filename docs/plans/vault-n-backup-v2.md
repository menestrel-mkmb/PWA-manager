# Vault & Backup v2 — plano mestre (registro)

Status: **plano mestre (registro)** — as fases são incrementais; a Fase 1 é `docs/plans/vault-n-backup-v1.md` (incremento executável hoje). Durante a implementação da Fase 1, este doc **arbitra conflitos**; após a Fase 1 completa, as próximas fases (F2+) são executadas a partir daqui.

Fontes de fato: `pwm/vault.py`, `pwm/crypto.py` (PWM2), `pwm/db.py`, `pwm/merge.py` (snapshots e config vivo), `pwm/addons.py` (envelopes e registros), `adapter/routes/system.py` (watcher/sync), `adapter/main.py` (lifespan).

## 1. Tese

Cofre e backup deixam de ser "arquivos espalhados" e passam a ser **entidade declarada, formatada e selada**:

1. O cofre tem máquina de estados explícita (única fonte: `/api/setup/state`);
2. O backup tem formato versionado e conteúdo que se descreve sozinho (manifest + db_snapshot);
3. Todo artefato **privativo do manager** é selado em repouso; artefatos que o runtime (PWAsForFirefox) leem continuam plaintext por exigência dele;
4. A transição da base instalada é **gradual e explícita** (flags registradas em `runtime_state["vault"]`), nunca silenciosa.

## 2. Regras de arbitração (R) — valem para toda fase

| # | Regra |
|---|---|
| R1 | Todo formato exportado carrega `format` + `version`; import aceita versões anteriores com aviso, nunca fracassa por falta delas |
| R2 | Mensagens de erro de cofre são genéricas e publicadas ("salt ou senha mestra incorreta ou ausente"); nenhuma variante por caminho de código |
| R3 | APIs são aditivas: 409 (arquivo/salt/sentinel) e 401 (senha) permanecem contratos; novos estados são campos, não comandos novas |
| R4 | Caminho único de "começar do zero": parar serviço → remover `DATA_DIR` → `pwm init`. Nenhuma fase pode criar flag de perda |
| R5 | `runtime_state["vault"]` é namespace reservado (`vault.mode`, `vault.stage`, …). Consumers só leem via helper único; nenhuma outra chave `vault*` pode nascer |
| R6 | Migração é binária e explícita (migrate/abort), registrada em `vault.*`; jamais migrador silencioso |
| R7 | **Nada lê o DB pré-unlock.** Qualquer feature deve ter resposta em FS-mode (ver §4). Régua para todos os itens v2+ |
| R8 | **Perfil/runtime-visible nunca cifra; manager-private sempre selável.** Aquilo que o PWAsForFirefox lê (`firefoxpwa/config.json`, `distribution/policies.json`, `template/`, perfis em execução, launchers) é plaintext por exigência do runtime; tudo de `DATA_DIR` + `~/.config/pwa-manager/config.json` é candidato ao selo |

## 3. Inventário de sensibilidade (insumo do desenho)

| Artefato | Conteúdo | Destino no estado final |
|---|---|---|
| `DATA_DIR/persona_manager.db` (± WAL) | personas/sites/junções/estado/scripts | **SQLCipher** (P4) — nunca plaintext no disco |
| `DATA_DIR/backups/persona_manager.<ts>.db` | cópia SQLite do DB | **Saída SQLCipher** (cópia plaintext descontinuada) |
| `DATA_DIR/config.complete/last_valid.json` | snapshots: personas + sites + URLs | **Selado PWM2 no ciclo lock** (P5) |
| `~/.config/pwa-manager/config.json` (config vivo) | espelho do snapshot (watcher/sync) | **Selado PWM2 no ciclo lock** (P5) |
| `DATA_DIR/addon-envelopes/*.json` | dump plaintext do IndexedDB das extensões (uBlock ~80–100 kB) | **Selado PWM2** — o mais sensível do lote (P5, fase F3.a) |
| `DATA_DIR/addon-state.json` / `addon-install.json` / `addon-policy.json` | diários de ciclo de vida | **Selado PWM2** (P5, fase F3.c) |
| `DATA_DIR/vault.json` | só parâmetros KDF (salt, iterations) — não segredo | **Plaintext permanente**: pré-unlock precisa (`/config/crypto-params`) |
| `DATA_DIR/key-sentinel.aes` | canário AES-GCM | Já cipher; inalterado |
| `DATA_DIR/pwm.log` | mensagens de progresso/labels | Política: manter plaintext com caveat documentado (fallback: rotação selada no lock) — decidido na F3.d |
| Runtime-visible (`firefoxpwa/config.json`, `policies.json`, `template/`, perfis em uso, launchers) | estado exigido pelo PWAsForFirefox | **Plaintext permanente por R8** |

## 4. Contrato boot FS-mode (R7)

| Passo/demandas pré-unlock | Estado final |
|---|---|
| `ExecStartPre pwm deps-check` | sem mudanças (não lê DB) |
| `ExecStartPre pwm recovery --full-scan --strict` | **FS-mode**: anomalias de filesystem (`.aes` órfãos, unmanaged decrypted dir, launchers drift, config drift estrutural); sem comparações DB |
| `ExecStartPre pwm db verify-integrity` | movido **pós-unlock** (primeira ação após abrir o DB) |
| `POST /auth/login` (bcrypt `.env`) | sem mudanças |
| `GET /config/crypto-params` (vault.json) | sem mudanças |
| Rotas DB-dependent (`personas`, `sites`, `effective`…) | **403 "unlock required"** pré-unlock |
| `_import_sites_from_config` / watcher / `run_sync` | executados **pós-unlock** (movidos do lifespan) |
| Crash/power-loss com DB aberto (plaintext em RAM only por SQLCipher) | mesmo caminho atual: FS-mode aponta anomalias; resolve pós-unlock |

## 5. Pilares (P) — o estado final

- **P1 — cofre declarado**: máquina de estados (`uninitialized → clean → inconsistent → switching`); `/api/setup/state` como única fonte (visão de saúde); CLI/SetupView refletem o mesmo objeto.
- **P2 — backup de produto**: formato v2 do bundle (`pwm-vault-export` v2: manifest + `db_snapshot.json` derivado de `rebuild-from-snapshot` + envelopes + salt); retro-compatível com import v1; `systemd timer` para empacotamento automático; verificação de backup (open-probe do bundle mais antigo que N dias).
- **P3 — wizard na UI de `change-master-password`**: as 3 fases com SSE, retomável, limites de precondições nas telas.
- **P4 — DB sob SQLCipher**: `db_key = HKDF(vault_key, purpose="pwm-db")` derivada no unlock (nunca em disco); páginas nunca plaintext em repouso; lock = fechar conexões + wipe (arquivo fica seguro por natureza); `pwm init` passa a pedir senha mestra (cria `vault.json` + DB já cifrado); CLI pré-DB vira FS-mode ou prompt (§4).
- **P5 — metadados selados**: ciclo lock cifra (PWM2, com a db_key ou a vault key — mesmo material do modelo perfis) os artefatos de §3; unlock decifra; config vivo, snapshots, envelopes, registros, backups de DB deixam de existir plaintext em repouso.
- **P6 — ADR-0001 fechado**: registro final da decisão SQLCipher + ameaça coberta; a opção "plaintext + LUKS" e seu flag de opt-out foram removidas por decisão do dono (**DB sempre criptografado**).

## 6. Fases incrementais (execução)

### Fase 1 — v1 (hoje, incremental): `docs/plans/vault-n-backup-v1.md`

Guards (init, VaultMissingError 409), sentinela órfã replaceable, export manifest v1, `pwm vault change-master-password` por fases, on-board API (`/api/setup/state`, restore-backup). Durante a Fase 1, arbitrações seguem este doc (R1–R8) — em especial R5 (namespace `vault.*` v1 nasce nele).

### Fase 2 — DB cifrado (P4) — **EXECUTADO** (598 testes / ruff / mypy)

1. **F2.0 — spike de dependência — DECISÃO GATE OK**: `sqlcipher3-wheels 0.5.7` (wheel cp312 manylinux) validou: WAL/FK/`busy_timeout`, Row do próprio driver, falha explícita com chave errada ("file is not a database"), receita oficial de migração (conexão no plaintext + ATTACH destino com key + `sqlcipher_export`) — variante B do spike `docs/` (spike em venv isolado).
2. **F2.1 — migração executo**: primeiro unlock → `post_unlock_warmup` → `db.migrate_db_to_cipher(vault_key)` (`vault.mode: "db_migration"` durante; limpa no fim). `user_version` reposto manualmente (sqlcipher_export não copia); sanity `quick_check` antes do replace atômico; laterais `-wal/-shm` do plaintext removidos antes do swap. `clear_vault_state` pós-swap roda COM a chave em RAM (o arquivo já é cipher).
3. **F2.2 — boot FS-mode executo**: `DatabaseLockedError` (PermissionError → 403 fixo via exception_handler); lifespan só roda trabalho de DB quando o DB é openable — caso contrário `post_unlock_warmup` no `/auth/unlock` executa migração+schema+imports/sync/flags/watcher; `post_lock_cleanup` na wipe (lock SSE e shutdown); `recovery --full-scan --strict` em dois modos (`fs_mode: true`, `db_ok: None`, strict NÃO aborta — mas corrupção COMPROVÁVEL (sem cofre) aborta como antes); `db verify-integrity` FS-mode → exit 0 "verificação pós-unlock".
4. **F2.3 — CLI/alvos executo**: `pwm init` instalação nova pede senha mestra (`PWM_INIT_MASTER_PASSWORD` = fuga não interativa) e o DB nasce CIPHER direto; gate `_ensure_db_key()` nos 29 comandos DB-dependent (env sem TTY → autoload silencioso; TTY → prompt; sem nenhum → queda honesta); gate NUNCA recria vault (derivação somente-leitura — `derive_vault_key` seria recriador); `backup_db` de DB cifrado sai CIPHER (`PRAGMA key` no main + ATTACH + sqlcipher_export).

### Fase 3 — metadados selados (P5), do mais sensível ao mais neutro — **EXECUTADA** (plano `docs/plans/vault-n-backup-v3.md`; 627 testes / ruff / mypy)

- **F3.a — envelopes de add-on + backups raw** (`addon-envelopes/*.json` + `backups/addon-store/<ts>/` selo por diretório, mais sensível, isolado — rollout baixo risco);
- **F3.b — backups de DB** (já saem cipher pela F2);
- **F3.c — snapshots + config vivo**;
- **F3.d — diários (addon-state/install/policy) + `policy-backups/` + política do `pwm.log`** (labels fora do log — D6).

### Fase 4 — produto de backup (P2 completion): bundle v2 + timer + verificação.

### Fase 5 — wizard UI (P3) + ADR fechado (P6) — **EXECUTADA** (`docs/plans/web-first-run-setup.md`)

- Wizard `ui/components/ChangePasswordWizard.js` (aba **Segurança** do Dashboard): pré-condições via `GET /api/vault/password-switch/status`, medidor de força, confirmação explícita em 2 passos, chave nova derivada no browser (PBKDF2) e `POST /api/vault/password-switch` em SSE (heartbeat 0,5 s; eventos `complete`/`error`); `reauth_required` → re-login.
- Backend `adapter/routes/vault.py` + fase **rekey** (`pwm/db.py::rekey_database`) entre decrypt e reconfirm — corrige o bug P4×D5 (SQLCipher não re-chaveado → cofre irrecuperável pós-troca); janelas de crash provadas por teste (`test_password_switch_rekeys_ciphered_db`, `..._rekey_phase_resumes_after_crash`, `..._rekey_idempotent_when_already_done`).
- Senha nunca em texto claro na rota: só `new_aes_key_b64` de 32 B (I1 intacto).

## 7. Riscos registrados

1. **Packaging SQLCipher** (wheels vs build) — spike F2.0; se inviável no alvo: fallback documentado é PWM2 de arquivo com janela plaintext-sessão (rejeitado como objetivo final pelo dono — SQLCipher é a meta).
2. **WAL/checkpoint**: aberturas com `db_key` precisam cobrir WAL/shm na migração e nos backups.
3. **Superfície de teste** transversal: `db.py` e todos os `get_connection` passam pelo driver — ampliação da matriz de testes.
4. **Janela pré-unlock mais restrita** em FS-mode: recovery parcial pode confundir usuário — UI deve rotular ("análise parcial, desbloqueie para concluir").
5. **Dupla dependência vault.json**: segue plaintext por definição (pré-unlock); em máquina roubada, expõe salt+iterações — ataque é de força bruta de senha, mesma exposição atual.
