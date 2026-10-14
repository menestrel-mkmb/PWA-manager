# Vault & Backup v1 — plano de restauração, troca de máquina e troca de senha

Status: **EXECUTADO** (582 testes, ruff/mypy; pendência de deploy). **Fase 1 do plano mestre** `docs/plans/vault-n-backup-v2.md` — conflitos durante a implementação foram arbitrados pelas regras R1–R8 do mestre. Origem: análise de backup/restauração entre computadores e instalações de SO, derivada da referência (`docs/reference/`).

Base factual verificada no código: `pwm/cli.py` (`init`), `pwm/vault.py` (`load_or_create_vault`, sentinela, guarda de chave, `export_bundle`/`import_bundle`), `adapter/routes/auth.py` (fluxo de unlock), `adapter/main.py` (lifespan).

## 1. Problema

Backup/restauração entre máquinas tem furos de perda real:

1. **F1 — vault ausente com `.aes` órfãos**: `load_or_create_vault()` gera `vault.json` **novo** (salt novo) quando o arquivo está ausente. Com `.aes` restaurados e `vault.json` esquecido no backup, o salt antigo é sobrescrito **antes** de qualquer prova de senha — perda de dados irrecuperável.
2. **F2 — init cego**: `pwm init` valida apenas `.env` (admin)/DB/dirs; não verifica estado de criptografia existente. Instalação segue "ok, silenciosa" num diretório de dados com `.aes` e sem cofre.
3. **F3 — sentinela órfã**: sentinela divergente com **zero** `.aes` não é substituível pelo fluxo — exige `rm key-sentinel.aes` manual (a mensagem `SENTINEL_MISMATCH` orienta), sendo o único cenário sem caminho guiado.
4. **F4 — troca de senha mestra sem fluxo**: inexistente em código; existe como orientação textual na mensagem `ARCHIVE_KEY_MISMATCH` (descriptografar tudo, confirmar nova senha, atualizar sentinela).
5. **F5 — export sem leitura de estado**: `pwm vault export` embarca `vault.json` (salt viaja ✓) mas copia `profiles/` *como está* — pode gerar estado misto (dir + `.aes`) sem relatório; o README do bundle não distingue fluxo otimista de fluxo catastrófico.

Fatos que **não são problema**: salt está sempre dentro do backup (raiz de `DATA_DIR` e no bundle); DB é SQLite plaintext **sem** payloads/segredos (payload só em `.aes`; segredo = hash bcrypt admin no `.env` 0600); a sentinela nunca é exportada e `import_bundle` invalida-a corretamente (força reconfirmação de senha na máquina destino).

## 2. Decisões (acordadas na discussão)

| # | Decisão | Racional |
|---|---|---|
| D1 | **init valida estado cripto** e bloqueia com `.aes` sem cofre | Fatura F1/F2 na raiz da instalação |
| D2 | **`load_or_create_vault` recusa criar salt novo com `.aes` presentes** (`VaultMissingError`) | Fatura F1 no runtime, não só no init |
| D3 | **Sentinela substituível quando `archived_profiles()==0`** (confirmação explícita) | Com 0 `.aes` a sentinela nada protege; fatura F3 |
| D4 | **Export em dois fluxos**: otimista recusa com `.aes`>0; **fluxo catastrófico** aceita cópia de pastas (rsync/HD) via manifest embutido | O manifest `{aes_count, salt_fp, sentinel}` torna legível um backup fora da CLI estruturada (Live USB, SO morto). O usuário explicitou: otimista não aceita `.aes`>0; catastrórico precisa aceitar paste |
| D5 | **Troca de senha por fases monotônicas retomáveis** (CLI v1; wizard UI v2 depois) | Reusa guardas existentes; crash por fase retomável via `runtime_state` |
| D6 | **DB permanece plaintext nesta fase** — a decisão de destino (SQLCipher, `db_key` HKDF) está registrada como P4 do mestre v2 (Fase 2); desnecessário ADR: flag de opt-out foi vetada (**DB sempre cifrado**) | Boot pré-auth depende do DB; migrar requer FS-mode (R7 do mestre) — fora do escopo da Fase 1 |
| D7 | **On-board v1 API-first** (setup/state + restore-backup com prova de senha contra **todos** os `.aes`), UI enxuta | Continuidade: 0 `.aes` → "Iniciar cofre"; backup → "Restaurar", com atestação antes de aceitar |
| D8 | **Restauração por pasta suportada**: `init`/`setup` entendem paste/rsync das pastas do backup (âncora §4.7), não só o bundle | O cenário catastrófico (D4) exige caminho guiado na máquina nova |

Fora de escopo (v1): wizard de troca de senha na UI; cifragem do DB (Fase 2 do mestre v2, SQLCipher); selo dos metadados (Fase 3 do mestre); backup físico automático (Fase 4 do mestre).

## 3. Invariantes de design (obedecidos por todos os itens)

