# PoC Validation — Final (Fase 6 + correções da Fase 7 + Fase 9)

> Relatório de encerramento, mapeando os objetivos macro aos guardas
> automatizados. Suíte completa verde; `ruff`/`mypy` limpos; cobertura total
> ≥ 85%.
>
> ⚠️ **Correção de escopo (Fase 7):** a primeira versão deste relatório
> afirmava Objetivos 1–3 atendidos, mas o código usava nomes sintéticos
> (`<app_id>.desktop`, `data/profiles/`). A auditoria da Fase 7 revelou que
> o layout real do firefoxpwa é `FFPWA-<app_id>.desktop` e que os profiles
> reais vivem em `~/.local/share/firefoxpwa/profiles/`. As correções F1–F5
> (ver `docs/Fase7.md`) tornaram os objetivos realmente válidos.
>
> ⚠️ **Complemento (Fase 9):** o catálogo do firefoxpwa
> (`config.json`: `sites`/`profiles`) passou a ser controlado de forma
> reversível (catalog lock), a lista de pendências virou acionável e o
> fallback de perfil recriado ganhou resolução segura. Ver `docs/Fase9.md`.

## Objetivo 1 — Ocultar apps corporativos fora do horário

- **Regra:** site ativo se QUALQUER persona habilitada o contém; persona
  `all` é view e não conta (`pwm/effective.py`).
- **Nomes reais (F1):** as entradas do firefoxpwa são
  `FFPWA-<app_id>.desktop`; o resolvedor `pwm/desktop.py::find_desktop`
  prioriza o prefixo e cai para o nome simples.
- **Evidências:** `tests/test_effective.py::test_site_in_three_personas_one_enabled_stays_active`,
  `::test_all_persona_is_ignored_in_calculation`,
  `::test_plan_actions_hides_ffpwa_named_desktop`,
  `tests/test_desktop.py::test_toggle_uses_ffpwa_prefix`.
- **Recarga de menu:** `update-desktop-database` em todos os DEs
  (`tests/test_desktop.py::test_reload_uses_update_desktop_database_on_all_des`).
- **Reconciliação:** `.desktop` recriado por `firefoxpwa site update` vira
  `desktop_visibility_drift`, resolvido por `reapply`
  (`tests/test_desktop.py::test_drift_detected_with_ffpwa_prefix`,
  `tests/test_phase4_api.py::test_resolve_desktop_visibility_drift_reapply`).
- **Catálogo real (Fase 9):** sites inativos saem também do `config.json` do
  firefoxpwa (catalog lock reversível), então a lista dentro do Firefox PWA e
  o `firefoxpwa profile list` convergem. Backup integral + escrita atômica +
  `catalog_drift`/`reapply`
  (`tests/test_catalog.py::test_apply_catalog_suspends_site_and_removes_empty_profile`,
  `::test_catalog_drift_detects_recreated_site`, `::test_restore_catalog_is_idempotent`).

## Objetivo 2 — Criptografar dados sensíveis em repouso

- **Unidade:** profile real do firefoxpwa (`~/.local/share/firefoxpwa/profiles/<P>/`),
  não a cópia do manager (`pwm/profiles_io.py`, decisão D2).
- **Lock global (F3):** "Encerrar sessão" criptografa TODOS os profiles reais
  e oculta o menu (`pwm/effective.py::lock_all`).
- **Profile compartilhado** cai só quando TODOS os seus sites caem
  (`tests/test_effective.py::test_shared_profile_inactive_only_when_all_sites_inactive`).
- **Evidências:** `tests/test_pending.py::test_apply_state_locks_inactive_profile`,
  `::test_lock_all_encrypts_real_profiles_and_hides_menu`,
  `tests/test_effective.py::test_profile_inactive_when_all_its_sites_inactive`.

## Objetivo 3 — Recuperação independente da máquina (rescue)

- **Cofre portátil:** `data/vault.json` (salt/KDF, não-secreto) +
  `data/profiles/` (cópias) + `data/real-profiles/` (profiles reais).
