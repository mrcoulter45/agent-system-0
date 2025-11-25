import importlib.util
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
MODULE_NAME = "agent_system_frameworks"
FRAMEWORKS_SPEC = importlib.util.spec_from_file_location(MODULE_NAME, PROJECT_DIR / "frameworks.py")
frameworks = importlib.util.module_from_spec(FRAMEWORKS_SPEC)
sys.modules[MODULE_NAME] = frameworks
assert FRAMEWORKS_SPEC.loader is not None
FRAMEWORKS_SPEC.loader.exec_module(frameworks)


def test_detect_framework_commands_for_angular(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({"devDependencies": {"@angular/cli": "^17.0.0"}}),
        encoding="utf-8",
    )
    (tmp_path / "angular.json").write_text("{}", encoding="utf-8")

    commands = frameworks.detect_framework_commands(tmp_path)

    names = {cmd.name for cmd in commands}
    assert {"angular-lint", "angular-test", "angular-build"} == names
    for cmd in commands:
        assert "npm" in cmd.required_commands


def test_detect_framework_commands_for_django(tmp_path):
    (tmp_path / "manage.py").write_text("print('hi')", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("Django==4.2.0", encoding="utf-8")

    commands = frameworks.detect_framework_commands(tmp_path)

    names = {cmd.name for cmd in commands}
    assert {"django-check", "django-tests", "django-migrate-check"} == names
    for cmd in commands:
        assert "python" in cmd.required_commands


def test_write_framework_manifest(tmp_path):
    commands = [
        frameworks.FrameworkCommand(
            framework="Angular",
            name="angular-test",
            command="npm test",
            cwd=tmp_path,
            required_commands=("npm",),
        )
    ]
    manifest = tmp_path / "framework_commands.json"

    frameworks.write_framework_manifest(commands, manifest)

    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["frameworks"][0]["name"] == "angular-test"
    assert data["frameworks"][0]["cwd"] == str(tmp_path)
