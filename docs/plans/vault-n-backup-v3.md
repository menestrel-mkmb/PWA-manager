# Vault & Backup v3 — plano de selo dos metadados (Fase 3 do mestre)

Status: **EXECUTADO** (627 testes / ruff / mypy — exceto os 2 preexistentes em `addons.py`). **Fase 3 do plano mestre** `docs/plans/vault-n-backup-v2.md` — conflitos na implementação são arbitrados pelas regras R1–R8 do mestre. Assume: Fase 1 (v1) e Fase 2 (DB cifrado) **EXECUTADAS** (suíte reportada nos planos; a auditoria de código encontrou 2 bugs latentes relevantes — §4.2 `change-master-password` e §6 F6.4/F6.5). Implementação: `pwm/meta.py` + testes `tests/test_meta_v3.py` (29); a referência técnica atualizada vive em `docs/reference/modules/meta.md` (e nos pontos tocados de `architecture`, `data-model`, `workflows`, `api`, `cli`, `modules/recovery`, `modules/vault`).

Fontes de fato: `pwm/crypto.py` (PWM2), `pwm/db.py` (padrão HKDF da `db_key`), `adapter/warmup.py` (gancho pós-unlock), `adapter/routes/actions.py` (lock SSE), `adapter/main.py` (shutdown), `pwm/vault.py` (export/import de envelopes + `safe_extractall`), `pwm/recovery.py` (fs-mode + config vivo), `pwm/addons.py` (`backup_store` → `backups/addon-store/`), `pwm/cli.py` (`_ensure_db_key`, `lock`, `vault *`).

## 1. Problema

Após a Fase 2, o DB em repouso é SQLCipher — os vizinhos dele continuam plaintext, porque todos são **privativos do manager** (R8: o firefoxpwa não lê nada do `DATA_DIR`):

1. **F1 — envelopes de add-on** (`data/addon-envelopes/*.json`): dump plaintext do IndexedDB das extensões (uBlock ~80–100 kB: filtros, config, domínios). **Tier mais sensível.**
2. **F1-bis — backups raw de add-on** (`data/backups/addon-store/<pid>/<aid>/<ts>/`): cópia **byte-a-byte** dos stores IndexedDB (sqlite + `.files/`), feita antes de cada import (`addons.backup_store`) — **o mesmo dado do F1**, incluindo os cache-blobs que o envelope omite. O inventário original do v3 o omitia: selar envelopes sem selar esses backups deixaria o tier mais sensível em claro (falha de cobertura, não de cifra).
3. **F2 — snapshots + config vivo**: `config.complete.json` / `config.last_valid.json` e `~/.config/pwa-manager/config.json` — lista de PWAs (nomes/URLs/ícones).
4. **F3 — diários e backups de policy**: `addon-state.json`, `addon-install.json`, `addon-policy.json` e `policy-backups/policies-<ts>.json` (cópias manager-private das policies do runtime — baixa sensibilidade, entram por completude).
5. **F4 — `pwm.log`**: mensagens de recovery/progresso podem conter labels humanos (nomes de sites), expondo o que os itens anteriores deixariam de revelar selados.
6. **Resíduos legados (fora de código)**: backups `.db` plaintext antigos e `persona_manager.db.bak-pre-scripts-*` no `DATA_DIR` — **remoção manual pelo dono** (decisão; nenhuma automação os toca).

`vault.json` e `key-sentinel.aes` permanecem plaintext **permanentemente** (pré-unlock precisa: `/config/crypto-params` e a prova de abertura). `addon-xpi/` permanece plaintext (regenerável + servido por `/api/addons/xpi`). Runtime-visible (`firefoxpwa/*`, launchers, perfis em execução) fora do selo por R8. Já protegidos, fora do inventário: `backups/persona_manager.*.db` (cipher, F2.3) e `backups/*.aes` (PWM2 sob a vault key — ver follow-up F6.4).

## 2. Decisões

