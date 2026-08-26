#!/usr/bin/env python3
"""Benchmark da Fase 5: batch-edit + lock com 75 perfis sintéticos.

Gera perfis temporários (PWM_DATA_DIR sandbox), mede:
  A) edição bottom-up user.js em lote   (meta < 5s, zero rollbacks)
  B) secure_lock completo               (meta < 30s — PBKDF2 domina)

Imprime tabela markdown pronta para o poc-validation.md.
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

N = int(os.environ.get("BENCH_N", "75"))

base = Path(tempfile.mkdtemp(prefix="pwm-bench-"))
os.environ["PWM_DATA_DIR"] = str(base / "data")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    from pwm.db import initialize_db
    from pwm.logging_config import setup_logging
    from pwm.profiles import edit_user_js
    from pwm.session import secure_lock

    setup_logging("ERROR")  # benchmark silencioso

    initialize_db()

    # ---- Setup: 75 perfis sintéticos ------------------------------------
    t0 = time.monotonic()
    profiles_dir = base / "data" / "profiles"
    for i in range(N):
        pid = f"bench-{i:03d}"
        d = profiles_dir / pid
        d.mkdir(parents=True)
        lines = "\n".join(f'user_pref("gen.{j}", {j});' for j in range(40))
        (d / "user.js").write_text(lines + "\n")
    setup_s = time.monotonic() - t0

    # ---- A) Batch edit bottom-up ----------------------------------------
    ops = [
        {"action": "add", "line": 10, "content": 'user_pref("bench.added", true);'},
        {"action": "remove", "line": 5},
    ]
    rollbacks = 0
    t1 = time.monotonic()
    for i in range(N):
        try:
            edit_user_js(f"bench-{i:03d}", ops)
        except RuntimeError:
            rollbacks += 1
    edit_s = time.monotonic() - t1

    # ---- B) Secure lock completo ----------------------------------------
    t2 = time.monotonic()
    results = secure_lock(b"bench-master-key-not-a-password", force=True)
    lock_s = time.monotonic() - t2

    edit_ok = edit_s < 5.0 and rollbacks == 0
    lock_ok = lock_s < 30.0 and len(results["encrypted"]) == N

    print(f"""
## Performance Baseline (Fase 5) — {N} perfis

| Métrica | Valor | Meta | Status |
| :--- | --- | --- | --- |
| Setup sintético | {setup_s:.2f}s | — | ℹ️ |
| Batch edit user.js | {edit_s:.2f}s ({N/(edit_s or 1e-9):.0f}/s) | < 5s | {'✅' if edit_ok else '❌'} |
| Rollbacks na edição | {rollbacks} | 0 | {'✅' if rollbacks == 0 else '❌'} |
| Secure lock completo | {lock_s:.2f}s ({lock_s/N:.2f}s/perfil) | < 30s | {'✅' if lock_ok else '❌'} |
| Perfis criptografados | {len(results['encrypted'])}/{N} | {N} | {'✅' if len(results['encrypted']) == N else '❌'} |
""")

    shutil.rmtree(base, ignore_errors=True)
    return 0 if (edit_ok and lock_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