- **Evidência-chave (F2):** `tests/test_rescue.py::test_rescue_real_profile_after_format`
  (lock real → apaga DB/vault → importa bundle → mesma senha → dados intactos).
- **Caminho de restore unificado:** `pwm restore --all` / `POST /api/actions/restore`
  cobrem os dois namespaces (`pwm/session.py::restore_all`).
- **Empacotamento:** `pwm vault export/import` inclui `real-profiles/`
  (`tests/test_vault.py::test_export_includes_real_profiles`).
- **Correção do bug de packing** (`path\x00content` ambíguo → TAR):
  `tests/test_restore.py::test_pack_unpack_roundtrip_with_binary`.
- **Iterações PBKDF2 (F4):** `crypto-params` lê do vault
  (`tests/test_phase4_api.py::test_crypto_params_iterations_match_vault`).

## Objetivo 4 — Modularidade de DE

- Detecção KDE/GNOME/Cinnamon mantida; `.desktop` é global e a atualização
  de cache é universal (`update-desktop-database`).
- `tests/test_desktop.py::test_detect_de_mapping`.

## Resiliência a apps abertos (decisão D4)

- App em uso → status `pending`, **não** criptografa, e registra aviso
  persistente + lista de retry. O menu é ocultado imediatamente (F8-D2).
- **Evidências:** `tests/test_pending.py::test_in_use_profile_pending_but_menu_hidden`,
  `::test_retry_after_app_closed_locks`,
  `tests/test_phase6_cli.py::test_cli_retry_resolves_after_close`,
  `::test_api_pending_and_retry`.
- **Detecção correta de uso:** `.parentlock`/`lock` (+ lsof), não `.lock`
  (`tests/test_profiles_io.py`).

## Pendências acionáveis (Fase 9)

- Nome humano garantido em pendências legadas + estado `in_use` recalculado
  (`tests/test_pending.py::test_get_pending_backfills_human_label_for_legacy_item`,
  `::test_get_pending_annotates_in_use`).
- `POST /api/actions/close` + `pwm kill` encerram o PWA em segundo plano
  (SIGTERM; `--force`/botão "Forçar fechar" = SIGKILL) e reaplicam o lock
  (`tests/test_profiles_io.py::test_terminate_sigterm_then_sigkill`,
  `tests/test_pending.py::test_close_endpoint_terminates_and_retries`).
- UI: banner com altura limitada + modal com "Fechar" (cooldown de 3s) e
  "Forçar fechar".

## Fallback de perfil recriado (Fase 9)

- PWA arquivado lançado recria a MESMA pasta (`profile_id` do catálogo),
  vazia → anomalia `real_pending_decrypt`.
- Resolução segura: descartar a pasta nova e manter o `.aes`; recusa se o
  profile estiver em uso (F9-D4)
  (`tests/test_sync.py::test_real_pending_discard_refuses_when_in_use`).

## Reconciliação e proteção contra sobrescrita (Fase 10)

- **Guarda anti-overwrite:** `lock_profile` nunca sobrescreve `.aes` existente
  com dir presente (`conflict`), evitando perda de dados
  (`tests/test_pending.py::test_lock_refuses_to_overwrite_existing_archive`).
- **Pendências:** perfis ativos nunca viram pendência
  (`::test_get_pending_drops_active_profiles`).
- **Reconciliação:** `/sites/sync` e `/actions/apply` (SSE) aplicam o estado;
  boot sinaliza `reconcile_pending` e a UI reconcilia no unlock
  (`tests/test_phase4_api.py::test_sites_sync_applies_state`,
  `::test_apply_sse_streams_progress_and_complete`,
  `::test_has_encrypted_active_profiles`).
- **Progresso visível:** spinner `X/total` na sidebar, toaster global e log de
  atividade; `catalog_drift` agregado e resolvível pela UI
  (`tests/test_catalog.py::test_catalog_drift_aggregated`).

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
- O catálogo do firefoxpwa agora é controlado reversivelmente (Fase 9); a
  extensão pode cachear a lista em memória e exigir reinício para refletir a
  suspensão.
- Wipe de memória é best-effort (limitação de Python).
- Tag `v1.0.0-stable` pendente de aprovação.
