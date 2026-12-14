import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from epicor_toolkit.client import EpicorClient, EpicorConfig  # noqa: E402
from epicor_toolkit.extract import extract_all  # noqa: E402
from epicor_toolkit.reports import build_reports  # noqa: E402
from mock_server.generate import AS_OF, generate  # noqa: E402
from mock_server.server import MockKineticServer, ServerConfig  # noqa: E402


@pytest.fixture(scope="session")
def tables():
    return generate()


def make_client(srv, **overrides):
    cfg = dict(base_url=srv.base_url, company=srv.config.company, api_key=srv.config.api_key,
               username=srv.config.username, password=srv.config.password,
               backoff_base=0.0, backoff_max=5.0)
    cfg.update(overrides)
    sleeps = []
    client = EpicorClient(EpicorConfig(**cfg), sleep=sleeps.append)
    client.sleeps = sleeps
    return client


@pytest.fixture(scope="session")
def server(tables):
    with MockKineticServer(ServerConfig(), tables=tables) as srv:
        yield srv


@pytest.fixture(scope="session")
def warehouse(tmp_path_factory, tables):
    """A warehouse built end to end through a server that fails 5% of requests."""
    tmp = tmp_path_factory.mktemp("wh")
    db = tmp / "warehouse.duckdb"
    with MockKineticServer(ServerConfig(fault_rate=0.05), tables=tables) as srv:
        client = make_client(srv)
        results = extract_all(client, db, tmp / "landing", full=True)
    guards = build_reports(db, AS_OF, tmp / "out")
    return {"db": db, "results": results, "guards": guards, "client": client, "out": tmp / "out"}
