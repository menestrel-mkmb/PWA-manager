"""user.js declarativo (aba Scripts): leitura, status e edição em lote.

A fonte da verdade é o **arquivo no disco** (D4 de docs/scripts-tab.md):
o status é derivado da leitura e toda mutação é idempotente — aplicar duas
vezes produz os mesmos bytes e remover chave ausente é no-op.

Mutação roda sob `profile_ops()` (F11-D1) para não colidir com pack/unpack
de lock/apply no mesmo profile.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pwm.oplock import profile_ops
from pwm.profiles import Operation, _edit_at

# user_pref("chave", valor); — o Firefox grava uma pref por linha.
# Valor: string JS com escapes OU literal (true/false/número).
_PREF_RE = re.compile(
    r'^\s*user_pref\(\s*'
    r'(?P<key>"(?:[^"\\]|\\.)*")\s*,\s*'
    r'(?P<value>"(?:[^"\\]|\\.)*"|[^;]*?)'
    r'\s*\)\s*;\s*$'
)

STATUS_APPLIED = "applied"
STATUS_MISSING = "missing"
STATUS_DIVERGENT = "divergent"
STATUS_NO_FILE = "no_file"

# Literal não parseável (só acontece com user.js corrompido): nunca é igual
# a nenhum valor esperado (type(...) is type(...) falha contra object).
_UNPARSED = object()


def render_pref_value(value: Any) -> str:
    """Literal JS de um valor `bool | int | str` (aceito pelo CRUD de scripts)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    raise TypeError(f"Unsupported pref value: {value!r}")


def _decode_js_string(quoted: str) -> str:
    try:
        return json.loads(quoted)
    except ValueError:
        return quoted[1:-1]


def _parse_literal(raw: str) -> Any:
    raw = raw.strip()
    try:
        return json.loads(raw)  # true/false, inteiros, "strings"
    except ValueError:
        return _UNPARSED


def _parse_lines(lines: list[str]) -> dict[str, Any]:
    """key -> valor Python; última ocorrência vence (semanântica do Firefox)."""
    prefs: dict[str, Any] = {}
    for line in lines:
        m = _PREF_RE.match(line)
        if m:
            prefs[_decode_js_string(m.group("key"))] = _parse_literal(m.group("value"))
    return prefs


def _value_eq(expected: Any, actual: Any) -> bool:
    """Igualdade tipada: `true` nunca é igual a `1` (Python diz que sim)."""
    return type(expected) is type(actual) and expected == actual


def _read_lines(path: Path) -> list[str]:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read().splitlines(keepends=True)


def parse_prefs(path: Path) -> dict[str, Any]:
    """Lê o user.js e devolve `key -> valor` (vazio se o arquivo não existe)."""
    if not path.exists():
        return {}
    return _parse_lines(_read_lines(path))


def status_prefs(path: Path, prefs: Mapping[str, Any]) -> str:
    """Status de um conjunto de prefs num arquivo.

    - `applied`    : todas as chaves presentes com o valor esperado;
    - `divergent`  : todas as chaves presentes, alguma com valor diferente;
    - `missing`    : alguma chave ausente;
    - `no_file`    : user.js inexistente (aplicar cria o arquivo).
    """
    if not path.exists():
        return STATUS_NO_FILE
    current = parse_prefs(path)
    missing = divergent = False
    for key, value in prefs.items():
        if key not in current:
            missing = True
        elif not _value_eq(value, current[key]):
            divergent = True
    if missing:
        return STATUS_MISSING
    if divergent:
        return STATUS_DIVERGENT
    return STATUS_APPLIED


def find_conflicts(path: Path) -> list[dict]:
    """Todas as chaves com ocorrências de valores divergentes (B1 do v2).

    Varre TODAS as linhas/TODAS as chaves — `status_prefs` só vê a última
    ocorrência (semântica do Firefox); aqui a contradição no meio do arquivo
    é o que interessa. Duplicata com valor igual não é conflito (redundante,
    não contraditório). Retorna `[{key, occurrences: [{line, raw}]}]`.
    """
    if not path.exists():
        return []
    occ: dict[str, list[tuple[int, Any, str]]] = {}
    for line_no, line in enumerate(_read_lines(path), 1):
        m = _PREF_RE.match(line)
        if not m:
            continue
        key = _decode_js_string(m.group(1))
        raw = m.group(2).strip()
        occ.setdefault(key, []).append((line_no, _parse_literal(raw), raw))
    report: list[dict] = []
    for key, items in occ.items():
        distinct: list[Any] = []
        for _, value, _ in items:
            if not any(_value_eq(value, known) for known in distinct):
                distinct.append(value)
        if len(distinct) > 1:
            report.append({
                "key": key,
                "occurrences": [
                    {"line": line_no, "raw": raw} for line_no, _, raw in items
                ],
            })
    return report


def set_prefs(path: Path, prefs: Mapping[str, Any]) -> bool:
    """Upsert de N prefs numa única escrita (1 backup + rollback).

    Retorna `True` se o arquivo mudou; `False` quando já estava aplicado
    (idempotência — não gera backup nem toca nos bytes).
    """
    if not prefs:
        return False
    # valida tipos antes de qualquer IO
    rendered = {k: render_pref_value(v) for k, v in prefs.items()}

    with profile_ops():
        lines = _read_lines(path) if path.exists() else []
        current = _parse_lines(lines)
        # EOL do arquivo: linha nova em arquivo CRLF não pode nascer com LF
        eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
        ops: list[Operation] = []
        new_lines: list[str] = []

        for key, value in prefs.items():
            content = (
                f"user_pref({json.dumps(key, ensure_ascii=False)}, "
                f"{rendered[key]});{eol}"
            )
            if key in current:
                if _value_eq(value, current[key]):
                    continue
                idx = _last_line_with_key(lines, key)
                ops.append({"action": "replace", "line": idx, "content": content})
            else:
                new_lines.append(content)

        if new_lines:
            last = len(lines) - 1
            replaced = {int(op["line"]) for op in ops}
            if lines and last not in replaced and not lines[-1].endswith(("\n", "\r")):
                # última linha sem quebra: gruda no append — normaliza antes
                lines[last] += eol
                ops.append({"action": "replace", "line": last, "content": lines[last]})
            # um único op "add" com todas as linhas (multiline) = append final
            ops.append({
                "action": "add",
                "line": max(last, 0),
                "content": "".join(new_lines),
            })

        if not ops:
            return False
        _edit_at(path, ops, create=True)
        return True


def remove_prefs(path: Path, keys: set[str] | list[str]) -> bool:
    """Remove TODAS as linhas de `keys`. Chave ausente = no-op (`False`)."""
    if not path.exists() or not keys:
        return False
    wanted = set(keys)

    with profile_ops():
        lines = _read_lines(path)
        # bottom-up direto: índices decrescentes mantêm os demais válidos
        ops: list[Operation] = [
            {"action": "remove", "line": i}
            for i in range(len(lines) - 1, -1, -1)
            if (m := _PREF_RE.match(lines[i]))
            and _decode_js_string(m.group("key")) in wanted
        ]
        if not ops:
            return False
        _edit_at(path, ops)
        return True


def _last_line_with_key(lines: list[str], key: str) -> int:
    """Índice da ÚLTIMA ocorrência da chave (é ela que o Firefox respeita)."""
    for i in range(len(lines) - 1, -1, -1):
        m = _PREF_RE.match(lines[i])
        if m and _decode_js_string(m.group("key")) == key:
            return i
    raise KeyError(key)
