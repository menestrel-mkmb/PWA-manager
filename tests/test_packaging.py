"""Guards de empacotamento do runtime de produção (docs/runtime-production.md F1.2).

O wheel precisa embutir `adapter` (API) e `ui`: sem isso, `pip install .`
fora do checkout sobe um servidor sem rotas e sem `index.html`, e
`adapter/main.py` (`Path(__file__).parent.parent / "ui"`) não acha a UI.
"""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_wheel_embeds_adapter_and_ui() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = data["tool"]["hatch"]["build"]["targets"]["wheel"]

    assert "pwm" in wheel["packages"]
    assert "adapter" in wheel["packages"], "wheel sem o adapter = API ausente"
    assert wheel["force-include"]["ui"] == "ui", (
        "UI fora do wheel: adapter/main.py não encontra index.html"
    )


def test_adapter_resolves_ui_as_sibling_of_package() -> None:
    """Contrato de path: UI é `Path(__file__).parent.parent / "ui"`.

    É esse cálculo que faz o mesmo código funcionar nos dois layouts —
    `<repo>/ui` no checkout e `<site-packages>/ui` no wheel (force-include).
    Se mudar aqui, o layout do wheel tem que mudar junto.
    """
    main_py = (ROOT / "adapter" / "main.py").read_text(encoding="utf-8")
    assert 'ui_dir = Path(__file__).parent.parent / "ui"' in main_py
    assert (ROOT / "ui" / "index.html").is_file()
