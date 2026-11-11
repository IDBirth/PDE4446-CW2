"""Shared pytest fixtures."""

import pytest

from tests.scenes import make_background


@pytest.fixture
def background():
    """A 640x480 cluttered background with no tennis-ball colours in it."""
    return make_background()
