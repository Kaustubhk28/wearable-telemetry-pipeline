"""
pytest configuration file
Registers custom markers and command-line options
"""

import pytest


def pytest_configure(config):
    """Register custom markers"""
    config.addinivalue_line(
        "markers", 
        "integration: marks tests as integration tests (require AWS credentials)"
    )


def pytest_addoption(parser):
    """Add custom command-line options"""
    parser.addoption(
        "--integration",
        action="store_true",
        default=False,
        help="run integration tests that require AWS credentials"
    )


def pytest_collection_modifyitems(config, items):
    """Skip integration tests unless --integration flag is provided"""
    if config.getoption("--integration"):
        # --integration flag provided, run integration tests
        return
    
    # Skip integration tests by default
    skip_integration = pytest.mark.skip(reason="need --integration option to run")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip_integration)