| # | Decisão | Racional |
|---|---|---|
| D1 | **`meta_key = HKDF(vault_key, info=b"pwm-meta")`** | Mesmo padrão da `db_key` (Fase 2); domínio dedicado, material distinto por propósito |
| D2 | **Formato PWM2**: `<arquivo>.aes` ao lado do original (header 33 B, per-file salt/nonce) | Zero dependência nova; `decrypt_check` já prova integridade |
| D3 | **Filesystem é o estado do selo** (plain = aberto; `.aes` = selado) — sem flag em `runtime_state["vault"]` | Migração explícita (R6): o unseal só atua onde `.aes` existe |
| D4 | **Conflito honesto**: `unseal_all` prefere o `.aes`; `seal_all` recusa quando plaintext e `.aes` coexistem | Nunca escolhe sozinho qual lado vale — espelha `real_pending_decrypt`. **Nada escreve plaintext sobre alvo que tenha `.aes` sem antes deselar** (ver D12) |
| D5 | **Selar no shutdown/lock incondicionalmente** — `seal_all` fica FORA do condicional `lock_on_logout` (nos dois caminhos: SSE e shutdown); sem chave na RAM (boot nunca desbloqueado) = no-op | Política de metadados é separada da de perfis (F11-E1 não justifica envelopes/URLs em claro). Redação anterior (`lock_all` → `seal_all`) admitia a leitura errada de selo condicional |
| D6 | **`pwm.log` plaintext com verbosidade reduzida**: labels humanos saem das mensagens de log em favor de ids (ULID); UI mantém labels | Ataca a fonte; mais barato que rotacionar+selar |
| D7 | **Um passe (F3.a→F3.d)**: módulo único com inventário declarativo | Evita estados mistos persistentes entre tiers |
| D8 | **Backups `.db` plaintext antigos**: nenhuma automação; remoção manual | Máquina-poc sem dado de produção; o código se abstém |
| D9 | **Troca de senha re-cifra o selo** (decisão fechada na revisão — alternativa "a"): `run_password_switch` ganha ramo de metadados — fase *decrypt* descifra os `.aes` do selo com `meta_key_old`; fase *reencrypt* re-sela **todo** plaintext do inventário com `meta_key_new` | A redação anterior ("`meta_key` rederivável da nova vault key") era **falsa**: rederivar da chave nova não abre o que foi selado com a antiga → perda irreversível de envelopes/snapshots/config no primeiro unlock pós-troca. Mesma disciplina I3; retomável por fase (presença de `.aes`/plaintext decide) |
| D10 | **CLI devolve o disco ao estado de selo encontrado na entrada**: `_ensure_db_key()` retém a vault key na RAM do processo, roda `unseal_all(key)` e registra `atexit` o re-selo **exatamente do conjunto que ele deselou**; artefatos novos criados pelo comando ficam plaintext até o lock seguinte (transição documentada). Saída do selo só no log (stdout é contrato JSON de `recovery`/`sync`) | O unseal unidirecional original deixaria os 29 comandos gated (incl. o futuro timer da Fase 4) abrirem o disco e o **manteriam** aberto com o serviço parado. Re-selar só o próprio conjunto evita selar em cima de uma sessão ativa do adapter (plaintext na entrada = sessão aberta = CLI não toca no selo) |
| D11 | **Backups addon-store selados por diretório**: `<ts>/` → tar (stdlib) → PWM2 streaming → irmão `<ts>.tar.aes` → prova `decrypt_check` → `rmtree(<ts>/)`; unseal = decrypt → `safe_extractall` (`pwm/vault.py`) → remove tar+`.tar.aes`. `policy-backups/*.json` = per-file D2 | 1 PBKDF2 por backup (não por arquivo); `manifest.json` (sha256) segue dentro do tar; `backup_list`/`restore_backup` consomem o diretório — disponíveis pós-unlock (unseal já rodou) |
| D12 | **Import/restore deselam ANTES de extrair**: `pwm vault import` ganha `_ensure_db_key()` (que desela); API `restore-backup` tenta `unseal_all` com a chave postada quando há `.aes` de metadado local — não abre → 409 genérico ("desbloqueie o cofre local antes") | Extrair sobre `<nome>.json.aes` existente cria coexistência em que o unseal (D4) **sobrescreveria o envelope recém-importado** com o conteúdo antigo — clobber silencioso. De brinde, o gate corrige o skip silencioso de `scripts.json` (import/export em DB cifrado sem chave caía no best-effort) |

## 3. Invariantes

