from datetime import date, datetime

import pytest

from epicor_toolkit.client import (EpicorAuthError, EpicorHTTPError, EpicorRetryError, all_of,
                                   odata_literal, where)
from mock_server.server import MockKineticServer, ServerConfig

from .conftest import make_client


def test_odata_literals():
    assert odata_literal("O'Brien") == "'O''Brien'"
    assert odata_literal(date(2026, 11, 1)) == "2026-11-01T00:00:00Z"
    assert odata_literal(datetime(2026, 11, 1, 7, 30)) == "2026-11-01T07:30:00Z"
    assert odata_literal(True) == "true" and odata_literal(None) == "null"
    assert odata_literal(42) == "42"
    assert all_of(where("A", "eq", 1), None, where("B", "ge", 2.5)) == "A eq 1 and B ge 2.5"
    assert all_of(None) is None


@pytest.mark.parametrize("page_size", [100, 250, 1000])
def test_entity_set_paging_returns_every_row_once(server, tables, page_size):
    # 1000 is larger than the server's page, so the client must follow nextLinks;
    # 100 is smaller, so it must page with $skip.
    client = make_client(server)
    rows = list(client.get_entity_set("Erp.BO.JobEntrySvc", "JobEntries",
                                      orderby=["JobNum"], page_size=page_size))
    assert len(rows) == len(tables["JobHead"])
    assert len({r["JobNum"] for r in rows}) == len(rows)


def test_baq_paging(server, tables):
    client = make_client(server)
    rows = list(client.get_baq("TK-LaborDetail", orderby=["LaborDtl_LaborDtlSeq"], page_size=700))
    assert len(rows) == len(tables["LaborDtl"])
    assert client.stats.pages == -(-len(rows) // 700) + (1 if len(rows) % 700 == 0 else 0)


def test_select_and_filter(server, tables):
    client = make_client(server)
    rows = list(client.get_baq(
        "TK-LaborDetail", select=["LaborDtl_LaborDtlSeq", "LaborDtl_LaborHrs"],
        filter=all_of(where("LaborDtl_ResourceGrpID", "eq", "WELD"),
                      where("LaborDtl_ClockInDate", "ge", date(2026, 6, 1))),
        orderby=["LaborDtl_LaborDtlSeq"]))
    expected = [r for r in tables["LaborDtl"]
                if r["ResourceGrpID"] == "WELD" and r["ClockInDate"] >= "2026-06-01T00:00:00"]
    assert len(rows) == len(expected) > 0
    assert set(rows[0]) == {"LaborDtl_LaborDtlSeq", "LaborDtl_LaborHrs"}


def test_count(server, tables):
    client = make_client(server)
    assert client.count(client.entity_set_url("Erp.BO.PartSvc", "Parts")) == len(tables["Part"])


def test_retries_recover_from_throttling_and_errors(tables):
    with MockKineticServer(ServerConfig(fault_rate=0.3, fault_seed=1), tables=tables) as srv:
        client = make_client(srv, max_retries=8)
        rows = list(client.get_baq("TK-LaborDetail", orderby=["LaborDtl_LaborDtlSeq"],
                                   page_size=500))
        assert len(rows) == len(tables["LaborDtl"])
        assert len({r["LaborDtl_LaborDtlSeq"] for r in rows}) == len(rows)
        assert client.stats.retries == srv.state.faults > 0
        # 429s carry Retry-After: 1, which the client honors
        assert 1.0 in client.sleeps


def test_gives_up_after_max_retries(tables):
    with MockKineticServer(ServerConfig(fault_rate=1.0), tables=tables) as srv:
        client = make_client(srv, max_retries=2)
        with pytest.raises(EpicorRetryError):
            list(client.get_entity_set("Erp.BO.PartSvc", "Parts"))
        assert client.stats.requests == 3


def test_bad_api_key_fails_fast(server):
    client = make_client(server, api_key="wrong")
    with pytest.raises(EpicorAuthError) as exc:
        list(client.get_entity_set("Erp.BO.PartSvc", "Parts"))
    assert exc.value.status == 401
    assert client.stats.requests == 1 and client.stats.retries == 0


def test_bad_password_fails_fast(server):
    client = make_client(server, password="nope")
    with pytest.raises(EpicorAuthError):
        list(client.get_baq("TK-OnHand"))


def test_unknown_baq_is_not_retried(server):
    client = make_client(server)
    with pytest.raises(EpicorHTTPError) as exc:
        list(client.get_baq("TK-DoesNotExist"))
    assert exc.value.status == 404 and client.stats.requests == 1


def test_bad_filter_is_a_400(server):
    client = make_client(server)
    with pytest.raises(EpicorHTTPError) as exc:
        list(client.get_entity_set("Erp.BO.PartSvc", "Parts", filter="PartNum startswith 'X'"))
    assert exc.value.status == 400


def test_password_not_in_repr(server):
    client = make_client(server)
    assert server.config.password not in repr(client.config)
