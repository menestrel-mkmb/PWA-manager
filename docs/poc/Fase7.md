# Fase 7 — Estabilidade Real: Integração com o firefoxpwa

> Correções da auditoria pós-Fase 6 (problemas P1–P7). A Fase 6 construiu a
> lógica sobre **nomes sintéticos** (`<app_id>.desktop`, `data/profiles/`) em
> vez do layout real do firefoxpwa — por isso os Objetivos 1–3 não funcionam
> de ponta a ponta na máquina real, apesar da suíte verde.

---

## 0. Causa-raiz (evidências)

| ID | Problema | Evidência | Objetivo afetado |
| :-- | :--- | :--- | :--- |
| P1 | `.desktop` real é `FFPWA-<app_id>.desktop`, código procura `<app_id>.desktop` | `ls ~/.local/share/applications` → 88× `FFPWA-*`; `pwm/desktop.py:35`; `pwm/effective.py:102,106` | 1 (ocultar no menu) |
| P2 | Bundle de rescue não inclui `.aes` dos profiles reais | `pwm/session.py:159` grava em `~/.local/share/firefoxpwa/profiles/`; `pwm/vault.py:145` só empacota `data/profiles/` | 3 (recuperação) |
| P3 | "Encerrar sessão" não criptografa profiles reais | `adapter/routes/actions.py` e `adapter/main.py` chamam `secure_lock` (opera em `data/profiles/`) | 2 (cripto em repouso) |
| P4 | Iterações PBKDF2 divergentes | `adapter/routes/system.py:47` usa `settings`; `pwm/vault.py:135` usa `vault["iterations"]` | 3 (unlock/rescue) |
| P5 | Store real não reconciliado no boot | `run_sync`/`run_full_scan` varrem só `data/profiles/` | 2/3 |
| P6 | Docs superestimam; namespaces paralelos | `docs/poc-validation-final.md` | todos |
| P7 | Docstring desatualizada (`runtime_state` → `vault.json`) | `adapter/routes/system.py:41` | — |

**Causa-raiz comum:** não há um único ponto que traduza `app_id` (banco) ↔
`FFPWA-<app_id>.desktop` (SO) ↔ `profile_id` (store real do firefoxpwa).
Cada módulo reinventa o caminho — e erra.

---

## 1. Decisões de arquitetura (fechadas)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| F-D1 | Local dos `.aes` dos profiles reais | **`data/real-profiles/<profile_id>.aes`** (portátil, entra no rescue; desacopla do diretório do firefoxpwa). |
| F-D2 | Lock global ("Encerrar sessão") | **Criptografa todos os profiles reais + oculta todos os PWAs do menu**; apps em uso viram `pending` (decisão D4 mantida). |
| F-D3 | `secure_lock` / `data/profiles/` (cópias persona) | Mantido como legado para recovery de cópias; deixa de ser o caminho principal. |

Layout final:

```
data/
├── profiles/                    # cópias do manager (persona id) — legado
├── real-profiles/<profile_id>.aes   # NOVO: arquivo dos profiles REAIS
├── vault.json                   # salt/KDF (não-secreto)
└── persona_manager.db

~/.local/share/firefoxpwa/profiles/<profile_id>/   # plaintext dos profiles reais
~/.local/share/applications/FFPWA-<app_id>.desktop  # entradas de menu
```

---

## 2. F1 — Resolvedor único de `.desktop` (corrige P1)

**Módulo:** `pwm/desktop.py` (consumido por `pwm/effective.py`, `pwm/sync.py`).

```python
DESKTOP_PREFIX = "FFPWA-"

def desktop_names(app_id: str, ext: str) -> list[str]:
    """Candidatos na ordem real: FFPWA-<id> e, como fallback, <id>."""
    return [f"{DESKTOP_PREFIX}{app_id}{ext}", f"{app_id}{ext}"]

def find_desktop(app_id: str) -> Path | None:
    """Primeiro arquivo existente (.desktop ou .deskcrypt), FFPWA primeiro."""

def desktop_path(app_id: str, hidden: bool) -> Path:
    """Caminho desejado (usado no rename)."""
```

Mudanças pontuais:
- `_get_desktop_path` → usa `find_desktop`.
- `toggle_visibility` → renomeia sempre para o nome canônico
  `FFPWA-<app_id>.deskcrypt` / `.desktop`; `desktop_files.original_name`
  guarda o nome real.
- `detect_visibility_drift` → usa `find_desktop` + verificação de extensão.
- `reapply_visibility` → idem.
- `effective.plan_actions` (linhas 102/106) → `find_desktop(app_id)` e checa
  sufixo, em vez de montar o path.

**Regras de negócio:** manter prefixo configurável (constante), priorizar
`FFPWA-`, e cair para o nome sem prefixo (compat/DEs customizados).

---

## 3. F2 — Archive portátil + rescue unificado (corrige P2)

**Config:** `pwm/config.py`

