# Vault & Backup v3 — plano de selo dos metadados (Fase 3 do mestre)

Status: **proposto** (não implementado). **Fase 3 do plano mestre** `docs/plans/vault-n-backup-v2.md` — conflitos na implementação são arbitrados pelas regras R1–R8 do mestre. Assume: Fase 1 (v1) e Fase 2 (DB cifrado) **EXECUTADAS** (598 testes / ruff / mypy).

Fontes de fato: `pwm/crypto.py` (PWM2), `pwm/db.py` (padrão HKDF da `db_key`), `adapter/warmup.py` (gancho pós-unlock), `adapter/routes/actions.py` (lock SSE), `adapter/main.py` (shutdown), `pwm/vault.py` (export/import de envelopes), `pwm/recovery.py` (fs-mode + config vivo).

## 1. Problema

Após a Fase 2, o DB em repouso é SQLCipher — os vizinhos dele continuam plaintext, porque todos são **privativos do manager** (R8: o firefoxpwa não lê nada do `DATA_DIR`):

1. **F1 — envelopes de add-on** (`data/addon-envelopes/*.json`): dump plaintext do IndexedDB das extensões (uBlock ~80–100 kB: filtros, config, domínios). **Tier mais sensível.**
2. **F2 — snapshots + config vivo**: `config.complete.json` / `config.last_valid.json` e `~/.config/pwa-manager/config.json` — lista de PWAs (nomes/URLs/ícones).
3. **F3 — diários**: `addon-state.json`, `addon-install.json`, `addon-policy.json`.
4. **F4 — `pwm.log`**: mensagens de recovery/progresso podem conter labels humanos (nomes de sites), expondo o que os itens anteriores deixariam de revelar selados.
5. **Resíduos legados (fora de código)**: backups `.db` plaintext antigos e `persona_manager.db.bak-pre-scripts-*` no `DATA_DIR` — **remoção manual pelo dono** (decisão; nenhuma automação os toca).

`vault.json` e `key-sentinel.aes` permanecem plaintext **permanentemente** (pré-unlock precisa: `/config/crypto-params` e a prova de abertura). `addon-xpi/` permanece plaintext (regenerável + servido por `/api/addons/xpi`). Runtime-visible (`firefoxpwa/*`, launchers, perfis em execução) fora do selo por R8.

## 2. Decisões

| # | Decisão | Racional |
|---|---|---|
| D1 | **`meta_key = HKDF(vault_key, info=b"pwm-meta")`** | Mesmo padrão da `db_key` (Fase 2); domínio dedicado, material distinto por propósito |
| D2 | **Formato PWM2**: `<arquivo>.aes` ao lado do original (header 33 B, per-file salt/nonce) | Zero dependência nova; `decrypt_check` já prova integridade |
| D3 | **Filesystem é o estado do selo** (plain = aberto; `.aes` = selado) — sem flag em `runtime_state["vault"]` | Migração explícita (R6): o unseal só atua onde `.aes` existe |
| D4 | **Conflito honesto**: `unseal_all` prefere o `.aes`; `seal_all` recusa quando plaintext e `.aes` coexistem | Nunca escolhe sozinho qual lado vale — espelha `real_pending_decrypt` |
| D5 | **Selar no shutdown independentemente de `lock_on_logout`** | Política de metadados é separada da de perfis (F11-E1 não justifica envelopes/URLs em claro) |
| D6 | **`pwm.log` plaintext com verbosidade reduzida**: labels humanos saem das mensagens de log em favor de ids (ULID); UI mantém labels | Ataca a fonte; mais barato que rotacionar+selar |
| D7 | **Um passe (F3.a→F3.d)**: módulo único com inventário declarativo | Evita estados mistos persistentes entre tiers |
| D8 | **Backups `.db` plaintext antigos**: nenhuma automação; remoção manual | Máquina-poc sem dado de produção; o código se abstém |

## 3. Invariantes

- I1 — `meta_key` vive só na RAM no ciclo unlock↔lock (mesma disciplina da `db_key`); nunca em disco/log.
- I2 — Custo: ~10 arquivos × ~0,06 s PBKDF2 ≈ <1 s por direção do ciclo.
- I3 — **Nunca apagar a única cópia**: `seal_all` prova o `.aes` (`decrypt_check`) antes de remover o plaintext; `unseal_all` descifra para `.tmp` e só então promove (replace) e apaga o `.aes`.
- I4 — Selo sob `profile_ops()` (flock) para não competir com `publish_config`/addons.
- I5 — Fora do selo (R8): `addon-xpi/`, `vault.json`, `key-sentinel.aes`, `pwm.log` (D6), tudo de `firefoxpwa/` + launchers.

## 4. Implementação

### 4.1 Módulo novo `pwm/meta.py`

```
META_INFO = b"pwm-meta"
derive_meta_key(vault_key: bytes) -> bytes   # HKDF-SHA256, len = settings.aes_key_size

SEALABLE (inventário declarativo):
  DATA_DIR/addon-envelopes/*.json
  DATA_DIR/addon-state.json · addon-install.json · addon-policy.json
  DATA_DIR/config.complete.json · config.last_valid.json
  external.live_config_path()  (= ~/.config/pwa-manager/config.json)

unseal_all(vault_key) -> {sealed, plain, conflicts, failed}
  para cada alvo com `.aes`: decrypt_check(→ tmp) → replace(plaintext) → unlink(.aes)

seal_all(vault_key) -> {sealed, skipped(conflict), failed}
  para cada plaintext existente: encrypt PWM2 → prova decrypt_check → unlink(plaintext)
  `.aes` + plaintext coexistindo → CONFLICT (recusa e loga — D4)
  `.aes` já existente sem plaintext → no-op (idempotent)
```

