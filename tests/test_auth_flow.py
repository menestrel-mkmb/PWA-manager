"""Testes de integração: fluxo auth completo, SSE lock e key wiping."""
import base64

from db_helpers import add_persona, add_site, assign, init_db, make_profile
from httpx import ASGITransport, AsyncClient

from adapter.dependencies import get_session_store

KEY_B64 = base64.b64encode(b"\x01" * 32).decode()


async def _login(client, password: str = "testpw"):
    return await client.post("/api/auth/login", json={"password": password})


# ------------------------------------------------------------------ login


async def test_login_ok_sets_httponly_strict_cookie(client):
    resp = await _login(client)

    assert resp.status_code == 200
    set_cookie = resp.headers["set-cookie"].lower()
    assert "pwm_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "max-age=900" in set_cookie


async def test_login_wrong_password_401_no_cookie(client):
    resp = await _login(client, "senha-errada")

    assert resp.status_code == 401
    assert "pwm_session" not in resp.cookies


async def test_login_unconfigured_hash_returns_500(app_env):
    # app_env NÃO cria hash: exatamente o cenário pós `rm .env`
    from adapter.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"Accept-Language": "pt-BR"},
    ) as c:
        resp = await c.post("/api/auth/login", json={"password": "qualquer"})

    assert resp.status_code == 500
    assert "pwm init" in resp.json()["detail"]["message"]


# ------------------------------------------------------- sessão expirada ---


async def test_session_endpoint_reports_remaining_time(client):
    """ES-D5 (docs/plans/expire-session.md): a UI agenda a expiração exata
    com tempo RELATIVO, sem depender do relógio do browser."""
    resp = await _login(client)
    assert resp.status_code == 200

    r = await client.get("/api/auth/session")

    assert r.status_code == 200
    assert 0 < r.json()["expires_in"] <= 900


async def test_expired_jwt_returns_401_session_expired(client, api_env):
    """T14: JWT vencido -> 401 "Sessão expirada".

    É o sinal que o modal de expiração da UI usa (Parte C do plano).
    Antes deste teste o caminho de expiração não era coberto nenhum.
    """
    from datetime import UTC, datetime, timedelta

    import jwt as pyjwt

    from pwm.security import get_jwt_secret

    resp = await _login(client)
    cookie = resp.cookies.get("pwm_session")
    assert cookie

    payload = pyjwt.decode(cookie, get_jwt_secret(), algorithms=["HS256"])
    payload["exp"] = datetime.now(UTC) - timedelta(minutes=1)
    expired = pyjwt.encode(payload, get_jwt_secret(), algorithm="HS256")

    client.cookies.set("pwm_session", expired)
    r = await client.get("/api/personas")

    assert r.status_code == 401
    assert r.json()["detail"]["message"] == "Sessão expirada"


async def test_missing_cookie_returns_401_not_authenticated(client):
    r = await client.get("/api/personas")

    assert r.status_code == 401
    assert r.json()["detail"]["message"] == "Não autenticado"


# ------------------------------------------------------------------ unlock


async def test_unlock_requires_jwt(client):
    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert resp.status_code == 401


async def test_unlock_rejects_wrong_key_size(client):
    await _login(client)
    bad = base64.b64encode(b"\x00" * 16).decode()

    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": bad})

    assert resp.status_code == 422


async def test_unlock_accepts_valid_key(client):
    await _login(client)

    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    assert resp.status_code == 204


# ------------------------------------------------------------------ protegidos


async def test_personas_without_cookie_401(client):
    resp = await client.get("/api/personas")
    assert resp.status_code == 401


async def test_personas_without_unlock_403(client):
    """Critério de aceite: login sem unlock => 403 'faça unlock'."""
    await _login(client)

    resp = await client.get("/api/personas")

    assert resp.status_code == 403
    assert "unlock" in resp.json()["detail"]["message"].lower()


async def test_personas_after_unlock_200_empty(client):
    init_db()
    await _login(client)
    await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    resp = await client.get("/api/personas")

    assert resp.status_code == 200
    # Sem personas reais: só as duas visões derivadas (sem linha no DB).
    assert resp.json() == [
        {
            "id": "all",
            "name": "All",
            "enabled": True,
            "sort_order": 0,
            "site_ids": [],
        },
        {
            "id": "unassigned",
            "name": "No Persona",
            "enabled": True,
            "sort_order": 1,
            "site_ids": [],
        },
    ]


