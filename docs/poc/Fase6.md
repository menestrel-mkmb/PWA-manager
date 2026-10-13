# Fase 6 — Estabilidade & Integração com o Linux

> Documento de planejamento. **Nenhuma implementação começa antes deste plano
> ser aprovado.** Assume a Fase 5 concluída (branch `poc/fase5`, suíte verde,
> cobertura 92%).

---

## 0. Objetivos macro (o que define "estável" para este projeto)

1. **Ocultar apps corporativos fora do horário** — desabilitar uma persona (ou
   todos os vínculos de um site) remove os PWAs correspondentes do menu do DE.
2. **Criptografar dados sensíveis de perfil em repouso** — em caso de hijack,
   apenas as personas/sites ativos estão expostos; os inativos ficam
   criptografados no disco.
3. **Recuperação independente da máquina** — com a senha mestra e as pastas
   criptografadas (estado estacionário), é possível formatar, reinstalar o
   manager e descriptografar em outro computador ou num rescue Linux.
4. **Modularidade de DE** — KDE, GNOME e derivados (Cinnamon); `.desktop` é
   global, mas o cache de menu do DE precisa ser atualizado.

Objetivo transversal: **resiliência** — nenhuma operação destrutiva pode
resultar em perda de acesso; erros viram estado visível e retomável.

---

## 1. Decisões de arquitetura (fechadas com o usuário)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| D1 | Modelo de chave p/ recuperação | **`vault.json` portátil** co-locado a `data/profiles/`, não-secreto, incluído no backup. Rescue = senha + pastas + `vault.json`, sem depender do DB. |
| D2 | Escopo da cripto | **Profiles reais do firefoxpwa** (`~/.local/share/firefoxpwa/profiles/<P>/`). |
| D3 | Granularidade | **Por site**, com semântica de **OU** entre personas; a unidade criptográfica é o **profile** real. |
| D4 | App em uso | Estado **`pending`** (não `skipped` silencioso): não criptografa nem oculta, **avisa de forma persistente** e entra numa **lista de retry** reexecutável após fechar o app. |

Premissas confirmadas:
- Profile compartilhado por sites de personas diferentes permanece em claro se
  **qualquer** site dele estiver ativo (decorrência do OU).
- `pending_lock` é estado operacional transitório, persistido no DB.

Pendência de confirmação (assumida como "sim" salvo objeção):
- Adiar **cripto e ocultação juntas** enquanto houver app em uso (retry faz os
  dois). Alternativa: ocultar o `.desktop` imediatamente e adiar só a cripto.

---

## 2. Modelo de estado efetivo

### 2.1 Definições

```
site_ativo(s)    = OR( persona.enabled  |  persona ∈ personas_que_contêm(s),
                                             persona.id ≠ 'all' )
profile_ativo(P) = OR( site_ativo(s)    |  s.profile_id == P )
profile_inativo(P) = NOT profile_ativo(P)

install_mode ativo  =>  site_ativo(s) = true para todo s
```

Regras:
- **`all` é view**, não membership: sempre contém todos os sites e `enabled=1`.
  Se incluída no cálculo, nada nunca desativa. **Excluir do OU.**
- O `.desktop` é por **site** (`app_id`); a cripto é por **profile real**.
- Um profile só criptografa quando **todos** os seus sites caem.

### 2.2 Módulo novo `pwm/effective.py`

```python
@dataclass(frozen=True)
class EffectiveState:
    active_sites: frozenset[str]
    inactive_sites: frozenset[str]
    active_profiles: frozenset[str]
    inactive_profiles: frozenset[str]
    install_mode: bool

def compute_effective_state() -> EffectiveState: ...
def plan_actions(state: EffectiveState) -> ActionPlan: ...
```

`ActionPlan` descreve, de forma idempotente e segura:
```python
@dataclass
class ActionPlan:
    encrypt_profiles: list[str]   # profiles que devem virar .aes
    decrypt_profiles: list[str]   # profiles que devem voltar a dir
    hide_sites: list[str]         # app_ids -> .deskcrypt
    show_sites: list[str]         # app_ids -> .desktop
```

