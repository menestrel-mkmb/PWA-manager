import pytest

from pwm.userjs import (
    STATUS_APPLIED,
    STATUS_DIVERGENT,
    STATUS_MISSING,
    STATUS_NO_FILE,
    parse_prefs,
    remove_prefs,
    render_pref_value,
    set_prefs,
    status_prefs,
)


@pytest.fixture
def user_js(app_env, tmp_path):
    p = tmp_path / "profile" / "user.js"
    p.parent.mkdir()
    p.write_text('user_pref("keep", 1);\n')
    return p


def test_render_pref_value_types():
    assert render_pref_value(True) == "true"
    assert render_pref_value(False) == "false"
    assert render_pref_value(51200) == "51200"
    assert render_pref_value("pt-BR") == '"pt-BR"'
    with pytest.raises(TypeError):
        render_pref_value(1.5)
    with pytest.raises(TypeError):
        render_pref_value(None)


def test_parse_prefs_typed_and_last_wins(user_js):
    user_js.write_text(
        'user_pref("a", true);\n'
        'user_pref("b", 51200);\n'
        'user_pref("c", "hello");\n'
        'user_pref("a", false);\n'
    )
    prefs = parse_prefs(user_js)
    assert prefs == {"a": False, "b": 51200, "c": "hello"}


def test_parse_prefs_missing_file(tmp_path):
    assert parse_prefs(tmp_path / "nope" / "user.js") == {}


def test_status_transitions(user_js):
    prefs = {"browser.cache.disk.capacity": 51200}

    assert status_prefs(user_js.parent / "inexistente" / "user.js", prefs) == STATUS_NO_FILE
    assert status_prefs(user_js, prefs) == STATUS_MISSING

    assert set_prefs(user_js, prefs) is True
    assert status_prefs(user_js, prefs) == STATUS_APPLIED

    user_js.write_text(
        user_js.read_text().replace(
            'user_pref("browser.cache.disk.capacity", 51200);',
            'user_pref("browser.cache.disk.capacity", 999);',
        )
    )
    assert status_prefs(user_js, prefs) == STATUS_DIVERGENT


def test_status_partial_is_missing(user_js):
    prefs = {"k1": 1, "k2": 2}
    set_prefs(user_js, {"k1": 1})
    assert status_prefs(user_js, prefs) == STATUS_MISSING


def test_bool_vs_int_is_divergent(user_js):
    prefs = {"flag": True}
    set_prefs(user_js, {"flag": 1})
    assert status_prefs(user_js, prefs) == STATUS_DIVERGENT


def test_set_prefs_creates_missing_file(app_env, tmp_path):
    p = tmp_path / "template" / "user.js"
    assert set_prefs(p, {"k": "v"}) is True
    assert p.read_text() == 'user_pref("k", "v");\n'
    # cria o diretório (template nasce sem user.js)
    assert p.parent.is_dir()


def test_userjs_backups_keep_last_five(user_js):
    backup_dir = user_js.parent / ".backups"
    backup_dir.mkdir()
    for i in range(6):
        (backup_dir / f"user.js.2000010{i + 1}_000000").write_text("old\n")

    assert set_prefs(user_js, {"retention": 1}) is True

    kept = sorted(backup_dir.glob("user.js.*"))
    assert len(kept) == 5, "backups antigos inflam o .aes do perfil"


def test_set_prefs_idempotent_bytes_and_no_extra_backup(user_js):
    prefs = {"browser.cache.disk.capacity": 51200, "geo": 2}

    assert set_prefs(user_js, prefs) is True
    first = user_js.read_bytes()
    backups = list(user_js.parent.glob(".backups/user.js.*"))
    assert len(backups) == 1

    assert set_prefs(user_js, prefs) is False  # já aplicado: no-op
    assert user_js.read_bytes() == first
    assert list(user_js.parent.glob(".backups/user.js.*")) == backups  # sem novo backup


def test_set_prefs_replaces_divergent_value(user_js):
    set_prefs(user_js, {"k": 1})
    assert set_prefs(user_js, {"k": 2}) is True
    assert parse_prefs(user_js) == {"keep": 1, "k": 2}


def test_set_prefs_appends_when_file_has_no_trailing_newline(app_env, tmp_path):
    p = tmp_path / "profile" / "user.js"
    p.parent.mkdir()
    p.write_text('user_pref("a", 1);')  # sem \n final

    set_prefs(p, {"b": 2})

    assert p.read_text().splitlines() == [
        'user_pref("a", 1);',
        'user_pref("b", 2);',
    ]


def test_set_prefs_preserves_crlf(user_js):
    user_js.write_bytes(b'user_pref("a", 1);\r\n')
    set_prefs(user_js, {"b": 2})
    data = user_js.read_bytes()
    assert data.count(b"\r\n") == 2
    assert b"b" in data


