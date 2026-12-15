"""Guarda: logs de pwm/ e adapter/ sempre em inglês (não entram no catálogo)."""
from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_LOGGER_METHODS = {
    "debug",
    "info",
    "warning",
    "warn",
    "error",
    "exception",
    "critical",
}
_ACCENT = re.compile(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]")
_PT_WORDS = re.compile(
    r"\b("
    r"não|para|com|sem|erro|erros|falha|falhas|falhou|falharam|arquivo|arquivos|"
    r"chave|chaves|senha|senhas|perfil|perfis|banco|serviço|iniciado|iniciada|"
    r"conclu[íi]d[oa]s?|removid[oa]s?|criptografad[oa]s?|atualizad[oa]s?|"
    r"nenhum|nenhuma|encontrad[oa]s?|durante|após|antes|ileg[íi]vel|"
    r"dispon[íi]vel|ausente|ausentes|abortad[oa]s?|criad[oa]s?|restaurad[oa]s?|"
    r"pulad[oa]s?|suspens[oa]s?|selad[oa]s?|abert[oa]s?|conflito|conflitos|"
    r"trocad[oa]s?|migrad[oa]s?|migração|v[íi]nculo|v[íi]nculos|"
    r"aplicad[oa]s?|importad[oa]s?|exportad[oa]s?|extra[íi]d[oa]s?|extraindo|"
    r"aguardando|prova|diretório|pasta|versão|formato|inv[áa]lid[oa]s?|"
    r"corrompid[oa]s?|incorreta|expirad[oa]s?|adquirid[oa]s?|detectad[oa]s?|"
    r"recomeçando|pulando|segurou|deselad[oa]s?|rejeitad[oa]s?|esperado|"
    r"objeto|cofre|sentinela|metadado|metadados|recurso|rodada|rodadas"
    r")\b",
    re.IGNORECASE,
)


def _message(node: ast.Call) -> str | None:
    if not node.args:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.JoinedStr):
        return "".join(
            value.value
            for value in arg.values
            if isinstance(value, ast.Constant) and isinstance(value.value, str)
        )
    return None


def _is_logger_call(node: ast.Call) -> bool:
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in _LOGGER_METHODS:
        return False
    target = func.value
    if isinstance(target, ast.Name) and target.id in {"log", "logger", "_log"}:
        return True
    return (
        isinstance(target, ast.Call)
        and isinstance(target.func, ast.Name)
        and target.func.id == "get_logger"
    )


def _iter_log_messages() -> Iterator[tuple[Path, int, str]]:
    for root in ("pwm", "adapter"):
        for path in sorted((ROOT / root).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not _is_logger_call(node):
                    continue
                message = _message(node)
                if message is not None:
                    yield path, node.lineno, message


def test_log_templates_are_english() -> None:
    messages = list(_iter_log_messages())
    assert len(messages) >= 170
    bad = []
    for path, lineno, message in messages:
        if _ACCENT.search(message) or _PT_WORDS.search(message):
            bad.append(f"{path.relative_to(ROOT)}:{lineno}: {message}")
    assert not bad, "log messages must be in English:\n" + "\n".join(bad)


def _strings_in(node: ast.AST) -> list[str]:
    out = []
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            out.append(child.value)
        elif isinstance(child, ast.JoinedStr):
            out.append(
                "".join(
                    value.value
                    for value in child.values
                    if isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                )
            )
    return out


def _iter_exception_messages() -> Iterator[tuple[Path, int, str]]:
    for root in ("pwm", "adapter"):
        for path in sorted((ROOT / root).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                    for message in _strings_in(node.exc):
                        if len(message) > 1:
                            yield path, node.lineno, message
                elif isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name)
                    and target.id == "default_message"
                    for target in node.targets
                ):
                    for message in _strings_in(node.value):
                        if len(message) > 1:
                            yield path, node.lineno, message


def test_exception_messages_are_english() -> None:
    messages = list(_iter_exception_messages())
    assert len(messages) >= 80
    bad = []
    for path, lineno, message in messages:
        if _ACCENT.search(message) or _PT_WORDS.search(message):
            bad.append(f"{path.relative_to(ROOT)}:{lineno}: {message}")
    assert not bad, "exception messages must be in English:\n" + "\n".join(bad)


def test_pwm_error_str_is_english() -> None:
    from pwm.errors import PwmError
    from pwm.scripts import ScriptError

    assert str(PwmError(code="internal.unexpected")) == "Unexpected error."
    assert str(ScriptError(code="scripts.title_required")) == (
        "Title is required."
    )


def _iter_print_messages() -> Iterator[tuple[Path, int, str]]:
    for root in ("pwm", "adapter"):
        for path in sorted((ROOT / root).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "print"
                ):
                    continue
                for arg in node.args:
                    for message in _strings_in(arg):
                        if len(message) > 1:
                            yield path, node.lineno, message


def test_print_messages_are_english() -> None:
    messages = list(_iter_print_messages())
    assert len(messages) >= 20
    bad = []
    for path, lineno, message in messages:
        if _ACCENT.search(message) or _PT_WORDS.search(message):
            bad.append(f"{path.relative_to(ROOT)}:{lineno}: {message}")
    assert not bad, "print messages must be in English:\n" + "\n".join(bad)


# SQL das migrações v2/v3 carrega os seeds antigos para comparação; o
# dicionário de senhas fracas tem a palavra "senha" de propósito.
_HARDCODED_PT_ALLOWLIST = {"pwm/db.py", "pwm/strength.py"}


def test_no_hardcoded_portuguese_string_literals() -> None:
    bad = []
    for root in ("pwm", "adapter"):
        for path in sorted((ROOT / root).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel in _HARDCODED_PT_ALLOWLIST:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            doc_nodes: set[int] = set()
            for node in ast.walk(tree):
                if isinstance(
                    node,
                    (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                ) and node.body:
                    first = node.body[0]
                    if (
                        isinstance(first, ast.Expr)
                        and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)
                    ):
                        doc_nodes.add(id(first.value))
            for node in ast.walk(tree):
                messages: list[str] = []
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in doc_nodes
                ):
                    messages = [node.value]
                elif isinstance(node, ast.JoinedStr):
                    messages = [
                        "".join(
                            value.value
                            for value in node.values
                            if isinstance(value, ast.Constant)
                            and isinstance(value.value, str)
                        )
                    ]
                for message in messages:
                    if _ACCENT.search(message) or _PT_WORDS.search(message):
                        bad.append(
                            f"{rel}:{node.lineno}: {message[:120]}"
                        )
    assert not bad, "hardcoded pt-BR outside catalogs:\n" + "\n".join(bad)