- I1 — `meta_key` vive só na RAM: ciclo unlock↔lock no adapter; **vida do processo no CLI** (D10). Nunca em disco/log.
- I2 — Custo: ~12 JSONs × ~0,06 s PBKDF2 + 1 PBKDF2 por backup addon-store (+ I/O de tar) ≈ <2 s por direção; escala com o **número** de backups, não com o tamanho. CLI paga ×2 (unseal + re-selo, D10).
- I3 — **Nunca apagar a única cópia**: `seal_all` prova o `.aes` (`decrypt_check`) antes de remover o plaintext/diretório; `unseal_all` descifra para `.tmp` e só então promove (replace) e apaga o `.aes`. Idem para o ramo de metadados do `run_password_switch` (D9).
- I4 — Selo **e deselo** sob `profile_ops()` (flock) — as duas direções tocam os mesmos arquivos; serializa contra `publish_config`/addons e evita coexistência espúria (D4).
- I5 — Fora do selo (R8): `addon-xpi/`, `vault.json`, `key-sentinel.aes`, `pwm.log` (D6), tudo de `firefoxpwa/` + launchers. Já protegidos: `backups/*.db` (cipher F2), `backups/*.aes` (PWM2 vault key — F6.4).
- I6 — **Inventário auditado**: o SEALABLE é conferido contra o mapa do filesystem de `docs/reference/data-model.md` — nenhum artefato manager-private com dado sensível fora dele (F1-bis foi o furo encontrado na revisão).
- I7 — **CLI restaura o estado do selo**: quem deselou é quem re-sela (conjunto rastreado pelo processo, D10) — exceção registrada: `change-master-password`, cujo re-selo é da fase *reencrypt* com a chave **nova** (D9).

## 4. Implementação

### 4.1 Módulo novo `pwm/meta.py`

```
META_INFO = b"pwm-meta"
derive_meta_key(vault_key: bytes) -> bytes   # HKDF-SHA256, len = settings.aes_key_size

SEALABLE (inventário declarativo — auditado contra docs/reference/data-model.md, I6):
  DATA_DIR/addon-envelopes/*.json
  DATA_DIR/addon-state.json · addon-install.json · addon-policy.json
  DATA_DIR/config.complete.json · config.last_valid.json
  DATA_DIR/policy-backups/*.json
  DATA_DIR/backups/addon-store/<pid>/<aid>/<ts>/   (diretório → <ts>.tar.aes, D11)
  external.live_config_path()  (= ~/.config/pwa-manager/config.json)

unseal_all(vault_key) -> {sealed, plain, conflicts, failed}
  arquivo com `.aes`: decrypt_check(→ tmp) → replace(plaintext) → unlink(.aes)
  diretório com `<ts>.tar.aes`: decrypt(→ tar.tmp) → safe_extractall(<ts>/) → unlink(tar, .tar.aes)

seal_all(vault_key, only: set[Path] | None = None) -> {sealed, skipped(conflict), failed}
  escopo `only`: re-selo do conjunto rastreado pelo CLI (D10); None = inventário todo
  arquivo plaintext: encrypt PWM2 → prova decrypt_check → unlink(plaintext)
  diretório `<ts>/`: tar → encrypt streaming → prova → rmtree(<ts>/)
  `.aes` + plaintext coexistindo → CONFLICT (recusa e loga — D4)
  `.aes` já existente sem plaintext → no-op (idempotent)
```

- Extensão final `<nome>.aes` (mesmo sufixo dos perfis; diferenciados por diretório).
- **Warm-up**: `unseal_all` é o PRIMEIRO passo do `post_unlock_warmup`, sob `profile_ops()` (I4) — o `config_ok` do fs-mode e `publish_config` precisam do config vivo aberto.
- **Shutdown/lock**: `seal_all(key)` ANTES de `store.wipe()`; `meta_key` derivada por demanda a partir da chave da store (nada cacheado); incondicional (D5), no-op sem chave.
- **D9**: o ramo de metadados do `run_password_switch` reusa estas primitivas (decrypt com `meta_key_old` na fase 1; `seal_all(meta_key_new)` na fase 3).

### 4.2 Ganchos