def test_set_prefs_multiple_new_lines_in_one_write(user_js):
    set_prefs(user_js, {"x": 1, "y": True, "z": "s"})
    assert parse_prefs(user_js) == {"keep": 1, "x": 1, "y": True, "z": "s"}


def test_set_prefs_empty_is_noop(user_js):
    before = user_js.read_bytes()
    assert set_prefs(user_js, {}) is False
    assert user_js.read_bytes() == before


def test_remove_prefs_drops_all_occurrences_and_is_idempotent(user_js):
    user_js.write_text(
        'user_pref("a", 1);\nkeep\nuser_pref("a", 2);\nuser_pref("b", 3);\n'
    )
    assert remove_prefs(user_js, {"a"}) is True
    content = user_js.read_text()
    assert 'user_pref("a"' not in content
    assert 'user_pref("b", 3);' in content

    assert remove_prefs(user_js, {"a"}) is False  # ausente: no-op
    assert remove_prefs(user_js, {"inexistente"}) is False


def test_remove_prefs_missing_file_is_noop(tmp_path):
    assert remove_prefs(tmp_path / "no.js", {"a"}) is False


def test_set_prefs_unparsable_literal_never_matches(user_js):
    user_js.write_text('user_pref("k", oops);\n')  # corrompida (keep sobrescrito)
    assert status_prefs(user_js, {"k": "oops"}) == STATUS_DIVERGENT
    assert set_prefs(user_js, {"k": "oops"}) is True
    assert parse_prefs(user_js) == {"k": "oops"}


# ------------------------------------------- find_conflicts (v2, B1)


def test_find_conflicts_reports_divergent_duplicates(user_js):
    from pwm.userjs import find_conflicts

    user_js.write_text(
        'user_pref("dup", 1);\n'
        'user_pref("keep", true);\n'
        'user_pref("dup", 2);\n'
    )
    report = find_conflicts(user_js)
    assert len(report) == 1
    assert report[0]["key"] == "dup"
    assert [(o["line"], o["raw"]) for o in report[0]["occurrences"]] == [
        (1, "1"), (3, "2"),
    ]


def test_find_conflicts_ignores_equal_duplicates(user_js):
    from pwm.userjs import find_conflicts

    user_js.write_text('user_pref("same", 7);\nuser_pref("same", 7);\n')
    assert find_conflicts(user_js) == []


def test_find_conflicts_typed_bool_vs_int(user_js):
    from pwm.userjs import find_conflicts

    user_js.write_text('user_pref("f", true);\nuser_pref("f", 1);\n')
    assert [c["key"] for c in find_conflicts(user_js)] == ["f"]


def test_find_conflicts_missing_file(tmp_path):
    from pwm.userjs import find_conflicts

    assert find_conflicts(tmp_path / "nope" / "user.js") == []


def test_set_prefs_string_with_unbalanced_parenthesis(user_js):
    """Achado 5: parêntese dentro de string JS não é erro de sintaxe."""
    assert set_prefs(user_js, {"qa.paren": "open ( paren"}) is True
    assert parse_prefs(user_js)["qa.paren"] == "open ( paren"


def test_remove_prefs_ignores_parenthesis_inside_string(user_js):
    """Achado 5: remover pref não pode falhar por ')' em outra string."""
    user_js.write_text(
        'user_pref("keep", "x)");\nuser_pref("a", 1);\n'
    )
    assert remove_prefs(user_js, {"a"}) is True
    assert "a" not in parse_prefs(user_js)
    assert parse_prefs(user_js)["keep"] == "x)"


def test_set_prefs_escapes_key_with_quotes_and_remove(user_js):
    key = 'pref"quoted\\key'
    assert set_prefs(user_js, {key: "value"}) is True
    assert parse_prefs(user_js)[key] == "value"
    assert status_prefs(user_js, {key: "value"}) == STATUS_APPLIED
    assert remove_prefs(user_js, {key}) is True
    assert key not in parse_prefs(user_js)


def test_set_prefs_backup_collision_in_same_second(app_env, tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from pwm import profiles

    fixed = datetime(2026, 10, 8, 12, 0, 0, tzinfo=UTC)

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(profiles, "datetime", FakeDT)
    p = tmp_path / "profile" / "user.js"
    p.parent.mkdir()
    p.write_text('user_pref("a", 1);\n')
    assert set_prefs(p, {"a": 2}) is True
    assert set_prefs(p, {"a": 3}) is True
    backups = sorted(p.parent.glob(".backups/user.js.*"))
    assert [b.name for b in backups] == [
        "user.js.20261008_120000",
        "user.js.20261008_120000-1",
    ]


def test_edit_tolerates_parentheses_in_js_comments(user_js):
    user_js.write_text(
        '// comentario (aberto\n'
        'user_pref("a", 1);\n'
        '/* fechado ) */\n'
    )
    assert set_prefs(user_js, {"b": 2}) is True
    assert parse_prefs(user_js) == {"a": 1, "b": 2}
