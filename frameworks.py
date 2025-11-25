from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass
class FrameworkCommand:
    framework: str
    name: str
    command: str
    cwd: Path | None = None
    required_commands: tuple[str, ...] = ()


def _detect_angular(root: Path) -> list[FrameworkCommand]:
    package_json = root / "package.json"
    angular_json = root / "angular.json"
    if not package_json.exists() and not angular_json.exists():
        return []

    try:
        pkg = json.loads(package_json.read_text(encoding="utf-8")) if package_json.exists() else {}
    except json.JSONDecodeError:
        pkg = {}
    deps = {
        *(pkg.get("dependencies") or {}).keys(),
        *(pkg.get("devDependencies") or {}).keys(),
    }
    if not angular_json.exists() and not any(dep.startswith("@angular") for dep in deps):
        return []

    commands: list[FrameworkCommand] = [
        FrameworkCommand("Angular", "angular-lint", "npm run lint", required_commands=("npm",)),
        FrameworkCommand("Angular", "angular-test", "npm test -- --watch=false", required_commands=("npm",)),
        FrameworkCommand("Angular", "angular-build", "npm run build", required_commands=("npm",)),
    ]
    return commands


def _detect_django(root: Path) -> list[FrameworkCommand]:
    manage_py = root / "manage.py"
    requirements = root / "requirements.txt"
    has_django = manage_py.exists()
    if requirements.exists():
        try:
            text = requirements.read_text(encoding="utf-8").lower()
            has_django = has_django or "django" in text
        except OSError:
            pass
    if not has_django:
        return []

    cmd_prefix = "python manage.py"
    return [
        FrameworkCommand("Django", "django-check", f"{cmd_prefix} check", required_commands=("python",)),
        FrameworkCommand("Django", "django-tests", f"{cmd_prefix} test", required_commands=("python",)),
        FrameworkCommand("Django", "django-migrate-check", f"{cmd_prefix} migrate --check --noinput", required_commands=("python",)),
    ]


def detect_framework_commands(root: Path) -> list[FrameworkCommand]:
    commands: list[FrameworkCommand] = []
    root = root.resolve()
    commands.extend(_detect_angular(root))
    commands.extend(_detect_django(root))
    return commands


def write_framework_manifest(commands: Iterable[FrameworkCommand], target: Path) -> None:
    payload = {
        "frameworks": [
            {
                "framework": cmd.framework,
                "name": cmd.name,
                "command": cmd.command,
                "cwd": str(cmd.cwd) if cmd.cwd else None,
                "required_commands": list(cmd.required_commands),
            }
            for cmd in commands
        ]
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