| Ponto | Comportamento |
|---|---|
| `warmup.post_unlock_warmup` | `meta.unseal_all(key)` primeiro, sob `profile_ops()` (falha de arquivo individual nunca derruba o 204; report no log) |
| `actions.py` lock SSE | `meta.seal_all(key)` após o branch de cifragem e **FORA do condicional `lock_on_logout`** (D5), antes do `store.wipe` (evento `wiped` inalterado) |
| `main.py` `_lifespan_shutdown` | `seal_all` incondicional com a chave da RAM (sem chave = no-op) → `store.wipe` → `post_lock_cleanup` (D5) |
| `cli._ensure_db_key()` | chave carregada (env/TTY) → retém vault key no processo → `meta.unseal_all(key)` + `atexit` re-sela **o conjunto deselado** (`seal_all(key, only=...)`, D10/I7). Derivação segue somente-leitura do vault (nunca recria `vault.json`) |
| `pwm lock` (CLI) | após `lock_all`: `meta.seal_all(key)` com a chave do comando; relatório inclui o selo (estado "locked" idêntico ao da UI — furo da redação anterior) |
| `pwm vault export` | ganha `_ensure_db_key()` (D10/D12): sem chave E artefato selado → exit 1 honesto; com chave → unseal → bundle em claro (leitura pós-unlock, R1) → atexit re-sela. Corrige também a perda silenciosa de `scripts.json` em DB cifrado |
| `pwm vault import` | ganha `_ensure_db_key()` → **unseal antes da extração** (D12: sem clobber D4; `scripts.json` volta a entrar); envelopes extraídos em plaintext → atexit re-sela o conjunto; nomes novos ficam para o lock seguinte (transição, README do bundle) |
| setup `restore-backup` (API) | existindo `.aes` de metadado local: `unseal_all` com a chave postada ANTES de extrair (D12); não abre → **409 genérico** ("desbloqueie o cofre local antes") — coerente com `BundleSaltMismatch` (salt divergente já implica perda dos `.aes` locais) |
| `recovery.py` fs-mode | `config_ok = None` quando o config vivo tem par `.aes` (hoje a ausência do arquivo rende `config_ok: True`; o `None` distingue "não verificado" — sem falso `config_drift`) |
| `change-master-password` | **D9**: ganha `_ensure_db_key()` — **bug latente (F6.5): hoje o comando não tem gate e quebra em `DatabaseLockedError` contra o DB cifrado** — e `run_password_switch` re-cifra o selo (fase decrypt com `meta_key_old`; fase reencrypt sela com `meta_key_new`). **Sem re-selo no atexit** (I7): quem sela é a fase reencrypt, já com a chave nova. Precondição nova: aborta com conflito de selo D4 não resolvido (resolução manual primeiro) |
| `pwm.log` | plaintext permanente; labels humanos saem do log (D6) |

### 4.3 Redução de verbosidade do log (F3.d — audit-first)

1. **Auditoria do `data/pwm.log` atual** (`rg -o "https?://[^ ]+" …` + cruzar nomes de site atuais) para medir o que vazou.
2. Neutralizar as fontes: `effective.py` (`_add_pending`/`_profile_meta` — labels derivados de nomes de site), `recovery.py` (anomalias com nomes humanos); critério: **`label` nunca entra em `log.*`** — id (ULID) + reason; label segue só para HTTP/UI.
3. Contrato: payload HTTP/SSE/UI inalterado (o selo e o log são de disco).
4. Resíduos adjacentes (mesmo passe): `*.tmp` de `write_config` removidos no passe do selo; manifest `/tmp/pwm-recovery-manifest.json` segue plaintext mas só com ids/paths (D6 cobre o resto).

### 4.4 Matriz final de artefatos

| Artefato | Selo? | Estado final |
|---|---|---|
| `addon-envelopes/*.json` | SIM (F3.a) | `.json.aes` |
| `backups/addon-store/<pid>/<aid>/<ts>/` | SIM (F3.a, D11) | `<ts>.tar.aes` |
| `addon-state/install/policy .json` | SIM (F3.d) | `.aes` |
| `policy-backups/policies-*.json` | SIM (F3.d) | `.json.aes` |
| `config.complete/last_valid.json` | SIM (F3.c) | `.json.aes` |
| `~/.config/pwa-manager/config.json` | SIM (F3.c) | `config.json.aes` |
| `addon-xpi/*` | NÃO | plaintext |
| `vault.json` / `key-sentinel.aes` | NÃO (pré-unlock) | plaintext / `.aes` (já) |
| `pwm.log` | NÃO (D6) | plaintext, sem labels |
| `persona_manager.db` (+WAL/-shm) | Fase 2 | SQLCipher |
| `backups/persona_manager.*.db` | Fase 2 | SQLCipher (mesma `db_key`) |
| `backups/*.aes` (órfãos do sync) | já PWM2 (vault key) | ver F6.4 |
| `firefoxpwa/*`, launchers, perfis em uso | NÃO (R8) | plaintext |

