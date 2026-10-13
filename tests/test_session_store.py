import threading
import time

import pytest

from adapter.session_store import SecureSessionStore

KEY = bytes(range(32))


@pytest.fixture
def store():
    return SecureSessionStore(ttl_seconds=900)


def test_set_get_roundtrip(store):
    sid = store.create_session()
    store.set_key(sid, KEY)
    assert store.get_key(sid) == KEY


def test_rejects_wrong_key_sizes(store):
    sid = store.create_session()
    for bad in (b"\x00" * 31, b"\x00" * 33, b""):
        with pytest.raises(ValueError):
            store.set_key(sid, bad)
    assert store.get_key(sid) is None  # nada foi armazenado


def test_unknown_session_returns_none(store):
    assert store.get_key("inexistente") is None


def test_wipe_specific_only_removes_target(store):
    s1, s2 = store.create_session(), store.create_session()
    store.set_key(s1, KEY)
    store.set_key(s2, KEY)

    assert store.wipe(s1) == 1

    assert store.get_key(s1) is None
    assert store.get_key(s2) == KEY


def test_wipe_all_clears_everything(store):
    for _ in range(3):
        store.set_key(store.create_session(), KEY)

    assert store.wipe() == 3
    assert store._store == {}


def test_wipe_leaves_no_dead_entries(store):
    """Regression: doc original reinseria None após pop, sujando o dict."""
    sid = store.create_session()
    store.set_key(sid, KEY)
    store.wipe(sid)

    assert sid not in store._store          # nenhuma entrada morta
    assert store.wipe(sid) == 0             # segunda passada é no-op
    store.cleanup_expired()                 # não pode quebrar o unpack


def test_expired_key_is_none_and_cleanup_counts():
    tiny = SecureSessionStore(ttl_seconds=0)
    sid = tiny.create_session()
    tiny.set_key(sid, KEY)
    time.sleep(0.01)

    assert tiny.get_key(sid) is None        # expiração on-access

    tiny.set_key(sid, KEY)                  # re-armazena p/ testar cleanup
    assert tiny.cleanup_expired() == 1
    assert tiny.get_key(sid) is None
    assert sid not in tiny._store           # wipe interno não deixou lixo


def test_cleanup_keeps_live_sessions():
    s = SecureSessionStore(ttl_seconds=60)
    a, b = s.create_session(), s.create_session()
    s.set_key(a, KEY)
    s.set_key(b, KEY)

    assert s.cleanup_expired() == 0
    assert s.get_key(a) == KEY
    assert s.get_key(b) == KEY


def test_concurrent_hammering_is_thread_safe():
    s = SecureSessionStore(ttl_seconds=60)
    errors: list[Exception] = []

    def worker(n: int) -> None:
        try:
            for i in range(50):
                sid = s.create_session()
                s.set_key(sid, bytes([n % 256]) * 32)
                assert s.get_key(sid) is not None
                if i % 10 == 0:
                    s.wipe(sid)
                s.cleanup_expired()
        except Exception as e:  # noqa: BLE001 — coletado para asserção
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []


def test_create_session_shape_and_uniqueness(store):
    sid = store.create_session()
    assert len(sid) >= 40  # token_urlsafe(32)
    assert sid != store.create_session()


def test_ttl_from_constructor():
    assert SecureSessionStore(ttl_seconds=123)._ttl == 123
