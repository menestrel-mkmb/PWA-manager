import secrets
import threading
import time


class SecureSessionStore:
    """Armazenamento de chaves AES em RAM com TTL e wipe seguro.

    Zero disk keys: nada aqui toca disco. Wipe é defesa em profundidade
    (Python/GC não garante overwrite real de memória).
    """

    def __init__(self, ttl_seconds: int = 900):
        self._store: dict[str, tuple[bytes, float]] = {}  # sid -> (key, expires_at)
        self._ttl = ttl_seconds
        self._lock = threading.RLock()

    def create_session(self) -> str:
        """Cria novo session ID criptograficamente seguro."""
        return secrets.token_urlsafe(32)

    def set_key(self, session_id: str, aes_key: bytes) -> None:
        """Armazena chave com TTL. Valida tamanho da chave."""
        if len(aes_key) != 32:
            raise ValueError(f"AES-256 requer 32 bytes, recebeu {len(aes_key)}")

        with self._lock:
            expires = time.monotonic() + self._ttl
            self._store[session_id] = (bytes(aes_key), expires)

    def renew(self, session_id: str, ttl_seconds: int | None = None) -> bool:
        """Renova a janela da sessão sem trocar a chave.

        v4: cada renovação abre uma nova janela de 15 min; não há teto
        absoluto entre renovações. Devolve False se a sessão já expirou ou
        não existe (o chamador responde 401 e pede re-login).
        """
        ttl = self._ttl if ttl_seconds is None else int(ttl_seconds)
        with self._lock:
            entry = self._store.get(session_id)
            if entry is None:
                return False
            key, expires = entry
            if time.monotonic() > expires:
                self._store.pop(session_id, None)
                return False
            self._store[session_id] = (key, time.monotonic() + ttl)
            return True

    def remaining(self, session_id: str) -> int:
        """Segundos restantes da janela atual (0 se ausente/expirada)."""
        with self._lock:
            entry = self._store.get(session_id)
            if entry is None:
                return 0
            _key, expires = entry
            return max(0, int(expires - time.monotonic()))

    def get_key(self, session_id: str) -> bytes | None:
        """Retorna chave se válida e não expirada. Thread-safe."""
        with self._lock:
            entry = self._store.get(session_id)
            if entry is None:
                return None

            key, expires = entry
            if time.monotonic() > expires:
                del self._store[session_id]
                return None
            return key

    def any_key(self) -> bytes | None:
        """Primeira chave viva do store (single-user: qualquer serve).

        Usada pelo lock de emergência no shutdown do adapter.
        """
        with self._lock:
            self.cleanup_expired()
            for key, _expires in self._store.values():
                return key
            return None

    def wipe(self, session_id: str | None = None) -> int:
        """Remove sessões da RAM. Se session_id=None, limpa TODAS.

        Sobrescreve a referência local com zeros (best-effort — o GC
        decide o resto). Nenhuma entrada morta permanece no dict.
        """
        wiped = 0
        with self._lock:
            targets = [session_id] if session_id else list(self._store.keys())
            for sid in targets:
                entry = self._store.pop(sid, None)
                if entry is not None:
                    key, _ = entry
                    key = b"\x00" * len(key)  # best-effort overwrite
                    del key
                    wiped += 1
        return wiped

    def cleanup_expired(self) -> int:
        """Remove sessões expiradas via wipe. Chamado on-access ou periódico."""
        now = time.monotonic()
        expired: list[str] = []
        with self._lock:
            for sid, (_, expires) in list(self._store.items()):
                if now > expires:
                    expired.append(sid)
            for sid in expired:
                self.wipe(sid)
        return len(expired)