async def test_personas_derived_all_and_unassigned_views(client):
    """`all` traz TODOS os sites detectados; `unassigned` traz só os
    pendentes/sem persona real."""
    init_db()
    add_persona("trab", "Trabalho", enabled=True, sort=1)
    add_site("site-a", "A")
    add_site("site-b", "B")
    assign("trab", "site-a")
    await _login(client)
    await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    resp = await client.get("/api/personas")

    assert resp.status_code == 200
    by_id = {p["id"]: p for p in resp.json()}
    assert set(by_id) == {"trab", "all", "unassigned"}
    assert by_id["trab"]["site_ids"] == ["site-a"]
    assert by_id["all"]["site_ids"] == ["site-a", "site-b"]
    assert by_id["unassigned"]["site_ids"] == ["site-b"]


async def test_derived_persona_views_are_read_only(client):
    init_db()
    await _login(client)
    await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    for pid in ("all", "unassigned"):
        for path, body in (
            (f"/api/personas/{pid}/rename", {"name": "X"}),
            (f"/api/personas/{pid}/delete", None),
            (f"/api/personas/{pid}/sites", {"site_ids": []}),
            (f"/api/personas/{pid}/toggle", None),
        ):
            resp = await client.post(path, json=body)
            assert resp.status_code == 400, f"{path}: {resp.status_code}"


# ------------------------------------------------------------------ CORS


async def test_cors_preflight_allowed_for_vite_origin(client):
    resp = await client.options(
        "/api/personas",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert resp.status_code in (200, 204)
    assert resp.headers["access-control-allow-origin"] == "http://localhost:5173"


async def test_cors_preflight_blocked_for_unknown_origin(client):
    resp = await client.options(
        "/api/personas",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert resp.status_code == 400
    assert "access-control-allow-origin" not in resp.headers


# ------------------------------------------------------------------ SSE lock


async def test_full_flow_login_unlock_lock_wipes_and_revokes(client, api_env):
    """O fluxo inteiro do diagrama §1.2, ponta a ponta."""
    from db_helpers import add_site

    from pwm import profiles_io
    from pwm.db import get_connection

    init_db()
    # Fase 7: o lock global criptografa os profiles REAIS (não as cópias)
    for pid in ("pa", "pb"):
        d = profiles_io.profile_path(pid)
        d.mkdir(parents=True)
        (d / "user.js").write_text(f'pref("{pid}", 1);\n')
        add_site(pid)
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = app_id")
    from pwm.desktop import APPS_DIR
    (APPS_DIR / "FFPWA-pa.desktop").write_text("[Desktop Entry]\n")
    (APPS_DIR / "FFPWA-pb.desktop").write_text("[Desktop Entry]\n")

    # 1. Login -> cookie JWT
    assert (await _login(client)).status_code == 200

    # 2. Unlock com chave derivada (no browser real seria PBKDF2)
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204

    # 3. Acesso protegido funciona
    assert (await client.get("/api/personas")).status_code == 200

    # 4. Lock via SSE
    events: list[tuple[str | None, str]] = []
    async with client.stream("POST", "/api/actions/lock") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

        current_event = None
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and current_event:
                events.append((current_event, line.split(":", 1)[1].strip()))

    names = [e for e, _ in events]
    assert "complete" in names
    assert names[-1] == "wiped"

    complete_payload = next(d for e, d in events if e == "complete")
    assert '"encrypted"' in complete_payload
    assert '"pa"' in complete_payload and '"pb"' in complete_payload

    # 5. Chave wiped da RAM
    assert get_session_store()._store == {}

    # 6. Cookie invalidado no stream + acesso negado
    assert (await client.get("/api/personas")).status_code == 401

    # 7. Artefatos do core: pacotes selados dos profiles reais + menu oculto
    assert profiles_io.archive_path("pa").exists()
    assert profiles_io.archive_path("pb").exists()
    assert profiles_io.profile_path("pa").is_dir()
    assert (APPS_DIR / "FFPWA-pa.deskcrypt").exists()
    assert not (APPS_DIR / "FFPWA-pa.desktop").exists()


async def test_sync_endpoint_reports_via_core(client, api_env):
    """Checklist: pwm.sync mapeado para HTTP (read-only)."""
    init_db()
    make_profile(api_env / "profiles", "unmanaged")

    await _login(client)
    await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    resp = await client.get("/api/sync")

    assert resp.status_code == 200
    body = resp.json()
    assert {"anomalies", "requires_resolution", "fs_consistent"} <= set(body.keys())
    assert body["requires_resolution"] is True
    assert any(a["type"] == "unmanaged_decrypted" for a in body["anomalies"])


# ------------------------------------- senha única (sentinel) --------------
# docs/misc-one-pass-tp-rule-them-all.md §2.2/§3.3: o unlock automático só
# grava a chave depois de passar pelo sentinel; sem sentinel, exige confirmação.


async def test_auto_unlock_without_sentinel_409_key_not_stored(client):
    """Fluxo automático (confirmed=false) na primeira execução: 409 com a
    mensagem aprovada e a chave NÃO gravada."""
    await _login(client)

    resp = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": False}
    )

    assert resp.status_code == 409
    assert "só será requisitada nessa primeira execução" in resp.json()["detail"]["message"]
    assert (await client.get("/api/personas")).status_code == 403


async def test_confirmed_unlock_creates_sentinel_then_auto_verifies(client):
    """Confirmação explícita cria o sentinel; a partir daí o auto (mesma
    chave) passa direto — o "1 prompt" do fluxo."""
    from pwm.vault import sentinel_exists

    await _login(client)
    resp = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )
    assert resp.status_code == 204
    assert sentinel_exists()

    # nova sessão: auto-unlock com a mesma chave → verifica e aceita
    await _login(client)
    resp = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": False}
    )
    assert resp.status_code == 204
    assert (await client.get("/api/personas")).status_code == 200


