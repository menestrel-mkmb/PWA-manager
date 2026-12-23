"""Rotas /api/vault — wizard de troca de senha (plano change-master-password-cycle).

Cobre: registro do router (regressão do 404/B1 — o router nunca foi incluso
em adapter/main.py), guard `encrypted_profiles` (D1) e o saga backup →
verify → switch com `backup_id` obrigatório (D2/D5).
"""
import base64
import json

import pytest
from db_helpers import add_site, init_db

from pwm import profiles_io, vault

MASTER = "mestra-vault-api"
NEW_MASTER = "nova-mestra-2026"


@pytest.fixture
def vault_env(api_env, monkeypatch):
    """Cofre + sentinel sob MASTER (prova do unlock) e nenhum perfil em uso
    (o scan de /proc da máquina host não pode poluir o sandbox)."""
    init_db()
    vault.load_or_create_vault()
    key = vault.derive_vault_key(MASTER.encode())
    vault.create_sentinel(key)
    monkeypatch.setattr(profiles_io, "running_profile_dirs", lambda: frozenset())
    return key


def _b64(key: bytes) -> str:
    return base64.b64encode(key).decode()


async def _auth(client, key: bytes) -> None:
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post(
        "/api/auth/unlock",
        json={"aes_key_b64": _b64(key), "confirmed": True},
    )
    assert r.status_code == 204


def _sse_events(text: str) -> dict:
    """Parse mínimo dos blocos event:/data: do SSE-over-fetch."""
    events: dict[str, dict] = {}
    for block in text.split("\n\n"):
        event, data = None, None
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = line[5:].strip()
        if event and data:
            events[event] = json.loads(data)
    return events


# ------------------------------------------------------- regressão 404 (B1)


async def test_status_route_registered(client, vault_env):
    """GET /api/vault/password-switch/status = 200 pós-unlock: o router está
    registrado em adapter/main.py (antes: 404 — vault nunca incluso)."""
    await _auth(client, vault_env)
    r = await client.get("/api/vault/password-switch/status")

    body = r.json()
    assert r.status_code == 200
    assert body["active"] is False
    assert body["preconditions"]["ok"] is True


# ------------------------------------------------------------ guard D1 (.aes)


async def test_status_blocks_on_encrypted_profiles(client, vault_env, api_env):
    await _auth(client, vault_env)
    (api_env / "profiles" / "p1.aes").write_bytes(b"fake")

    r = await client.get("/api/vault/password-switch/status")

    pre = r.json()["preconditions"]
    assert pre["ok"] is False
    assert pre["reason"] == "encrypted_profiles"
    assert ".aes" in pre["hint"]


# ------------------------------------------------- remediação do guard (§11)


async def test_status_includes_remediation(client, vault_env):
    """§11.2: status expõe o bloco `remediation` (flags dos 2 botões do
    check da aba Segurança) junto das precondições."""
    await _auth(client, vault_env)
    rem = (await client.get("/api/vault/password-switch/status")).json()[
        "remediation"
    ]
    assert rem == {
        "sealed_real": 0,
        "sealed_manager": 0,
        "sites_sealed": 0,
        "sites_decrypted": True,
        "can_decrypt_all": False,
        "can_restore_legacy": False,  # 0 selos: nada a restaurar
    }


async def test_remediation_legacy_only_enables_restore(client, vault_env, api_env):
    """§11.5.1: bloqueio SÓ-de-legado (`.aes` do manager, sites limpos) →
    botão A disabled (`can_decrypt_all` False — não reativaria personas à
    toa) e botão B enabled."""
    await _auth(client, vault_env)
    (api_env / "profiles" / "p1.aes").write_bytes(b"fake")

    rem = (await client.get("/api/vault/password-switch/status")).json()[
        "remediation"
    ]
    assert rem["sealed_manager"] == 1
    assert rem["sites_sealed"] == 0
    assert rem["sites_decrypted"] is True
    assert rem["can_decrypt_all"] is False
    assert rem["can_restore_legacy"] is True