`plan_actions` consulta o filesystem (dir vs `.aes`, `.desktop` vs `.deskcrypt`)
para não repetir trabalho — reaproveita a idempotência já existente em
`desktop.toggle_visibility` e no lock.

---

## 3. Fase A — Cofre portátil + caminho de restore

> Pré-requisito de todas as outras fases. Sem isso, nada é recuperável.

### A1. `pwm/vault.py` (novo)

Formato `data/vault.json` (permissão `0600`, **não-secreto**):
```json
{
  "version": 1,
  "kdf": "PBKDF2-SHA256",
  "iterations": 600000,
  "salt_b64": "<16 bytes base64>",
  "created_at": "<ISO-8601>"
}
```

API:
```python
def load_or_create_vault() -> dict      # cria salt na primeira execução
def get_vault_salt() -> bytes
def derive_vault_key(master_password: bytes) -> bytes   # PBKDF2(master_pw, salt, iterations)
def export_bundle(dest: Path) -> Path   # profiles/ + vault.json + README.txt (tar.gz)
def import_bundle(src: Path, dest_dir: Path) -> None
```

Config (`pwm/config.py`): `VAULT_PATH = Path(os.environ.get("PWM_VAULT_PATH", DATA_DIR / "vault.json"))`.

**Migração**: se `vault.json` não existir mas o DB tiver `runtime_state.crypto_salt`,
criar o `vault.json` a partir dele (instalações existentes continuam funcionando).

`pwm/session.py::get_session_salt()` passa a delegar para `vault.get_vault_salt()`.
O `crypto_salt` no DB vira legado (mantido só para migração).

### A2. Unificação da base de derivação

Todos os pontos passam a usar a **vault key** (nunca a senha crua nem a chave
de sessão ad-hoc):
- `pwm/crypto.py::derive_key(password, salt, iterations=None)` — permitir
  `iterations` explícito (default `settings.pbkdf2_iterations`).
- `pwm/session.py::secure_lock(vault_key, ...)` — semântica explícita.
- `adapter/routes/actions.py` / `adapter/main.py` — continuam passando a chave
  da RAM (que agora **é** a vault key, pois o browser deriva de `vault.json`).
- `pwm/cli.py::lock` — deriva a vault key da senha digitada antes de chamar
  `secure_lock`.
- `adapter/routes/recovery.py` — `archive_profile`/`resolve_pending_complete`
  recebem a vault key (chave da sessão), consistente com a CLI.

`/api/config/crypto-params` (`adapter/routes/system.py:35`) passa a ler salt e
iterations do `vault.json` via `vault.get_vault_salt()` (mesmo contrato atual).

### A3. Restore / unlock (caminho que hoje não existe)

**Bug a corrigir primeiro**: `pwm/session.py::_pack_profile` produz um blob
`relpath\x00content` concatenado que **não é parseável** (conteúdo pode conter
`\x00`). Trocar por **TAR determinístico** (`tarfile`) e implementar o inverso
`_unpack_profile(blob, dest_dir)`.

```python
def restore_profile(profile_id: str, vault_key: bytes) -> Path
def restore_profiles(profile_ids: Iterable[str], vault_key: bytes) -> dict
```

- Extrai para `profiles/.tmp-<id>/` e faz `os.replace` atômico para o destino.
- Aborta se o destino já existir como dir (não destrutivo).
- CLI: `pwm restore <profile_id> [--all]`; `pwm unlock` como alias de negócio
  (descriptografa os profiles ativos do estado efetivo).
- API: `POST /api/actions/restore` `{profile_ids: [...]}`.

**Compatibilidade**: `.aes` antigos (formato `rel\x00`) são detectados na
leitura; se não parsearem como TAR, aplica-se o parser legado. Sem perda.

### A4. Export / import para rescue