## 5. Testes e aceitação

- T-roundtrip por tier (envelopes, diários, snapshots, config vivo, **backup addon-store dir↔tar.aes**, policy-backups) + idempotência (segunda passada no-op).
- T-conflict (D4): unseal vence o `.aes`; seal recusa; nada é apagado sem prova (I3).
- T-lifecycle (client): unlock → alvos em claro; `POST /actions/lock` SSE → todos `.aes` + originals removidos — **com `lock_on_logout` true E false** (D5); path de shutdown idem.
- T-addon-store: `<ts>/` → `<ts>.tar.aes` → unseal → `restore_backup` íntegro (sha256 do manifest interno confere); `backup_list` enxerga o backup pós-unseal.
- **T-switch×selo (D9)**: metadados selados + `change-master-password` completo → o unlock seguinte (senha nova) desela tudo; retomada em cada fase (crash simulado entre decrypt/reconfirm/reencrypt) sem perda; precondição: conflito D4 aborta; **sem re-selo do atexit neste comando** (I7).
- **T-cli-reseal (D10)**: comando gated (`pwm db backup`) com env → plaintext durante o processo, tudo `.aes` de novo na saída; com serviço/sessão ativa (plaintext na entrada) → CLI **não** toca no selo.
- T-cli-lock: `pwm lock` sela metadados + perfis; relatório inclui o selo.
- T-import-order (D12): `pwm vault import` com `.aes` de metadado local → extração sem clobber (envelope importado prevalece); `scripts.json` entra no DB; restore-backup com chave que não abre o selo local → 409.
- T-gate CLI: `_ensure_db_key` com env → arquivos em clear; `pwm vault export` com meta selada e sem chave → exit 1; com env → export segue com contagens.
- T-fs-mode: config vivo com par `.aes` → `config_ok: None`, zero `config_drift`.
- T-protectivos: `addon-xpi/`, `vault.json`, `key-sentinel.aes`, `pwm.log`, `backups/*.db`, `backups/*.aes` inalterados pelo selo.
- **T-inventory (I6)**: varredura pós-selo do `DATA_DIR` — plaintext remanescente só na whitelist (xpi, vault.json, sentinela, pwm.log, `.op.lock`, dirs de perfil em uso).
- T-log: após a neutralização, `pwm.log` (via subprocesso estilo chaos) não contém nomes/URLs de site; contém ULIDs/reasons.
- Gates: pytest ≥ 598 + novos verdes; ruff; mypy (exceto os 2 preexistentes em `addons.py`).

## 6. Follow-ups (fora de v3)

- **F6.4 — bug latente v1 (mesma classe do D9)**: `backups/*.aes` (órfãos movidos por `sync.py`) ficam fora de `archived_profiles()` → a troca de senha **também os torna irrecuperáveis**. Corrigir incluindo-os no escopo do `run_password_switch`.
- **F6.5 — bug latente v2**: `change-master-password` sem `_ensure_db_key()` → crash `DatabaseLockedError` com o DB cifrado em repouso. Corrigido como parte do gancho D9 (§4.2).
- Recriptação de backups `.db` legados (D8: manual do dono).
- Wizard UI de troca de senha (Fase 5/P3): nenhum conflito com o selo (D9 cobre a re-cifragem nas fases).
- Timer de backup automático (Fase 4 do mestre) consome o disco SEADO: com o gate D10, um comando CLI de backup desela só durante o próprio processo e re-sela na saída (folder-paste sem unlock continua válido).

## 7. Perguntas abertas

1. Nome do módulo: `pwm/meta.py` (proposto) vs `pwm/seal.py` — proposta mantida: o inventário é de metadados; "selar" é a ação.
2. Conflitos de selo (D4) entram também como pendência em `pending_lock`? — proposta: apenas log+report no ciclo do lock (o conflito se resolve no ciclo seguinte manualmente, sem nova máquina de pendência).