async def test_remediation_sealed_site_blocks_restore(client, vault_env, api_env):
    """§11: site com perfil REAL selado → A enabled (há o que descriptografar),
    B disabled até todos os sites estarem limpos (sequência A → B)."""
    add_site("site-a")
    await _auth(client, vault_env)
    from pwm import profiles_io

    aes = profiles_io.archive_path("profile-site-a")
    aes.parent.mkdir(parents=True, exist_ok=True)
    aes.write_bytes(b"fake")

    rem = (await client.get("/api/vault/password-switch/status")).json()[
        "remediation"
    ]
    assert rem["sealed_real"] == 1
    assert rem["sites_sealed"] == 1
    assert rem["sites_decrypted"] is False
    assert rem["can_decrypt_all"] is True
    assert rem["can_restore_legacy"] is False


async def test_restore_unblocks_switch_guard(client, vault_env, api_env, monkeypatch):
    """§10.5: o remédio do hint FUNCIONA — restore do manager consome o
    `.aes` (extração conferida) e o guard desbloqueia; selado SEM dir
    ainda bloqueia."""
    from pwm import profiles_io

    monkeypatch.setattr(profiles_io, "running_profile_dirs", lambda: frozenset())
    await _auth(client, vault_env)

    (api_env / "profiles" / "p1.aes").write_bytes(b"fake")
    assert (await client.get("/api/vault/password-switch/status")).json()[
        "preconditions"
    ]["reason"] == "encrypted_profiles", "selado bloqueia"

    # .aes autêntico da persona p1 (tar real, extração conferida)
    from pwm.crypto import encrypt_profile

    encrypt_profile(
        _empty_tar(), vault_env, api_env / "profiles" / "p1.aes"
    )
    r = await client.post(
        "/api/actions/restore", json={"profile_ids": ["p1"]}
    )
    assert r.status_code == 200, r.text
    assert (api_env / "profiles" / "p1").is_dir()
    assert not (api_env / "profiles" / "p1.aes").exists(), (
        "restore consome o `.aes` (§10.3)"
    )

    pre = (await client.get("/api/vault/password-switch/status")).json()[
        "preconditions"
    ]
    assert pre["ok"] is True, "guard desbloqueia após restore"


def _empty_tar() -> bytes:
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT):
        pass
    return buf.getvalue()


async def test_switch_blocked_by_encrypted_profiles(client, vault_env, api_env):
    await _auth(client, vault_env)
    (api_env / "profiles" / "p1.aes").write_bytes(b"fake")

    r = await client.post(
        "/api/vault/password-switch",
        json={
            "old_aes_key_b64": _b64(vault_env),
            "new_aes_key_b64": _b64(b"\x09" * 32),
            "backup_id": None,
        },
    )

    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "encrypted_profiles"


# ------------------------------------------------- ciclo v3: provas (§3)

async def test_verify_master_ok_and_wrong(client, vault_env):
    await _auth(client, vault_env)

    r = await client.post(
        "/api/vault/password-switch/verify-master",
        json={"aes_key_b64": _b64(vault_env)},
    )
    assert r.status_code == 200
    assert r.json() == {"ok": True}

    wrong = vault.derive_vault_key(b"senha-toda-torta")
    r = await client.post(
        "/api/vault/password-switch/verify-master",
        json={"aes_key_b64": _b64(wrong)},
    )
    assert r.status_code == 401
    assert r.json()["detail"]["reason"] == "master_password_incorrect"


async def test_verify_admin_ok_and_wrong(client):
    # A prova do admin NÃO exige unlock — só a sessão (JWT).
    assert (await client.post("/api/auth/login", json={"password": "testpw"})).status_code == 200

    r = await client.post(
        "/api/vault/password-switch/verify-admin",
        json={"admin_password": "testpw"},
    )
    assert r.status_code == 200
    assert r.json() == {"ok": True}

    r = await client.post(
        "/api/vault/password-switch/verify-admin",
        json={"admin_password": "outra-coisa"},
    )
    assert r.status_code == 401
    assert r.json()["detail"]["reason"] == "admin_password_incorrect"