- `pwm vault export --dest <path.tar.gz>` empacota `profiles/` + `vault.json` +
  `README.txt` (instruções de restore).
- `pwm vault import <path.tar.gz>` restaura em `data/`.

### A5. Guardas de teste (Fase A)

- `tests/test_vault.py`: criação, estabilidade do salt, migração DB→vault,
  `derive_vault_key` determinística.
- `tests/test_restore.py`: pack→encrypt→**apagar DB inteiro**→derivar só com
  senha+vault.json→decrypt→unpack; roundtrip com árvore de arquivos binários
  (incluindo `\x00`).
- `tests/test_rescue.py` (caos): simula formatação — apaga `data/` inteiro,
  mantém um tarball de `profiles/`+`vault.json`, restaura e descriptografa.

### A6. Critério de aceite da Fase A

> Encriptar com a senha P → apagar todo o `data/` → restaurar apenas
> `profiles/` + `vault.json` → `pwm restore --all` com P → dados intactos.

---

## 4. Fase B — Cripto dos profiles reais + estado efetivo + pendências

### B1. Mapeamento de identidades

> ⚠️ **Correção empírica (Fase D):** a revisão inicial supôs que
> `sync.py:53` (`personas.id`) estava errado e `recovery.py:74`
> (`sites.profile_id`) certo. Os dados reais mostram o oposto para o store
> gerenciado: `data/profiles/*.aes` é keyed por **persona id** (8 hex, ex.
> `04bbcc25.aes`), enquanto `sites.profile_id` são ULIDs dos profiles
> **reais** do firefoxpwa (`~/.local/share/firefoxpwa/profiles/`). São dois
> namespaces distintos e não devem ser cruzados.
>
> Correção aplicada: `pwm/db.py` expõe `managed_persona_ids()` e
> `managed_profile_ids()`; `sync.py` e `recovery.py` usam o primeiro para
> `data/profiles/`, e o store real é reconciliado por `effective.apply_state`.

- `site → profile real` vive em `sites.profile_id` (`pwm/db.py:26`).
- `persona → sites` em `persona_sites`.
- Store gerenciado `data/profiles/` → namespace de **persona id**.
- Store real do firefoxpwa → namespace de `sites.profile_id` (Fase B).

### B2. `pwm/profiles_io.py` (novo) — profiles reais

- `REAL_PROFILES_DIR = $XDG_DATA_HOME/firefoxpwa/profiles` (override
  `PWM_REAL_PROFILES_DIR` para testes).
- `profile_path(profile_id) -> Path`.
- `is_profile_in_use(profile_id) -> bool`: checa `.parentlock` e `lock` e, como
  fallback, `lsof +D <dir>` (timeout curto). **Corrige** o atual `.lock` de
  `pwm/session.py:103`, que não é a convenção do Firefox.

### B3. `pwm/session.py` — encriptar/descriptografar profile real

```python
def lock_profile(profile_id, vault_key, force=False) -> LockResult
def unlock_profile(profile_id, vault_key) -> UnlockResult
```

- `lock_profile`: checa uso → se em uso e não `force`, retorna
  `LockResult(status="pending", reason="in_use")`; senão TAR → encrypt atômico
  (`pwm/crypto.py`) → remove dir. **Backup de segurança** opcional antes de
  remover (`.bak` do `.aes`).
- `unlock_profile`: decrypt → unpack em tmp → rename atômico.

### B4. `apply_state()` + `pending_lock`

Módulo `pwm/effective.py` (ou `pwm/state.py`):
```python
def apply_state(plan: ActionPlan, vault_key: bytes, force=False) -> ApplyReport
def retry_pending(vault_key: bytes, force=False) -> ApplyReport
```

- Para cada `encrypt_profiles`: `lock_profile`; se `in_use` → `pending_lock.add`.
- Para cada `decrypt_profiles`: `unlock_profile`.
- Aplica `hide_sites`/`show_sites` (D4: adiados se o profile cair em pending).
- `pending_lock` em `runtime_state["pending_lock"]`:
  `{kind, id, app_id, reason, since}`.

