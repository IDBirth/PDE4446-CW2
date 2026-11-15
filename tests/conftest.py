"""Shared pytest fixtures."""

import pytest

from tests.scenes import make_background


@pytest.fixture
def background():
    """A 640x480 cluttered background containing none of the target objects."""
    return make_background()
