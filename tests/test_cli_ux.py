from __future__ import annotations

import json
import subprocess
import sys

from relator import cli
from relator.spec_workspace import validate_spec_file


def test_module_help_lists_cli_workflows():
    result = subprocess.run([sys.executable, "-m", "relator", "--help"], capture_output=True, text=True)
    assert result.returncode == 0
    assert all(name in result.stdout for name in ("spec new", "spec validate", "form list", "--inspect"))


def test_cli_context_and_path_diagnostics(tmp_path, capsys):
    spec = tmp_path / "order.md"
    ctx = tmp_path / "bad.json"
    assert cli.main(["spec", "inspect", str(spec)]) == 1
    assert spec.name in capsys.readouterr().err
    spec.write_text("# Order\n[[count]]", encoding="utf-8")
    ctx.write_text("{", encoding="utf-8")
    assert cli.main(["spec", "view", str(spec), "--compiled", "--context", str(ctx), "--json"]) == 1
    failure = json.loads(capsys.readouterr().out)
    assert not failure["ok"] and "строка 1" in failure["error"]
    ctx.write_text("[]", encoding="utf-8")
    assert cli.main(["--template", str(spec), "--context", str(ctx), "--print"]) == 1
    assert "JSON-объект" in capsys.readouterr().err


def test_bad_sidecar_warns_and_strict_fails(tmp_path, capsys):
    spec = tmp_path / "order.md"
    spec.write_text("---\nspec_format: relator-spec/v1\n---\n# Order", encoding="utf-8")
    (tmp_path / "order.relator-context.json").write_text("[", encoding="utf-8")
    assert cli.main(["spec", "build", str(spec)]) == 0
    assert "order.relator-context.json" in capsys.readouterr().err
    assert not validate_spec_file(spec, strict=True)["ok"]
    assert cli.main(["spec", "build", str(spec), "--strict"]) == 1


def test_init_and_new_preserve_existing_work(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "specs"
    root.mkdir()
    context = root / "payment.relator-context.json"
    context.write_text('{"value": 7}', encoding="utf-8")
    assert cli.main(["spec", "new", "payment", "--with-context", "--json"]) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]
    assert json.loads(context.read_text()) == {"value": 7}
    path = root / "payment.md"
    assert not path.exists()
    path.write_text("# Existing", encoding="utf-8")
    assert cli.main(["spec", "init", str(path)]) == 1
    assert path.read_text() == "# Existing"
    assert cli.main(["spec", "init", str(path), "--force"]) == 0
    assert path.read_text() != "# Existing"