### B5. Wiring

- `POST /api/personas/{id}/toggle` (`adapter/routes/personas.py:136`) e
  `POST /api/personas/{id}/sites` chamam `compute_effective_state` +
  `apply_state`.
- Lock global (`/api/actions/lock`, shutdown do lifespan) passa a usar o
  estado efetivo + vault key.
- Instalação automática já ativa (install mode) ⇒ `compute_effective_state`
  retorna tudo ativo; nenhuma cripto/ocultação é aplicada nesse modo.

### B6. CLI

- `pwm lock` continua o lock global, mas imprime bloco de pendências.
- `pwm pending` lista.
- `pwm retry [--id]` reverifica uso e reaplica.

### B7. API de pendências

- `GET /api/actions/pending` e `POST /api/actions/retry`.
- Respostas incluem `{app_id, name, reason, since}` para a UI.

### B8. Guardas de teste (Fase B)

- `tests/test_effective.py`: OU entre personas; exclusão de `all`; install mode;
  site em 3 personas com 1 habilitada permanece ativo; profile compartilhado só
  inativa quando todos os sites caem.
- `tests/test_real_profiles.py`: lock/unlock de profile real com TAR; detecção
  `.parentlock`; `force`.
- `tests/test_pending.py`: app em uso → pending; fecha → retry resolve;
  persistência em `runtime_state`; UI/API contract.

### B9. Critério de aceite da Fase B

> WhatsApp em 3 personas: desabilitar 2 → permanece descriptografado e visível.
> Desabilitar a 3ª → profile criptografa e `.desktop` oculta. App aberto →
> fica `pending` com aviso. Fechar → `pwm retry` criptografa e oculta.

---

## 5. Fase C — Integração desktop

### C1. Wiring de visibilidade

- `apply_state` já emite `hide_sites`/`show_sites`; usar
  `pwm/desktop.py::toggle_visibility(app_id, hide)`.
- Mapear `sites.app_id` → arquivo `<app_id>.desktop` em
  `~/.local/share/applications` (validar convenção do firefoxpwa; adicionar
  teste com fixtures).

### C2. Recarga de menu do DE

- Corrigir `pwm/desktop.py:68-76`: usar `update-desktop-database <dir>` em
  **todos** os DEs (KDE/GNOME/Cinnamon). `gtk-update-icon-cache` só é
  relevante para ícones.

### C3. Reconciliação

- `firefoxpwa site update` re-aplica integração e recria o `.desktop`.
- Novo check no `run_sync` (`pwm/sync.py`): comparar `desktop_files.is_hidden`
  com o estado real do filesystem; anomalia `desktop_visibility_drift` com
  resolução `reapply`.

### C4. Guardas

- `tests/test_desktop.py` (estender): recarga chama o comando certo por DE;
  reconciliação detecta `.desktop` recriado.
- Teste de integração: persona desabilitada → `.desktop` ausente; habilitada →
  presente.

---

## 6. Fase D — Detecção firefoxpwa

### D1. `pwm/firefoxpwa.py` (novo)

- `list_sites()` / `list_profiles()` via `firefoxpwa profile list` (parse), com
  fallback para o parse atual de `config.json`
  (`adapter/routes/system.py:161`).
- Detectar `site uninstall` (site no DB, fora do firefoxpwa) → hoje `stale_site`
  já existe (`pwm/sync.py:20`), mas só marca `forget`; decidir ação padrão.

### D2. Reconciliação fora do modo instalação

- Watcher atual só roda no install mode. Adicionar verificação periódica leve
  (ou on-demand no `run_sync`) para mudanças externas.

### D3. Corrigir identidade

- Implementado: `managed_persona_ids()` / `managed_profile_ids()` em
  `pwm/db.py`; `sync.py` e `recovery.py` agora usam o namespace de persona
  para `data/profiles/` (corrigiu o bug de anomalias falsas em massa do
  `recovery.py`, que usava `sites.profile_id`).