- I1 — senha mestra nunca em disco/log/rede; só 32 B derivados em RAM. Sem exceção neste plano.
- I2 — toda etapa de cifragem passa pelo guard `assert_key_matches_archives` já antes das atuais; mutações de perfil continuam sob `profile_ops()`.
- I3 — nenhuma fase é atômica global: estado durável em `runtime_state`, retomável, uma escrita de fase por vez.
- I5 (R5 do mestre) — **namespace `vault.*` já nesta fase**: chave `runtime_state["vault"]` (`{"mode": …, "stage": …, "started_at": …}`); v2 adiciona subcampos, sem migração.
- I4 — formatos e contratos atuais permanecem: PWM2, salt 16 B, 600k iterações, TTLs/cookies e mensagens de erro textuais inalterados.

## 4. Implementação

### 4.1 D1 — guarda no `pwm init` (`pwm/cli.py`)

Antes de tocar qualquer coisa (dirs/DB/`.env`), medir:

```
aes_manager = nº de .aes em PROFILES_DIR
aes_real    = nº de .aes em REAL_ARCHIVE_DIR
vault_ok    = vault.json existe
sentinel_ok = sentinel_exists()
```

| Estado | Comportamento |
|---|---|
| `aes==0` (ambos) | fluxo atual (cofre nasce no primeiro unlock) |
| `aes>0` + vault + sentinela | aviso: "restauração detectada: os `.aes` só abrem com a senha mestra do backup" |
| `aes>0` sem vault **ou** sem sentinela | **exit 1 absoluto**, sem flag de escape — instrução: restaurar `vault.json` + `key-sentinel.aes` do backup (caminhos D4/D8); backup perdido ⇒ `.aes` irrecuperáveis — nada pode avançar por cima disso. Caminho oficial de "começar do zero": parar o serviço → remover `DATA_DIR` → `pwm init` recria estrutura consistente com a versão do runtime (decisão #4 do §7) |

### 4.2 D2 — guard em `load_or_create_vault` (`pwm/vault.py`)

- `archived_profiles() > 0` e vault ausente → `raise VaultMissingError` (nova exceção); mensagem **genérica**: "salt ou senha mestra incorreta ou ausente" (não discrimina a causa) + instrução de restaurar `vault.json` ou `pwm vault import`.
- HTTP: **409** em toda superfície consumidora (decisão #3 do §7).
- Vault ausente com `archived_profiles()==0` → criação atual mantida.
- Consumidores (`get_vault_salt` → crypto-params; `derive_vault_key`) propagam 409 explícito — nunca gera salt novo sob `.aes`.

### 4.3 D3 — sentinela substituível em 0 `.aes`

- `adapter/routes/auth.py`, fluxo de unlock: sentinela divergente + `archived_profiles()==0` → `409 {"detail": "SENTINEL_ORPHAN", "replacable": true}`; requisição seguinte com campo `replace_sentinel: true` → `invalidate_sentinel()` + `create_sentinel(key)` + `store.set_key` → 204.
- Com `.aes>0`: comportamento atual (401, mensagem `SENTINEL_MISMATCH`).
- CLI sem alteração (não usa sentinela no caminho interativo).

### 4.4 D4 — export/import com manifest (`pwm/vault.py`, `pwm/cli.py`)

Membro embutido no bundle:

```
manifest.json = {"format": "pwm-vault-export", "version": 1,
                 "aes_manager": n, "aes_real": n,
                 "salt_fp": "<hex dos 8 primeiros bytes do salt>",
                 "sentinel": bool, "created_at": ISO}
```

- **Fluxo otimista**: `pwm vault export --plaintext` → exit 1 se `aes_manager>0` ou `aes_real>0`. Export sem flag mantém o comportamento atual (estado misto permitido com warning + contagens — é também a rota de recuperação catastrófica enquanto a CLI ainda responde).
- **Import** (`pwm vault import` + D7): lê manifest; reporta `.aes` esperados e a exigência de senha de origem; `salt_fp` divergindo do vault em disco → exige confirmação (CLI: prompt; API: campo `confirmed`).
- README.txt do bundle: tabela dos dois fluxos (exportado vs paste de HD) e exigência de senha.

### 4.5 D5 — troca de senha mestra por fases (novo: `pwm vault change-master-password`)

- Precondições (validadas antes): `pending_lock` vazio, `reconcile_pending==false`, nenhum perfil em uso (`running_profile_dirs()` vazio), serviço parado recomendado (watcher não mutar); sentinela conferida no início (senha **atual** digitada corretamente).
- `runtime_state["vault"] = {"mode": "password_switch", "stage": "decrypt"|"reconfirm"|"reencrypt", "started_at": ISO}` (namespace R5 do mestre) — retomada: reexecutar o comando na fase em curso é idempotente (presença de dir/`.aes` decide a ação).
  - **Fase decrypt**: descriptografa todos os `.aes` dos dois namespaces para diretórios (na cifra reversa de `lock_all`, sem tocar personas/estados). Perfil em uso → `skipped {reason: in_use}`.
  - **Fase reconfirm**: nova senha (entrada + confirmação) → `create_sentinel(new_key)` — seguro: nenhum `.aes` no meio.
  - **Fase reencrypt**: cifra todos os diretórios restantes (guard trivialmente passa: 0 `.aes`).
- Relatório por fase: `{decrypted, reencrypted, skipped, failed}` — abort em erro por perfil, com retomada segura.
- Wizard da UI em SSE (estilo `/actions/apply`) registrado em §6.

### 4.6 D7 — on-board v1

Novas rotas (prefixo `/api/setup`, **JWT válido**):

| Rota | Req | Comportamento |
|---|---|---|
| `GET /api/setup/state` | — | `{"vault_present", "sentinel_present", "archives": {"manager": n, "real": n}, "vault": {…}\|null}` (objeto `vault.*` da Heizung Fase 1) — alimenta "Iniciar cofre" vs "Restaurar backup" |
| `POST /api/setup/restore-backup` | tar upload + `{aes_key_b64 derivada com o salt do bundle, confirmed}` | valida manifest → cliente deriva com o salt **do bundle** (análogo a `/config/crypto-params`) → prova **todos** os `.aes` (não apenas os 3 menores) → sucesso: `safe_extractall`, mescla scripts, invalida sentinela, 204; falha → 409 (senha de origem exigida) |

- UI (mínimo): `SetupView` com as duas opções, inserida no FSM do auth — aparece quando sentinela ausente e setup não aceito.
- Fim do setup: sentinela nova criada + `.aes` abríveis = **comportamento padrão** — 409/401 reassumem.

### 4.7 D8 — restauração por pasta (documentada + garantida)

- `docs/reference/operations.md` ganha a seção "Backup e troca de máquina": as 5 pastas (`~/.local/share/pwa-manager/` exceto `pwm.log`; `~/.config/pwa-manager/.env`; `~/.config/pwa-manager/config.json`; `~/.local/share/firefoxpwa/` + variante Flatpak; `~/.local/share/applications/FFPWA-*.desktop`), o procedimento "colar antes da instalação" com o serviço **parado** e o fluxo catastrófico (Live USB → rsync).
- Regressão fechada por D1/D2: paste incompleto (`.aes` sem vault) **nunca** avança com salt novo.

## 5. Testes e aceitação

Por item, padrão pytest do repo:
- T-init: matriz completa dos 3 estados (fixtures), incluindo `.env` restaurado.
- T-guard: `VaultMissingError` → 409 com mensagem genérica ("salt ou senha mestra incorreta ou ausente") com `.aes`+vault ausente; criação normal com 0 `.aes`.
- T-sentinela: divergente+0 `.aes` → 409 `replacable` → replace+204; divergente+`.aes`>0 → 401 (sem regressão).
- T-export/import: manifest embutido; `--plaintext` recusa com `.aes>0` (exit 1 uniforme); import reporta contagens; `salt_fp` comparação/confirmação.
- T-change (`change-master-password`): fases completas; retomada por fase via `runtime_state["vault"]`; `skipped {in_use}`; precondições.
- T-setup: state (objeto `vault`); restore-backup happy path e senha inválida; prova contra todos os `.aes`; 409 genérico de vault ausente.
- T-init-zero: caminho "começar do zero" (DATA_DIR removida → init recria) consistente após o bloqueio absoluto.
- T-regressão: suite atual inteira verde; gates `pytest`, `ruff`, `mypy`, `node --check` (UI), `bash -n`/`systemd-analyze verify` quando aplicável.

## 6. Follow-ups registrados (fora de v1)

- Wizard de troca de senha na UI (todas as fases com SSE e retomável).
- `key_opens_all_archives` (prova completa para o setup), generalizando `key_opens_any_archive`.
- ADR-0001: fechamento com evidências após a Fase 2 do mestre (P6).
- Backup físico automático (systemd timer → bundle ou HD externo).
- On-board fase 2: import de config do firefoxpwa guiado.

## 7. Decisões fechadas (§7 anterior resolvido na revisão)

| # | Questão antiga | Decisão final |
|---|---|---|
| 1 | Nome do comando | **`pwm vault change-master-password`** (§4.5 já reflete) |
| 2 | `--plaintext`: exit 1 vs exit 2 | **`exit 1` uniforme** — recusa por estado (pedido válido, condição impediu) segue a convenção do resto da CLI (`lock`, `deps-check`, `recovery --strict`); exit 2 é para erro de sintaxe, inaplicável |
| 3 | HTTP do `VaultMissingError` | **409** sempre, com mensagem **genérica**: "salt ou senha mestra incorreta ou ausente" (não discrimina qual — evita dica de enumeração para inspeção externa) |
| 4 | Bloqueio do init + escape | **Sem flag de escape** — bloqueio absoluto. "Começar do zero" = caminho oficial documentado: parar serviço → remover pasta de dados (`DATA_DIR`) → `pwm init` recria tudo, garantindo consistência entre versão do runtime e estado em disco |
| 5 | Namespace de estado (R5 do mestre) | **`runtime_state["vault"]` já nesta fase** (`{"mode": "password_switch", "stage": …}`) — v2 adiciona subcampos, sem migração futura |