async def test_unlock_wrong_key_sentinel_orphan_without_db_replacable(client):
    """Sentinela órfã de verdade (plano v1 §4.3/D3 + Fase 2): sentinela
    divergente, 0 `.aes` e NEM DB em repouso — substituível após confirmação."""
    # Cofre importado/restaurado com sentinela, SEM DB e sem `.aes`
    from pwm.vault import (
        create_sentinel,
        load_or_create_vault,
        sentinel_exists,
        verify_sentinel,
    )

    load_or_create_vault()
    create_sentinel(b"\x02" * 32)

    await _login(client)
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )
    assert r.status_code == 409
    body = r.json()["detail"]
    assert body["replacable"] is True

    r = await client.post(
        "/api/auth/unlock",
        json={"aes_key_b64": KEY_B64, "confirmed": True, "replace_sentinel": True},
    )
    assert r.status_code == 204
    assert sentinel_exists()
    assert verify_sentinel(b"\x01" * 32) is True
    # DB não existia: cria PLAINTEXT e migra pós-unlock (janela de transição)
    from pwm.db import db_file_encrypted

    assert db_file_encrypted(), "warm-up cifra o DB logo após o unlock"
    assert (await client.get("/api/personas")).status_code == 200


async def test_unlock_wrong_key_sentinel_pins_db_401(client):
    """Sentinela divergente com DB cifrado em repouso (Fase 2): 0 `.aes` mas
    o DB é conteúdo — chave que não o abre NÃO é substituível (401)."""
    from pwm.db import db_file_encrypted
    from pwm.vault import load_or_create_vault, sentinel_exists

    # Fluxo real: /config/crypto-params cria o cofre ANTES do unlock; sem
    # salt o warm-up não pode cifrar o DB (ficaria inabrível após restart).
    load_or_create_vault()
    await _login(client)
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )
    assert r.status_code == 204
    assert db_file_encrypted(), "primeiro unlock migra e cifra o DB"

    wrong = base64.b64encode(b"\x02" * 32).decode()
    await _login(client)
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": wrong, "confirmed": True}
    )
    assert r.status_code == 401
    assert "incorreta" in r.json()["detail"]["message"]
    assert sentinel_exists()  # sentinel continua o original


