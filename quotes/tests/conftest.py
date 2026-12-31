"""Keep host login credentials out of HTTP tests, including during collection."""

import pytest


def pytest_configure(config):
    # The desktop app loads its .env during import. Login tests supply their own user.
    env = pytest.MonkeyPatch()
    for name in ("QUOTES_LOGIN_USERNAME", "QUOTES_LOGIN_PASSWORD"):
        env.setenv(name, "")
    config.add_cleanup(env.undo)
