"""Detection and the agent must never see the answers.

The scorecard compares what they conclude with the simulator's ground truth. If either could
read that ground truth, the comparison would be meaningless. These tests fail if they do.
"""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
# Packages that must not know which accounts are fraudulent.
BLIND = ("detection", "agent", "learning")
# Shared plumbing that blind packages use. Ground truth must not travel through it either.
SHARED = ("bus", "store", "domain", "market")
FORBIDDEN_MODULE = "app.simulator"
FORBIDDEN_TEXT = "ground_truth"


def violations(path: Path) -> list[str]:
    """Every way this file could reach the simulator or its ground truth."""
    source = path.read_text()
    found: list[str] = []
    for node in ast.walk(ast.parse(source, filename=str(path))):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import: resolve it against the file's package
                package = path.relative_to(APP.parent).with_suffix("").parts[: -node.level]
                base = ".".join(package)
                names = [f"{base}.{node.module}" if node.module else base]
            else:
                names = [node.module or ""]
            names += [f"{names[0]}.{alias.name}" for alias in node.names]
        found += [
            f"{path.name}:{node.lineno} imports {name}"
            for name in names
            if name == FORBIDDEN_MODULE or name.startswith(FORBIDDEN_MODULE + ".")
        ]
    if FORBIDDEN_TEXT in source:
        found.append(f"{path.name} mentions {FORBIDDEN_TEXT}")
    return found


def python_files(*packages: str) -> list[Path]:
    return [file for package in packages for file in sorted((APP / package).rglob("*.py"))]


def test_the_packages_being_checked_exist() -> None:
    for package in (*BLIND, *SHARED):
        assert (APP / package / "__init__.py").is_file(), package
    assert (APP / "simulator" / "ground_truth.py").is_file()


@pytest.mark.parametrize("package", BLIND)
def test_blind_packages_never_import_the_simulator_or_mention_ground_truth(package: str) -> None:
    found = [v for file in python_files(package) for v in violations(file)]

    assert found == []


@pytest.mark.parametrize("package", SHARED)
def test_shared_packages_carry_no_ground_truth(package: str) -> None:
    found = [file.name for file in python_files(package) if FORBIDDEN_TEXT in file.read_text()]

    assert found == []


def test_loading_the_blind_packages_never_loads_the_ground_truth() -> None:
    # Catches an indirect route: a blind package importing something that imports it.
    script = """
import importlib, pkgutil, sys
import app.agent, app.detection
for package in (app.agent, app.detection):
    for module in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
        importlib.import_module(module.name)
print(sorted(name for name in sys.modules if name.startswith("app.simulator")))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=APP.parent,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "[]"


@pytest.mark.parametrize(
    "source",
    [
        "import app.simulator.ground_truth\n",
        "from app.simulator import ground_truth\n",
        "from app.simulator.ground_truth import GroundTruthStore\n",
        "from app import simulator\n",
        "from ..simulator import world\n",
        "rows = 'SELECT * FROM ground_truth'\n",
    ],
)
def test_the_check_catches_each_way_of_reaching_the_answers(
    source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_app = tmp_path / "app"
    planted = fake_app / "detection" / "planted.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(source)
    monkeypatch.setattr(sys.modules[__name__], "APP", fake_app)

    assert violations(planted) != []


def test_the_check_lets_ordinary_imports_through(tmp_path: Path) -> None:
    clean = tmp_path / "clean.py"
    clean.write_text("from app.store import EventStore\nimport app.simulation_notes\n")

    assert violations(clean) == []
