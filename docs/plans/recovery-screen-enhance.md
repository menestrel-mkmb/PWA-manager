# Recovery screen enhancement — auto-resolve, quarantine and backups

Status: approved design (2026-12-23). Base: `docs/resync-post-encrypt-refactor`
(`d2884f8`). Branch: `refactor/recovery-enhance`.

## Objective

Turn anomalies that have a single safe resolution into **automatic
resolutions**, keep the Recovery screen only for real decisions, and make
every removal/substitution of data recoverable through timestamped encrypted
**Quarantine Copies** managed from a dedicated Backups page.

## Vocabulary

- **Anomalia auto-resolvível**: anomaly with one deterministic, safe
  resolution (`config_drift`, `desktop_visibility_drift`, `catalog_drift`,
  `real_pending_decrypt`, `pending_decrypt`, `orphan_archive`).
- **Anomalia manual**: requires user intent (`unmanaged_decrypted`,
  `real_missing_profile`, real/legacy `missing_profile`) or an
  auto-resolution that failed (in use, permission, lock).
- **Cópia de Quarentena**: timestamped, encrypted, self-contained `.tar.aes`
  capsule created before any data removal/substitution, with a `manifest.json`
  (paths, type, size, sha256) and dual-wrapped content key.
- **Relatório de recuperação**: one-shot post-unlock report of automatic
  resolutions; stays pending until acknowledged ("Ir para dashboard" /
  "Ir para backups").
- **Cópia legada**: old ad-hoc `data/backups/` folders, read-only inventory.
- **Backup completo**: external portable export (`pwm vault export`); never
  includes quarantine capsules.

## Decisions

1. **Automatic resolutions** run during `post_unlock_warmup` (after unlock,
   before `GET /recovery/manifest`):
   - `config_drift` → regenerate config from DB (quarantine current live
     config first when it exists and is a file).
   - `desktop_visibility_drift` → reapply visibility (no capsule: reversible).
   - `catalog_drift` → reapply catalog (no capsule: reversible).
   - `real_pending_decrypt` → quarantine plaintext sensitive entries into a
     capsule and keep `.lock.aes` (refuse if profile in use).
   - `pending_decrypt` → `.aes` always wins; directory is moved into a capsule
     (never overwrite `.aes`).
   - `orphan_archive` → `.aes` moved into a capsule (no overwrite).
   - Failures leave the anomaly in the manifest with the failure reason.
2. **Manual anomalies** block "Ir para dashboard" until resolved. Imported
   personas get their managed artifact directory at creation/import time so
   they no longer produce false `missing_profile`. The `external_install`
   dead type is removed.
3. **Quarantine capsule format** (`data/backups/quarantine/`):
   - `<id>.tar.aes` encrypted AES-256-GCM (PWM2 streaming) with a random
     content key (DEK).
   - Contains `manifest.json` (version, id, timestamps, anomaly type, action,
     origin, entity, restore descriptors, per-entry type/size/sha256) plus
     payload files.
   - `<id>.key` sidecar holds the same DEK wrapped twice: by `meta_key`
     (`HKDF(vault_key, "pwm-meta")`) and by `HKDF(vault_key, "pwm-backup")`,
     with KDF salt/iterations embedded for standalone recovery.
   - Creation is atomic and verified (`decrypt_check`) before the live
     mutation; restore decrypts and verifies **all** manifest entries into a
     staging dir and aborts with zero changes on any mismatch.
   - Master password switch re-wraps both wraps for the new key (atomic,
     rollback on failure); payload is never re-encrypted.
   - Standalone `pwm backup restore <capsule> --out <dir>` opens with capsule
     + master password only (no DB/manager running).
4. **Backup index in DB** (SQLCipher, schema v5): `quarantine_index` stores
   id, timestamps, anomaly/action/origin, entity id/name, path relative to
   `DATA_DIR`, size, capsule sha256 and markers (`restored_at`,
   `acknowledged_at`). Every listing reconciles index × disk:
   `available`, `missing` (file/key absent/size mismatch) or `corrupt`
   (sha256/decrypt failure). Missing/corrupt entries show warnings in the
   recovery screen and Backups page; restore is disabled; "remove reference"
   is available; never auto-deleted.
5. **Restore** is explicit user action (no new auto-report next login):
   - verifies capsule; creates a new quarantine capsule of the current target
     state before replacing;
   - refuses profiles in use; applies all-or-nothing;
   - metadata snapshots restore additively (`INSERT OR IGNORE`), never
     overwrite existing ids; capsule kept and marked `restored_at`;
   - restored `(type, entity_id)` suppresses auto-resolution so the same
     anomaly is not immediately auto-resolved again; manual resolution clears
     the suppression.
6. **Backups page**: Configuração → Backups. Lists capsules (date, cause,
   entity, size, status, path), total disk usage, restore, delete, and
   **Apagar antigos** (keep most recent per `(anomaly_type, entity_id)`,
   confirmation with count/bytes). No automatic pruning. Legacy copies appear
   as read-only inventory and never enter delete-old.
7. **Auto-resolution report**: stored in `runtime_state` (`recovery_auto_report`)
   until acknowledged. Manifest includes `report_pending`, `auto_resolved`
   cards (entity, type, action, impact, quarantine path/status) and
   `backup_issues`. `Report` persists across reload; "Ir para backups" always
   available; "Ir para dashboard" only when no manual anomaly.
8. **Runtime sync**: re-importing an `app_id` that has an unresolved `removed`
   event restores persona links from that event (multi-OS shared DB support
   without machine identity).
9. **Docs / reference** updated for the new anomaly matrix and quarantine
   lifecycle. Quarantine capsules stay inside `DATA_DIR` and are not included
   in `pwm vault export`.

## Implementation slices

1. Backend quarantine module, schema v5 index, atomic capsule create/open/
   restore/delete/delete-old, standalone CLI, password-switch rewrap.
2. Auto-resolver + report persistence + manifest enrichment (named entities,
   backup issues) + warmup hook; manual resolve creates capsules and clears
   suppression; persona import artifact fix; external_install removal;
   runtime-sync link restoration.
3. Backups API + recovery manifest/ack endpoints.
4. UI: RecoveryView report/cards, ConfigBackupsView, sidebar/store, i18n
   pt-BR/en-US.
5. Tests (unit + API + static UI) and docs updates.

## Out of scope

- Automatic pruning/retention.
- Machine identity per OS or per-OS runtime catalogs.
- Full re-encryption of capsule payloads on password switch.
- Including quarantine capsules in `pwm vault export`.
