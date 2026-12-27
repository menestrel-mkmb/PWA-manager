// Mapas compartilhados entre RecoveryView e ConfigBackupsView.
export const TYPE_KEYS = {
    unmanaged_decrypted: "recovery.type.unmanaged_decrypted",
    orphan_archive: "recovery.type.orphan_archive",
    missing_profile: "recovery.type.missing_profile",
    config_drift: "recovery.type.config_drift",
    pending_decrypt: "recovery.type.pending_decrypt",
    desktop_visibility_drift: "recovery.type.desktop_visibility_drift",
    real_pending_decrypt: "recovery.type.real_pending_decrypt",
    real_missing_profile: "recovery.type.real_missing_profile",
    catalog_drift: "recovery.type.catalog_drift",
    deleted_persona: "recovery.type.deleted_persona",
};

export const DESC_KEYS = {
    unmanaged_decrypted: "recovery.desc.unmanaged_decrypted",
    orphan_archive: "recovery.desc.orphan_archive",
    missing_profile: "recovery.desc.missing_profile",
    config_drift: "recovery.desc.config_drift",
    pending_decrypt: "recovery.desc.pending_decrypt",
    desktop_visibility_drift: "recovery.desc.desktop_visibility_drift",
    real_pending_decrypt: "recovery.desc.real_pending_decrypt",
    real_missing_profile: "recovery.desc.real_missing_profile",
    catalog_drift: "recovery.desc.catalog_drift",
};

export const AUTO_ACTION_KEYS = {
    regenerate: "recovery.autoAction.regenerate",
    reapply: "recovery.autoAction.reapply",
    quarantine: "recovery.autoAction.quarantine",
    quarantine_dir: "recovery.autoAction.quarantine_dir",
    archive: "recovery.autoAction.archive",
};

export const IMPACT_KEYS = {
    regenerated: "recovery.impact.regenerated",
    reapplied: "recovery.impact.reapplied",
    quarantined: "recovery.impact.quarantined",
};

export const STATUS_KEYS = {
    available: "backups.status.available",
    missing: "backups.status.missing",
    corrupt: "backups.status.corrupt",
};

export function formatBytes(value) {
    const n = Number(value || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
    return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}
