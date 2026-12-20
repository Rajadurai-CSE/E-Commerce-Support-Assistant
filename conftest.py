"""Workspace test options shared by both independent backend test suites."""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--postgres",
        action="store_true",
        help="Run PostgreSQL integration checks on migrated, seeded local schemas",
    )
    parser.addoption(
        "--prompt-guard",
        action="store_true",
        help="Run live local Prompt Guard checks using explicitly prepared cached weights",
    )
    parser.addoption(
        "--live-agent",
        action="store_true",
        help="Use Gemini on six synthetic support scenarios, at most three agent calls each",
    )