async def test_admin_password_change(client, vault_env):
    from pwm.config import get_settings

    await _auth(client, vault_env)

    # prova da ATUAL errada → 401, hash intacto
    r = await client.post(
        "/api/vault/admin-password",
        json={"current_admin_password": "errada", "new_admin_password": "nova-admin-2026"},
    )
    assert r.status_code == 401
    assert r.json()["detail"]["reason"] == "admin_password_incorrect"
    old_hash = get_settings().admin_password_hash

    # prova correta → re-hash (0600); login com a nova funciona
    r = await client.post(
        "/api/vault/admin-password",
        json={"current_admin_password": "testpw", "new_admin_password": "nova-admin-2026"},
    )
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    new_hash = get_settings().admin_password_hash
    assert new_hash != old_hash, "hash trocado"

    import bcrypt
    assert bcrypt.checkpw(b"nova-admin-2026", new_hash.encode())
    assert not bcrypt.checkpw(b"testpw", new_hash.encode())

    r = await client.post("/api/auth/login", json={"password": "nova-admin-2026"})
    assert r.status_code == 200, "login com a senha nova funciona"

    # sentinel/cofre intactos (troca de admin NÃO toca no cofre — D-c)
    assert vault.verify_sentinel(vault_env)


async def test_admin_password_change_rejects_over_72_bytes(client, vault_env):
    from pwm.config import get_settings

    await _auth(client, vault_env)
    before = get_settings().admin_password_hash

    r = await client.post(
        "/api/vault/admin-password",
        json={
            "current_admin_password": "testpw",
            "new_admin_password": "😀" * 40,
        },
    )

    assert r.status_code == 400
    assert "72 bytes" in r.json()["detail"]["message"]
    assert get_settings().admin_password_hash == before


async def test_admin_password_change_applies_without_restart(
    client, vault_env, api_env, monkeypatch
):
    """O hash antigo vive em os.environ (load_dotenv); a troca precisa
    atualizar o ambiente para valer no processo atual — sem restart."""
    from pwm.config import get_settings

    old_hash = (api_env.parent / ".env").read_text().strip().split("=", 1)[1]
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", old_hash)
    get_settings.cache_clear()

    await _auth(client, vault_env)
    r = await client.post(
        "/api/vault/admin-password",
        json={
            "current_admin_password": "testpw",
            "new_admin_password": "nova-admin-2026",
        },
    )
    assert r.status_code == 200

    assert (
        await client.post(
            "/api/auth/login", json={"password": "nova-admin-2026"}
        )
    ).status_code == 200
    assert (
        await client.post("/api/auth/login", json={"password": "testpw"})
    ).status_code == 401


# -------------------------------------------- old_aes_key_b64 no POST (§3.4)

async def test_switch_requires_old_password(client, vault_env):
    await _auth(client, vault_env)
    backup_id = (await client.post("/api/vault/password-switch/backup")).json()["backup_id"]

    # sem old → 422 (obrigatório)
    r = await client.post(
        "/api/vault/password-switch",
        json={"new_aes_key_b64": _b64(b"\x09" * 32), "backup_id": backup_id},
    )
    assert r.status_code == 422

    # old errada → 401: o sentinel NÃO confere (prova do POST, não da sessão)
    wrong = vault.derive_vault_key(b"senha-toda-torta")
    r = await client.post(
        "/api/vault/password-switch",
        json={
            "old_aes_key_b64": _b64(wrong),
            "new_aes_key_b64": _b64(b"\x09" * 32),
            "backup_id": backup_id,
        },
    )
    assert r.status_code == 401
    assert r.json()["detail"]["reason"] == "old_password_incorrect"
    assert vault.verify_sentinel(vault_env), "sentinela intacta na recusa"


# --------------------------------------------------- saga: backup_id (D2/D5)


async def test_switch_requires_backup_id(client, vault_env):
    await _auth(client, vault_env)

    r = await client.post(
        "/api/vault/password-switch",
        json={
            "old_aes_key_b64": _b64(vault_env),
            "new_aes_key_b64": _b64(b"\x09" * 32),
        },
    )

    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_required"


async def test_switch_unknown_backup_id(client, vault_env):
    await _auth(client, vault_env)

    r = await client.post(
        "/api/vault/password-switch",
        json={
            "old_aes_key_b64": _b64(vault_env),
            "new_aes_key_b64": _b64(b"\x09" * 32),
            "backup_id": "pre-switch-nao-existe",
        },
    )

    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_unknown"


