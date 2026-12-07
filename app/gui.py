"""Совместимый entrypoint: запуск готового React-приложения."""
from pathlib import Path
import subprocess


def main():
    root = Path(__file__).resolve().parents[1]
    executable = root / "dist" / "win-unpacked" / "MTSLink.exe"
    if not executable.is_file():
        raise SystemExit("Сборка MTSLink.exe не найдена. Выполните npm run dist по README.")
    subprocess.Popen([str(executable)], cwd=executable.parent)