```python
REAL_ARCHIVE_DIR = Path(
    os.environ.get("PWM_REAL_ARCHIVE_DIR", str(DATA_DIR / "real-profiles"))
)
```

**`pwm/profiles_io.py`:**
- `archive_path(profile_id)` passa a `config.REAL_ARCHIVE_DIR / f"{id}.aes"`.
- `profile_path(profile_id)` continua em `REAL_PROFILES_DIR` (plaintext real).

**`pwm/session.py`:**
- `lock_profile`/`unlock_profile` não mudam a assinatura (usam
  `profiles_io.archive_path`).
- Novo `restore_all(vault_key) -> dict`: varre **ambos** os namespaces —
  `config.REAL_ARCHIVE_DIR/*.aes` → `unlock_profile`;
  `config.PROFILES_DIR/*.aes` → `restore_profile` — e reporta
  `{restored, failed}`.

**`pwm/vault.py`:**
- `export_bundle` empacota `profiles/` (cópias) **e** `real-profiles/`
  (profiles reais) + `vault.json` + README atualizado.
- `import_bundle` já extrai para `DATA_DIR`; garante que `real-profiles/`
  caia em `DATA_DIR/real-profiles` (arcname âncora).

**CLI/API:**
- `pwm restore --all` e `POST /api/actions/restore {all:true}` usam
  `session.restore_all`.

**Migração:** hoje `~/.local/share/firefoxpwa/profiles/` não contém `.aes`,
então não há dados a mover em produção.

---

## 4. F3 — Lock global cobre o store real (corrige P3)

**`pwm/effective.py`:** novo `lock_all(...)`

```python
def lock_all(vault_key, force=False, progress_cb=None, deadline_seconds=None) -> dict:
    """Encerra sessão: criptografa TODOS os profiles reais e oculta o menu.

    Respeita apps em uso (viram `pending`); `progress_cb` mantém o formato
    do SSE (current,total,msg). Retorna {encrypted,failed,skipped}.
    """
```

- Itera `db.managed_profile_ids()` → `session.lock_profile` (respeita
  `is_profile_in_use`; `pending` compartilhado com `apply_state`).
- Para cada site no DB, resolve `find_desktop` e oculta (`FFPWA-*.deskcrypt`).
- `deadline_seconds`: wall-clock; restantes viram `skipped` (motivo
  `deadline`), como em `secure_lock`.

**Wiring:**
- `adapter/routes/actions.py` (`/actions/lock` SSE): trocar `secure_lock` por
  `lock_all`, preservando eventos `progress`/`complete`/`wiped` e o payload
  `{encrypted,failed,skipped}`.
- `adapter/main.py` (shutdown): `lock_all(key, force=True, deadline_seconds=25)`.
- `pwm/cli.py::lock`: `lock_all`.
- `secure_lock` permanece (legado/testes).

---

## 5. F4 — Iterações PBKDF2 de fonte única (corrige P4)

- `adapter/routes/system.py::crypto_params` retorna
  `vault.get_vault_iterations()` em vez de `settings.pbkdf2_iterations`.
- Garante que a chave derivada no browser == `derive_vault_key(senha)` do
  core, mesmo após restaurar `vault.json` de outra máquina.

---

## 6. F5 — Reconciliação do store real no boot (corrige P5)

**`pwm/sync.py`:** novos `AnomalyType` e detecção (read-only), keyed por
`managed_profile_ids()`:
- `.aes` em `REAL_ARCHIVE_DIR` **e** dir em `REAL_PROFILES_DIR` →
  `real_pending_decrypt` (crash no `unlock`);
- referenciado sem dir e sem `.aes` → `real_missing_profile`;
- dir presente para profile inativo → coberto por `apply_state` (não é anomalia).

**`pwm/recovery.py`:** incluir as mesmas categorias no manifesto do
`run_full_scan` (boot hook).

**Resoluções** (`pwm/cli.py resolve` + `adapter/routes/recovery.py`):
- `real_pending_decrypt --action complete` → `unlock_profile` (mantém dir,
  remove `.aes`);
- `real_pending_decrypt --action discard` → mantém `.aes`, remove dir;
- `real_missing_profile --action forget|relink`.

---

## 7. F6 — Documentação (corrige P6/P7)

- Corrigir `docs/poc-validation-final.md`: Objetivos 1–3 só passam a valer com
  F1–F3; marcar explicitamente o que era falso.
- Corrigir docstring de `crypto_params` (salt agora é `vault.json`).
- Atualizar `cmds.txt` com o novo layout (`data/real-profiles/`) e o fluxo de
  rescue unificado.

---

## 8. Estratégia de testes (guardas antes do fix)

Regra da casa: teste de regressão **antes** da correção.

- `tests/test_desktop.py`:
  - `test_toggle_uses_ffpwa_prefix` (fixture `FFPWA-<id>.desktop`),
  - `test_drift_detected_with_ffpwa_prefix`,
  - `test_reapply_with_ffpwa_prefix`,
  - `test_fallback_without_prefix`.
