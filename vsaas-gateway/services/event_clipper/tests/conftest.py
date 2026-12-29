# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from ec_testkit import Clock, FakeLink, FakeSM

from event_clipper.store import Store


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def sm() -> FakeSM:
    return FakeSM()


@pytest.fixture
def link() -> FakeLink:
    return FakeLink()


@pytest.fixture
async def store(tmp_path: Path, clock: Clock) -> AsyncIterator[Store]:
    store = Store(tmp_path / "state.db", clock)
    await store.open()
    yield store
    await store.close()