async def test_unlock_wrong_key_with_archives_401_kept(client):
    """Chave divergente com `.aes` existentes: 401 (sem regressão — plano
    v1 §4.3: existe algo a proteger, sentinela não é órfã)."""
    from pwm import profiles_io
    from pwm.crypto import encrypt_profile
    from pwm.vault import sentinel_exists

    await _login(client)
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )
    assert r.status_code == 204

    # `.aes` cifrado com password = chave de 32 B (mesma mecânica do sentinel)
    p = profiles_io.archive_path("x")
    p.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"payload", base64.b64decode(KEY_B64), p)

    wrong = base64.b64encode(b"\x02" * 32).decode()
    await _login(client)
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": wrong, "confirmed": True}
    )
    assert r.status_code == 401
    assert "incorreta" in r.json()["detail"]["message"]
    assert sentinel_exists()  # sentinel continua o original
    assert (await client.get("/api/personas")).status_code == 403


async def test_one_password_flow_login_derives_unlocks(client, api_env):
    """Ciclo completo da UI: mesma senha no login e no unlock (derivação
    igual à do browser, com salt/iterações do vault)."""
    from pwm.vault import derive_vault_key

    init_db()
    assert (await _login(client, "testpw")).status_code == 200
    key_b64 = base64.b64encode(derive_vault_key(b"testpw")).decode()

    # 1ª sessão: auto → 409 (sem sentinel); confirmação explícita → 204
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": key_b64, "confirmed": False}
    )
    assert r.status_code == 409
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": key_b64, "confirmed": True}
    )
    assert r.status_code == 204

    # sessão seguinte: auto-unlock com a MESMA senha → 204, acesso liberado
    assert (await _login(client, "testpw")).status_code == 200
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": key_b64, "confirmed": False}
    )
    assert r.status_code == 204
    assert (await client.get("/api/personas")).status_code == 200
    assert (await client.get("/api/status")).status_code == 200


# ------------------------ prova de abertura (fix-vault-key-mismatch) --------
# docs/fix-vault-key-mismatch.md §2.1: a confirmação é o ÚNICO momento em que
# dá para recusar uma senha que não abre o cofre — e recusa ANTES de criar o
# sentinel, senão o sentinel vira um "diretório de arquivos quebrados".


def _write_archive(key: bytes, payload: bytes = b"perfil ja cifrado") -> None:
    from pwm import profiles_io
    from pwm.crypto import encrypt_profile

    p = profiles_io.archive_path("P1")
    p.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(payload, key, p)


async def test_confirmed_unlock_rejected_when_key_opens_no_archive(client):
    """Senha que não abre o `.aes` existente: 409, sem sentinel e sem chave
    na RAM (a rota protegida continua 403)."""
    from pwm.vault import sentinel_exists

    _write_archive(b"\x09" * 32)
    await _login(client)

    resp = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )

    assert resp.status_code == 409
    assert "não abre os perfis já criptografados" in resp.json()["detail"]["message"]
    assert not sentinel_exists()
    assert (await client.get("/api/personas")).status_code == 403


async def test_confirmed_unlock_accepted_when_key_opens_archive(client):
    """Mesma chave que cifrou o `.aes`: 204 + sentinel — a prova não atrapalha
    o fluxo legítimo (inclui o clique duplo da UI)."""
    from pwm.vault import sentinel_exists

    _write_archive(b"\x01" * 32)  # é a chave de KEY_B64
    await _login(client)

    resp = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )

    assert resp.status_code == 204
    assert sentinel_exists()
    assert (await client.get("/api/personas")).status_code == 200


async def test_confirmed_unlock_without_archives_still_creates_sentinel(client):
    """Instalação nova (0 `.aes`): não há o que provar, fluxo como sempre."""
    from pwm.vault import sentinel_exists

    await _login(client)
    resp = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )

    assert resp.status_code == 204
    assert sentinel_exists()


async def test_sentinel_path_skips_archive_probe(client):
    """Decisão (2): com sentinel existente e batendo NÃO há prova contra os
    `.aes` — o auto-unlock continua rápido e intocado."""
    from pwm.vault import sentinel_exists

    await _login(client)
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )
    assert r.status_code == 204
    assert sentinel_exists()

    # `.aes` que esta chave NÃO abriria: se houvesse prova aqui, daria 409
    _write_archive(b"\x09" * 32)

    await _login(client)
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64, "confirmed": True}
    )
    assert r.status_code == 204
    assert (await client.get("/api/personas")).status_code == 200