async def test_saga_backup_verify_switch(client, vault_env, api_env):
    new_key = vault.derive_vault_key(NEW_MASTER.encode())
    await _auth(client, vault_env)

    # Segunda aba/sessão com a chave ANTIGA: precisa morrer na troca.
    from httpx import ASGITransport, AsyncClient

    from adapter.main import app

    other = AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Accept-Language": "pt-BR"},
    )
    await _auth(other, vault_env)

    # step 1: backup de personas+scripts
    r = await client.post("/api/vault/password-switch/backup")
    assert r.status_code == 200
    backup = r.json()
    assert backup["backup_id"].startswith("pre-switch-")
    backup_dir = api_env / "backups" / backup["backup_id"]
    assert (backup_dir / "personas.json").is_file()
    assert (backup_dir / "scripts.json").is_file()

    # step 2: verificação (sha256 + contagens)
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": backup["backup_id"]},
    )
    assert r.status_code == 200
    assert r.json()["backup_id"] == backup["backup_id"]

    # step 3: troca — SSE complete com o backup no relatório; a mestra
    # ANTIGA é provada no POST (old_aes_key_b64, §3.4 do plano v3)
    r = await client.post(
        "/api/vault/password-switch",
        json={
            "old_aes_key_b64": _b64(vault_env),
            "new_aes_key_b64": _b64(new_key),
            "backup_id": backup["backup_id"],
        },
    )
    assert r.status_code == 200
    events = _sse_events(r.text)
    assert "complete" in events
    complete = events["complete"]
    assert complete["complete"] is True
    assert complete["reauth_required"] is True
    assert complete["backup"]["backup_id"] == backup["backup_id"]

    # fases do switch: sentinela re-selada sob a chave NOVA; sessão wiped
    assert vault.verify_sentinel(new_key)
    assert not vault.verify_sentinel(vault_env)
    r = await client.get("/api/vault/password-switch/status")
    assert r.status_code in (401, 403), "sessão invalidada no sucesso"

    # a outra sessão perdeu a chave antiga (JWT pode continuar válido)
    r = await other.get("/api/personas")
    assert r.status_code == 403, "outra sessão não pode seguir com a chave antiga"
    await other.aclose()


async def test_switch_combined_admin_inside_lock(client, vault_env, api_env):
    """v4: admin e mestra no mesmo POST/lock; admin antiga restaurada em falha."""
    import bcrypt

    from pwm.config import get_settings

    new_key = vault.derive_vault_key(NEW_MASTER.encode())
    await _auth(client, vault_env)
    backup = (
        await client.post(
            "/api/vault/password-switch/backup",
            json={"acknowledge_unlinked": True},
        )
    ).json()
    r = await client.post(
        "/api/vault/password-switch",
        json={
            "old_aes_key_b64": _b64(vault_env),
            "new_aes_key_b64": _b64(new_key),
            "backup_id": backup["backup_id"],
            "operation_id": backup["operation_id"],
            "include_admin": True,
            "current_admin_password": "testpw",
            "new_admin_password": "nova-admin-2026",
        },
    )
    assert r.status_code == 200, r.text
    events = _sse_events(r.text)
    assert events["complete"]["complete"] is True
    assert vault.verify_sentinel(new_key)
    assert bcrypt.checkpw(
        b"nova-admin-2026", get_settings().admin_password_hash.encode()
    )
    assert (
        await client.post(
            "/api/auth/login", json={"password": "nova-admin-2026"}
        )
    ).status_code == 200
    assert (
        await client.post("/api/auth/login", json={"password": "testpw"})
    ).status_code == 401


async def test_switch_resume_post_reconfirm(client, vault_env):
    """Retomada pós-reconfirm: old == new (a ATUAL prova o sentinel já
    reescrito); o guard 400 impede trocar de novo com senha diferente."""
    from pwm.vault import record_vault_state

    await _auth(client, vault_env)
    record_vault_state("password_switch", stage="reconfirm")

    r = await client.post(
        "/api/vault/password-switch",
        json={
            "old_aes_key_b64": _b64(vault_env),
            "new_aes_key_b64": _b64(vault_env),
            "backup_id": (await client.post("/api/vault/password-switch/backup")).json()["backup_id"],
        },
    )
    assert r.status_code == 200
    events = _sse_events(r.text)
    assert events["complete"]["complete"] is True


async def test_verify_backup_unknown_and_corrupt(client, vault_env, api_env):
    await _auth(client, vault_env)
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": "pre-switch-nada"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["reason"] == "backup_unknown"

    backup = (
        await client.post("/api/vault/password-switch/backup")
    ).json()
    (api_env / "backups" / backup["backup_id"] / "personas.json").write_text("{quebra")
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": backup["backup_id"]},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_corrupt"