- Store real é reconciliado on-demand por `effective.apply_state`.

---

## 7. Fase E — Hardening & release

- ✅ JWT com **secret dedicado** (`pwm/security.py::get_jwt_secret`), gerado e
  persistido em `runtime_state.jwt_secret` (nunca no `vault.json`, que é
  exportado). `get_session_id` aceita o hash admin apenas como compat de
  tokens pré-migração.
- ⏳ Tag `v1.0.0-stable` — pendente de aprovação explícita do usuário.
- ✅ Docs atualizadas (`docs/poc-validation-final.md`, `cmds.txt`).
- ✅ Relatório final de validação.
- Suíte verde, `ruff`/`mypy` limpos, cobertura 91% (core ≥ 85%).

---

## 8. Alterações de schema/DB

- `runtime_state["pending_lock"]` (lista) — novo.
- `runtime_state["crypto_salt"]` — legado (migração para `vault.json`).
- Nenhuma migração de tabela prevista; `desktop_files` já cobre visibilidade.
- Se necessário rastrear estado por profile: avaliar tabela `profile_state`
  (`profile_id`, `encrypted`, `in_use`, `updated_at`) — só se `runtime_state`
  ficar insuficiente.

---

## 9. Alterações de UI

- **Banner persistente** no Dashboard: `⚠ N pendências de lock` (só some quando
  zera), com painel `PendingPanel.js` (novo) listando `{app, motivo, tempo}` e
  botão **"Tentar novamente"** por item e global.
- `Dashboard.js` / `dashboard.js` store: carregar pendências no `load()` e após
  toggles; nunca esconder o banner automaticamente.
- Reaproveitar `ActionLog` para registrar tentativas e resultados.

## 10. Alterações de CLI

- `pwm pending`, `pwm retry [--id]`, `pwm restore <id> [--all]`,
  `pwm vault export/import`.
- `pwm lock` passa a imprimir bloco de pendências destacado.

## 11. Ordem de execução e commits

1. **A** (vault + restore + testes de resgate) — commit `feat(vault): ...`
2. **B** (effective + real profiles + pending) — commit `feat(profiles): ...`
3. **C** (desktop) — commit `feat(desktop): ...`
4. **D** (firefoxpwa) — commit `feat(firefoxpwa): ...`
5. **E** (hardening/release) — commit `chore(release): ...`

Cada commit: suíte verde + `ruff` + `mypy`, com guardas criadas **antes** do
fix (regra da casa, `cmds.txt:140`).

---

## 12. Riscos e mitigações

| Risco | Mitigação |
| :--- | :--- |
| Corromper profile real ao criptografar | `.aes` atômico antes de `rmtree`; backup opcional; rollback on error |
| Perder dados na migração do blob `rel\x00` | Parser legado + TAR novo; testes de compatibilidade |
| App aberto / workspace esquecido | `pending` + aviso persistente + `retry`; `--force` consciente |
| `.desktop` recriado por `site update` | Reconciliação `desktop_visibility_drift` |
| Parâmetros KDF mudarem e quebrarem arquivos antigos | iterations persistidas em `vault.json`; fallback settings |
| Formatação no meio de um lock | `pending`/`session_status` no DB; `.aes.tmp` nunca deixa lixo |

## 13. Critérios de aceite finais (v1 estável)

1. Desabilitar vínculos → app some do menu (KDE/GNOME/Cinnamon).
2. App aberto → `pending` **visível**; fechar + retry → criptografa e oculta.
3. Site em várias personas só inativa com **todas** desabilitadas.
4. Profile inativo fica `.aes` no disco (dados reais do firefoxpwa).
5. **Rescue**: copiar `profiles/` + `vault.json` → formatar → reinstalar →
   `pwm restore` com a mesma senha → dados intactos.
6. Suíte verde, `ruff`/`mypy` limpos, cobertura ≥ 85% nos módulos core.
7. Docs atualizadas (validação, troubleshooting, cmds).