# ------------------------ FS-mode: restart com DB cifrado (fix) ------------
# docs/plans/vault-n-backup-fix.md §4: com o DB migrado para cipher e a
# db_key fora da RAM (restart/lock), o login com a senha CORRETA não pode
# morrer em 403 "Unlock necessário" — era o deadlock circular
# login → segredo JWT → DB fechado → unlock exigia o JWT do login.


def _cipher_db_and_simulate_restart() -> bytes:
    """Migra o DB para cipher e limpa o estado de processo (db_key + sessões)
    — exatamente o estado em que o serviço reboota (FS-mode F2.2)."""
    from pwm import db, vault

    init_db()
    vault.load_or_create_vault()
    vault_key = vault.derive_vault_key(b"mestra-fs")
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)
    db.clear_database_key()  # restart: db_key sai da RAM
    get_session_store().wipe()  # session store é RAM-only, morre com o processo
    assert db.db_file_encrypted() and db.get_database_key() is None
    return vault_key


async def test_login_after_restart_with_ciphered_db_does_not_403(client):
    """T-login-fs: o cenário exato do incidente — senha correta devolvia 403."""
    from pwm import db

    vault_key = _cipher_db_and_simulate_restart()

    resp = await _login(client, "testpw")
    assert resp.status_code == 200  # era 403 "Unlock necessário: …"
    assert resp.cookies.get("pwm_session")

    # crypto-params é o 1º passo do unlock e também depende só do JWT
    r = await client.get("/api/config/crypto-params")
    assert r.status_code == 200

    # unlock devolve a db_key para a RAM (warm-up) e o acesso volta
    r = await client.post(
        "/api/auth/unlock",
        json={"aes_key_b64": base64.b64encode(vault_key).decode()},
    )
    assert r.status_code == 204
    assert db.get_database_key() is not None
    assert (await client.get("/api/personas")).status_code == 200


async def test_login_wrong_password_with_ciphered_db_401_not_403(client):
    """bcrypt roda sem DB: senha errada com cofre fechado segue 401 (o
    fallback de assinatura só é alcançado DEPOIS da checagem da senha)."""
    _cipher_db_and_simulate_restart()

    resp = await _login(client, "senha-errada")

    assert resp.status_code == 401
    assert "pwm_session" not in resp.cookies


async def test_unlock_without_sentinel_rejects_wrong_key_on_cipher_db(client):
    """0 `.aes` + DB cifrado: o DB é a prova; chave errada não pode criar
    sentinel (envenenaria o próximo unlock com a senha correta)."""
    from pwm.vault import sentinel_exists

    vault_key = _cipher_db_and_simulate_restart()
    await _login(client)

    wrong = base64.b64encode(b"\x02" * 32).decode()
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": wrong, "confirmed": True}
    )
    assert r.status_code == 401
    assert not sentinel_exists()
    assert get_session_store().any_key() is None

    right = base64.b64encode(vault_key).decode()
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": right, "confirmed": True}
    )
    assert r.status_code == 204
    assert sentinel_exists()
    assert get_session_store().any_key() is not None


async def test_pre_restart_dedicated_token_rejected_when_locked(client):
    """T-token-antigo: token assinado com o segredo dedicado (que agora está
    dentro do DB cifrado) não valida com cofre fechado → 401 "Token inválido".
    A sessão anterior já estava morta (store RAM wiped no restart); a UI
    recebe o 401 do modal de expiração em vez do 403 sem saída."""
    import jwt as pyjwt

    from pwm import db, vault
    from pwm.security import get_jwt_secret

    init_db()
    resp = await _login(client)
    cookie = resp.cookies.get("pwm_session")
    assert cookie
    dedicated = get_jwt_secret()
    pyjwt.decode(cookie, dedicated, algorithms=["HS256"])  # assinatura ok, pré-restart

    # estouro do estado: DB cifrado + db_key fora da RAM + sessões wiped
    vault.load_or_create_vault()
    vault_key = vault.derive_vault_key(b"mestra-fs")
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)
    db.clear_database_key()
    get_session_store().wipe()

    client.cookies.set("pwm_session", cookie)
    r = await client.get("/api/personas")

    assert r.status_code == 401
    assert r.json()["detail"]["message"] == "Token inválido"
