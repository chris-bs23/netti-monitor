"""Thin wrapper so ``uv run python main.py`` still works."""

from src.main import main

if __name__ == "__main__":
    main()
