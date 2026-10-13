import pytest

from pwm.profiles import clean_cache, edit_user_js, set_pref

INITIAL = 'pref("a", 1);\npref("b", 2);\npref("c", 3);\n'


@pytest.fixture
def profile_dir(app_env):
    pdir = app_env / "profiles" / "test-profile"
    pdir.mkdir(parents=True)
    (pdir / "user.js").write_text(INITIAL)
    return pdir


def test_edit_bottom_up_preserves_lines(profile_dir):
    ops = [
        {"action": "remove", "line": 0},
        {"action": "add", "line": 1, "content": 'pref("new", true);'},
    ]

    result_path = edit_user_js("test-profile", ops)
    lines = result_path.read_text().splitlines()

    assert len(lines) == 3  # 3 originais - 1 removida + 1 adicionada
    assert 'pref("b", 2);' in lines[0]
    assert 'pref("new", true);' in lines[1]
    assert 'pref("c", 3);' in lines[2]


def test_mixed_ops_exact_result(profile_dir):
    user_js = profile_dir / "user.js"
    user_js.write_text(
        'pref("a", 1);\npref("b", 2);\npref("c", 3);\npref("d", 4);\npref("e", 5);\n'
    )
    ops = [
        {"action": "replace", "line": 3, "content": 'pref("D", 40);'},
        {"action": "remove", "line": 1},
        {"action": "add", "line": 0, "content": 'pref("N", 9);'},
    ]

    lines = edit_user_js("test-profile", ops).read_text().splitlines()

    # Aplicação bottom-up: replace@3, depois remove@1, depois add@0
    assert lines == [
        'pref("a", 1);',
        'pref("N", 9);',
        'pref("c", 3);',
        'pref("D", 40);',
        'pref("e", 5);',
    ]


def test_rollback_on_syntax_error(profile_dir):
    original = (profile_dir / "user.js").read_text()

    ops = [{"action": "replace", "line": 0, "content": 'pref("broken", (1);'}]

    with pytest.raises(RuntimeError, match="rollback aplicado"):
        edit_user_js("test-profile", ops)

    assert (profile_dir / "user.js").read_text() == original
    backups = list((profile_dir / ".backups").glob("user.js.*"))
    assert len(backups) == 1
    assert backups[0].read_text() == original


def test_rollback_on_remove_out_of_range(profile_dir):
    with pytest.raises(RuntimeError, match="fora do intervalo"):
        edit_user_js("test-profile", [{"action": "remove", "line": 99}])

    assert (profile_dir / "user.js").read_text() == INITIAL


def test_crlf_line_endings_preserved(app_env):
    pdir = app_env / "profiles" / "win-profile"
    pdir.mkdir(parents=True)
    (pdir / "user.js").write_bytes(b'pref("a", 1);\r\npref("b", 2);\r\n')

    edit_user_js("win-profile", [{"action": "remove", "line": 0}])

    data = (pdir / "user.js").read_bytes()
    assert data.count(b"\r\n") == 1


def test_add_at_last_line_appends(profile_dir):
    edit_user_js("test-profile", [
        {"action": "add", "line": 2, "content": 'pref("end", true);'},
    ])
    assert (profile_dir / "user.js").read_text().splitlines()[-1] == 'pref("end", true);'


def test_add_on_empty_file(profile_dir):
    (profile_dir / "user.js").write_text("")
    edit_user_js("test-profile", [{"action": "add", "line": 0, "content": "x"}])
    assert (profile_dir / "user.js").read_text() == "x\n"


def test_missing_user_js_raises(profile_dir):
    with pytest.raises(FileNotFoundError):
        edit_user_js("inexistente", [{"action": "remove", "line": 0}])


# ---------------------------------------------------------------- set_pref

def test_set_pref_replaces_existing_line(profile_dir):
    set_pref("test-profile", "browser.startup.page", "3")
    assert 'user_pref("browser.startup.page", 3);' in (profile_dir / "user.js").read_text()


def test_set_pref_replace_and_append_exact(profile_dir):
    (profile_dir / "user.js").write_text('user_pref("old.key", 1);\n')
    set_pref("test-profile", "old.key", "42")
    set_pref("test-profile", "new.bool", "true")
    set_pref("test-profile", "title", "Meu Site")

    content = (profile_dir / "user.js").read_text()
    assert 'user_pref("old.key", 42);' in content          # substituído
    assert 'user_pref("new.bool", true);' in content       # bool sem aspas
    assert 'user_pref("title", "Meu Site");' in content    # string com aspas


def test_set_pref_missing_profile_raises(app_env):
    with pytest.raises(FileNotFoundError):
        set_pref("fantasma", "k", "v")


# ---------------------------------------------------------------- clean_cache

def test_clean_cache_removes_only_caches(app_env):
    pdir = app_env / "profiles" / "dirty"
    (pdir / "cache2" / "sub").mkdir(parents=True)
    (pdir / "cache2" / "sub" / "f").write_text("c")
    (pdir / "startupCache").mkdir()
    (pdir / "user.js").write_text("keep")

    clean_cache("dirty")

    assert not (pdir / "cache2").exists()
    assert not (pdir / "startupCache").exists()
    assert (pdir / "user.js").read_text() == "keep"