- `tests/test_pending.py` / `tests/test_effective.py`:
  - disable de persona oculta `FFPWA-*.desktop` e cria
    `data/real-profiles/<id>.aes`.
- `tests/test_vault.py`:
  - `test_export_includes_real_profiles`.
- `tests/test_rescue.py`:
  - `test_rescue_real_profile_after_format` (usa `lock_profile`, apaga DB,
    restaura bundle, `unlock_profile`).
- `tests/test_phase6_cli.py`:
  - `test_lock_all_encrypts_real_profiles_and_hides_menu`,
  - `test_api_restore_all_real_profiles`.
- `tests/test_phase4_api.py`:
  - `test_crypto_params_iterations_match_vault`.
- `tests/test_sync.py`:
  - `test_real_pending_decrypt_detected`.

---

## 9. Ordem de execução e commits

| Ordem | Conteúdo | Commit |
| :-- | :--- | :--- |
| 1 | F1 resolvedor `.desktop` | `fix(desktop): resolve FFPWA- prefix for real entries` |
| 2 | F2 archive portátil + rescue | `fix(vault): portable real-profile archives + unified restore` |
| 3 | F3 lock global real | `feat(session): global lock covers real profiles` |
| 4 | F4 parâmetros PBKDF2 | `fix(api): crypto-params read vault iterations` |
| 5 | F5 reconciliação store real | `feat(sync): reconcile real profile store` |
| 6 | F6 docs | `docs(phase7): update validation and layout` |

Cada commit: guardas antes, suíte verde + `ruff` + `mypy`.

---

## 10. Critérios de aceite

1. Desabilitar personas → `FFPWA-<app>.deskcrypt` presente e `.desktop`
   ausente; profile real vira `data/real-profiles/<id>.aes`.
2. App aberto → `pending` visível; após fechar, `pwm retry` criptografa e
   oculta.
3. `pwm vault export` inclui `real-profiles/`; em máquina limpa,
   `pwm vault import` + `pwm restore --all` restaura o profile real.
4. "Encerrar sessão" deixa **todo** profile real em `.aes` e **todo** PWA
   oculto no menu.
5. `crypto-params.iterations == vault.get_vault_iterations()`.
6. Boot (`run_sync`/`run_full_scan`) reporta anomalias do store real.
7. Suíte verde, `ruff`/`mypy` limpos, cobertura ≥ 85% nos módulos core.

---

## 11. Riscos e mitigações

| Risco | Mitigação |
| :--- | :--- |
| `firefoxpwa site update` recriar o `.desktop` oculto | `desktop_visibility_drift` (F1) + `reapply` |
| Mover archive quebrar locks antigos | Hoje não há `.aes` reais; migração trivial + fallback de leitura no diretório antigo |
| `lock_all` no shutdown estourar o timeout do systemd | `deadline_seconds` + `TimeoutStopSec=120` (Fase 5) |
| Renomear `FFPWA-*` afetar o firefoxpwa | Só remove a entrada do menu; launch continua via `firefoxpwa site launch` |
| Divergência de prefixo em DEs futuros | Constante configurável + fallback sem prefixo |

---

## 12. Status de implementação

| Item | Status | Guardas |
| :-- | :--- | :--- |
| F1 resolvedor `FFPWA-` | ✅ | `tests/test_desktop.py` (`test_toggle_uses_ffpwa_prefix`, `test_drift_detected_with_ffpwa_prefix`, `test_reapply_with_ffpwa_prefix`, `test_fallback_without_prefix`); `tests/test_effective.py::test_plan_actions_hides_ffpwa_named_desktop` |
| F2 archive portátil + rescue | ✅ | `tests/test_vault.py::test_export_includes_real_profiles`; `tests/test_rescue.py::test_rescue_real_profile_after_format` |
| F3 lock global real | ✅ | `tests/test_pending.py::test_lock_all_*`; `tests/test_auth_flow.py`; `tests/test_cli.py::test_lock_cli_encrypts_profiles`; `tests/test_phase5_resolutions.py::test_lifespan_shutdown_applies_emergency_lock` |
| F4 iterações do vault | ✅ | `tests/test_phase4_api.py::test_crypto_params_iterations_match_vault` |
| F5 reconciliação do store real | ✅ | `tests/test_sync.py::test_real_pending_decrypt_detected`, `::test_real_missing_profile_detected`, `::test_resolve_real_pending_*`; `tests/test_phase4_api.py::test_resolve_real_pending_decrypt_complete` |
| F6 docs | ✅ | este documento + `poc-validation-final.md` + `cmds.txt` |

**Isolamento de testes:** o sandbox de caos (`tests/chaos`) passou a exportar
`PWM_REAL_PROFILES_DIR`/`PWM_REAL_ARCHIVE_DIR`, evitando que subprocessos
leiam o store real do usuário.

**Verificação final:** suíte verde, `ruff`/`mypy` limpos, cobertura ≥ 85% nos
módulos core.
