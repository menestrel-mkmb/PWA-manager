# PoC Validation — Final (Fase 6: Estabilidade & Integração Linux)

> Relatório de encerramento da Fase 6, mapeando os objetivos macro aos
> guardas automatizados. Suíte completa verde; `ruff`/`mypy` limpos;
> cobertura total **91%** (meta core ≥ 85%).

## Objetivo 1 — Ocultar apps corporativos fora do horário

- **Regra:** site ativo se QUALQUER persona habilitada o contém; persona
  `all` é view e não conta (`pwm/effective.py`).
- **Evidências:** `tests/test_effective.py::test_site_in_three_personas_one_enabled_stays_active`,
  `::test_all_persona_is_ignored_in_calculation`,
  `::test_plan_actions_hides_desktop_for_inactive_site`.
- **Recarga de menu:** `update-desktop-database` em todos os DEs
  (`tests/test_desktop.py::test_reload_uses_update_desktop_database_on_all_des`).
- **Reconciliação:** `.desktop` recriado por `firefoxpwa site update` vira
  `desktop_visibility_drift`, resolvido por `reapply`
  (`tests/test_sync.py::test_desktop_visibility_drift_detected`,
  `tests/test_phase4_api.py::test_resolve_desktop_visibility_drift_reapply`).

## Objetivo 2 — Criptografar dados sensíveis em repouso

- **Unidade:** profile real do firefoxpwa (`~/.local/share/firefoxpwa/profiles/<P>/`),
  não a cópia do manager (`pwm/profiles_io.py`, decisão D2).
- **Profile compartilhado** cai só quando TODOS os seus sites caem
  (`tests/test_effective.py::test_shared_profile_inactive_only_when_all_sites_inactive`).
- **Evidências:** `tests/test_pending.py::test_apply_state_locks_inactive_profile`,
  `tests/test_effective.py::test_profile_inactive_when_all_its_sites_inactive`.

## Objetivo 3 — Recuperação independente da máquina (rescue)

- **Cofre portátil:** `data/vault.json` (salt/KDF, não-secreto) + `profiles/`.
- **Evidência-chave:** `tests/test_rescue.py::test_rescue_after_format`
  (encripta → apaga `data/` inteiro → restaura só `profiles/`+`vault.json` →
  mesma senha → dados intactos).
- **Caminho de restore que antes não existia:**
  `tests/test_restore.py::test_restore_profile_roundtrip`,
  `tests/test_phase6_cli.py::test_api_restore_profiles`.
- **Empacotamento:** `pwm vault export/import`
  (`tests/test_vault.py::test_export_import_roundtrip`).
- **Correção do bug de packing** (`path\x00content` ambíguo → TAR):
  `tests/test_restore.py::test_pack_unpack_roundtrip_with_binary`.

## Objetivo 4 — Modularidade de DE

- Detecção KDE/GNOME/Cinnamon mantida; `.desktop` é global e a atualização
  de cache é universal (`update-desktop-database`).
- `tests/test_desktop.py::test_detect_de_mapping`.

## Resiliência a apps abertos (decisão D4)

- App em uso → status `pending`, **não** criptografa nem oculta, e registra
  aviso persistente + lista de retry.
- **Evidências:** `tests/test_pending.py::test_in_use_profile_becomes_pending_and_keeps_desktop`,
  `::test_retry_after_app_closed_locks_and_hides`,
  `tests/test_phase6_cli.py::test_cli_retry_resolves_after_close`,
  `::test_api_pending_and_retry`.
- **Detecção correta de uso:** `.parentlock`/`lock` (+ lsof), não `.lock`
  (`tests/test_profiles_io.py`).

## Integração firefoxpwa (D1/D2)

- `pwm/firefoxpwa.py` centraliza a leitura do config (removeu-se a inversão
  `pwm → adapter`).
- `stale_site` detectado on-demand fora do modo instalação:
  `tests/test_sync.py::test_stale_site_detected_via_firefoxpwa_config`.

## Correção de identidade (D3)

- Namespaces distintos documentados e testados:
  `data/profiles/` → persona id; store real → `sites.profile_id`.
- `tests/test_db.py::test_managed_identity_namespaces_are_distinct`.
- Corrigido o `recovery.py`, que usava `sites.profile_id` no diretório
  gerenciado e gerava anomalias falsas em massa.

## Hardening

- JWT com segredo dedicado persistido (`pwm/security.py`):
  `tests/test_security.py`.
- Import de sites com UPSERT atômico (corrida watcher×sync).

## Limitações conhecidas

- Cópia de `user.js` do manager (`data/profiles/`) e profiles reais coexistem
  como namespaces separados; unificação futura opcional.
- `firefoxpwa profile list` é usado como complemento; `config.json` continua
  sendo a fonte primária.
- Wipe de memória é best-effort (limitação de Python).
- Tag `v1.0.0-stable` pendente de aprovação.