- Extensão final `<nome>.aes` (mesmo sufixo dos perfis; diferenciados por diretório).
- **Warm-up**: `unseal_all` é o PRIMEIRO passo do `post_unlock_warmup` — o `config_ok` do fs-mode e `publish_config` precisam do config vivo aberto.
- **Shutdown/lock**: `seal_all(key)` ANTES de `store.wipe()`; `meta_key` derivada por demanda a partir da chave da store (nada cacheado).

### 4.2 Ganchos

| Ponto | Comportamento |
|---|---|
| `warmup.post_unlock_warmup` | `meta.unseal_all(key)` primeiro (falha de arquivo individual nunca derruba o 204; report no log) |
| `actions.py` lock SSE | após `lock_all`, `meta.seal_all(key)` antes do wipe (evento `wiped` inalterado) |
| `main.py` `_lifespan_shutdown` | `lock_all` → `seal_all` → `store.wipe` → `post_lock_cleanup` |
| `cli._ensure_db_key()` | com a chave carregada (env/TTY) → `meta.unseal_all(key)` |
| `pwm vault export` | ganha `_ensure_db_key()`: sem chave E artefato selado → exit 1 honesto; bundle continua emitindo payloads em claro (leitura pós-unlock, R1) |
| `pwm vault import` / setup restore | extrai envelopes em plaintext — selados no lock seguinte (transição, documentada no README do bundle) |
| `recovery.py` fs-mode | `config_ok = None` quando o config vivo tem par `.aes` (sem falso `config_drift`) |
| `change-master-password` | não toca no selo (fases mexem só em perfis); `meta_key` rederivável da nova vault key no próximo unlock |
| `pwm.log` | plaintext permanente; labels humanos saem do log (D6) |

### 4.3 Redução de verbosidade do log (F3.d — audit-first)

1. **Auditoria do `data/pwm.log` atual** (`rg -o "https?://[^ ]+" …` + cruzar nomes de site atuais) para medir o que vazou.
2. Neutralizar as fontes: `effective.py` (`_add_pending`/`_profile_meta` — labels derivados de nomes de site), `recovery.py` (anomalias com nomes humanos); critério: **`label` nunca entra em `log.*`** — id (ULID) + reason; label segue só para HTTP/UI.
3. Contrato: payload HTTP/SSE/UI inalterado (o selo e o log são de disco).

### 4.4 Matriz final de artefatos

| Artefato | Selo? | Estado final |
|---|---|---|
| `addon-envelopes/*.json` | SIM (F3.a) | `.json.aes` |
| `addon-state/install/policy .json` | SIM (F3.d) | `.aes` |
| `config.complete/last_valid.json` | SIM (F3.c) | `.json.aes` |
| `~/.config/pwa-manager/config.json` | SIM (F3.c) | `config.json.aes` |
| `addon-xpi/*` | NÃO | plaintext |
| `vault.json` / `key-sentinel.aes` | NÃO (pré-unlock) | plaintext / `.aes` (já) |
| `pwm.log` | NÃO (D6) | plaintext, sem labels |
| `persona_manager.db` (+WAL/-shm) | Fase 2 | SQLCipher |
| `firefoxpwa/*`, launchers, perfis em uso | NÃO (R8) | plaintext |

## 5. Testes e aceitação

- T-roundtrip por tier (envelopes, diários, snapshots, config vivo) + idempotência (segunda passada no-op).
- T-conflict (D4): unseal vence o `.aes`; seal recusa; nada é apagado sem prova (I3).
- T-lifecycle (client): unlock → alvos em claro; `POST /actions/lock` SSE → todos `.aes` + originals removidos; path de shutdown idem.
- T-gate CLI: `_ensure_db_key` com env → arquivos em clear; `pwm vault export` com meta selada e sem chave → exit 1; com env → export segue com contagens.
- T-fs-mode: config vivo com par `.aes` → `config_ok: None`, zero `config_drift`.
- T-protectivos: `addon-xpi/`, `vault.json`, `key-sentinel.aes`, `pwm.log` inalterados pelo selo.
- T-log: após a neutralização, `pwm.log` (via subprocesso estilo chaos) não contém nomes/URLs de site; contém ULIDs/reasons.
- T-restore: setup `restore-backup` deixa envelopes plaintext e o lock seguinte sela (transição).
- Gates: pytest ≥ 598 + novos verdes; ruff; mypy (exceto os 2 preexistentes em `addons.py`).

## 6. Follow-ups (fora de v3)

- Recriptação de backups `.db` legados (D8: manual do dono).
- Wizard UI de troca de senha (Fase 5/P3): nenhum conflito com o selo (`meta_key` rederivada por demanda).
- Timer de backup automático (Fase 4 do mestre) deve consumir o disco SEADO (folder-paste sem unlock continua válido).

## 7. Perguntas abertas

1. Nome do módulo: `pwm/meta.py` (proposto) vs `pwm/seal.py` — proposta mantida: o inventário é de metadados; "selar" é a ação.
2. Conflitos de selo (D4) entram também como pendência em `pending_lock`? — proposta: apenas log+report no ciclo do lock (o conflito se resolve no ciclo seguinte manualmente, sem nova máquina de pendência).
