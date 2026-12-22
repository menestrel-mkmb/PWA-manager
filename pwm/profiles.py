import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm.config import PROFILES_DIR

Operation = dict[str, Any]

# Caches regeneráveis do Firefox (removidos antes de arquivar)
CACHE_DIRS = ("cache2", "startupCache", "shader-cache")
# Retenção dos backups do user.js (entram no .aes do perfil).
USERJS_BACKUP_KEEP = 5


def _parse_pref_value(raw: str) -> str:
    """Converte 'true'/'false'/inteiros em literais JS; resto vira string escapada."""
    lowered = raw.lower()
    if lowered in ("true", "false"):
        return lowered
    try:
        return str(int(raw))
    except ValueError:
        return json.dumps(raw, ensure_ascii=False)  # string com escaping correto


def _parens_balanced(text: str) -> bool:
    """Parênteses fora de strings JS (aspas simples/dupla) e comentários."""
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in ('"', "'"):
            quote = c
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if c == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                nl = text.find("\n", i + 2)
                i = n if nl < 0 else nl + 1
                continue
            if nxt == "*":
                end = text.find("*/", i + 2)
                i = n if end < 0 else end + 2
                continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0


def _edit_at(user_js: Path, operations: list[Operation], *, create: bool = False) -> Path:
    """Edita um `user.js` arbitrário com backup prévio e rollback on error.

    Operations são aplicadas bottom-up para preservar índices de linha.
    `create=True` permite iniciar um arquivo inexistente (linha fixa do
    template, que nasce sem user.js) — nesse caso não há backup a fazer.
    """
    created = False
    if not user_js.exists():
        if not create:
            raise FileNotFoundError(f"user.js not found: {user_js}")
        user_js.parent.mkdir(parents=True, exist_ok=True)
        created = True

    # Backup timestamped
    backup_path: Path | None = None
    if not created:
        backup_dir = user_js.parent / ".backups"
        backup_dir.mkdir(exist_ok=True, mode=0o700)
        ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"user.js.{ts}"
        n = 0
        while backup_path.exists():
            n += 1
            backup_path = backup_dir / f"user.js.{ts}-{n}"
        shutil.copy2(user_js, backup_path)
        for old in sorted(backup_dir.glob("user.js.*"))[:-USERJS_BACKUP_KEEP]:
            old.unlink(missing_ok=True)

    try:
        if created:
            lines: list[str] = []
        else:
            # newline="" desativa tradução universal: \r\n original sobrevive,
            # e keepends preserva o final exato de cada linha
            with open(user_js, encoding="utf-8", newline="") as f:
                raw = f.read()
            lines = raw.splitlines(keepends=True)

        # Valida todas as operações ANTES de modificar
        for op in operations:
            if op["action"] == "remove" and not (0 <= int(op["line"]) < len(lines)):
                raise IndexError(f"Line {op['line']} out of range (0-{len(lines)-1})")

        # Aplica bottom-up (ordem decrescente de linha)
        sorted_ops = sorted(operations, key=lambda x: int(x["line"]), reverse=True)

        for op in sorted_ops:
            line_idx = int(op["line"])
            action: str = op["action"]

            if action == "remove":
                del lines[line_idx]
            elif action == "add":
                # Insere após a linha especificada
                insert_pos = min(line_idx + 1, len(lines))
                content = str(op["content"])
                if not content.endswith("\n"):
                    content += "\n"
                lines.insert(insert_pos, content)
            elif action == "replace":
                content = str(op["content"])
                if not content.endswith("\n"):
                    content += "\n"
                lines[line_idx] = content

        # Validação sintática básica (parênteses fora de strings/comentários)
        final = "".join(lines)
        if not _parens_balanced(final):
            raise SyntaxError("Unbalanced parentheses after edit")

        user_js.write_bytes(final.encode("utf-8"))
        return user_js

    except Exception as e:
        # Rollback automático (arquivo criado aqui é desfeito)
        if created:
            user_js.unlink(missing_ok=True)
        elif backup_path is not None:
            shutil.copy2(backup_path, user_js)
        raise RuntimeError(f"Edit failed, rollback applied: {e}") from e


def edit_user_js(profile_id: str, operations: list[Operation]) -> Path:
    """Edita o user.js de uma cópia gerenciada (namespace `data/profiles/`)."""
    user_js = PROFILES_DIR / profile_id / "user.js"
    if not user_js.exists():
        raise FileNotFoundError(f"user.js not found for {profile_id}")
    return _edit_at(user_js, operations)


def set_pref(profile_id: str, key: str, value: str) -> Path:
    """Define user_pref("key", value): substitui a linha existente ou
    adiciona ao fim. Reusa edit_user_js (backup + rollback garantidos)."""
    user_js = PROFILES_DIR / profile_id / "user.js"
    if not user_js.exists():
        raise FileNotFoundError(f"user.js not found for {profile_id}")

    lines = user_js.read_text().splitlines()
    target: int | None = None
    for i, line in enumerate(lines):
        if f'user_pref("{key}"' in line:
            target = i
            break

    content = f'user_pref("{key}", {_parse_pref_value(value)});'
    if target is not None:
        ops: list[Operation] = [{"action": "replace", "line": target, "content": content}]
    else:
        # add insere APÓS a linha; para apendar: após a última (ou 0 se vazio)
        append_after = max(len(lines) - 1, 0)
        ops = [{"action": "add", "line": append_after, "content": content}]

    return edit_user_js(profile_id, ops)


def clean_cache(profile_id: str) -> None:
    """Remove caches regeneráveis do perfil. Nunca toca em dados."""
    base = PROFILES_DIR / profile_id
    for cache_name in CACHE_DIRS:
        cache_dir = base / cache_name
        if cache_dir.exists():
            shutil.rmtree(cache_dir, ignore_errors=True)
