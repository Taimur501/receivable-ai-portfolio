"""Offline simulations. Never read real sign-in files or call Google."""

import json
from unittest.mock import Mock, patch

import pytest
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from gspread.exceptions import APIError
from requests.exceptions import Timeout

from scripts import check_sheets as sheets
from scripts import sheet_access as access
from scripts.generate_synthetic_data import SCHEMA
from scripts.sheet_access import SourceError


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("Offline tests must not use HTTP")

    monkeypatch.setattr("requests.sessions.Session.request", blocked)


def test_read_only_and_normalization(client):
    batches = client.values_batch_get.return_value["valueRanges"]
    for row in batches[0]["values"]:
        row[0], row[1] = row[1], row[0]
    rows = batches[1]["values"]
    rows[1], rows[2] = rows[2], rows[1]
    rows[1][2] = (
        sheets.date.fromisoformat(rows[1][2]) - sheets.date(1899, 12, 30)
    ).days
    rows[1][-1] = float(rows[1][-1])
    batches[-1]["values"][1][6] = False
    for row in batches[4]["values"][1:]:
        if not row[-1]:
            del row[-2:]
    snapshot = sheets.Snapshot()
    assert sum(map(len, snapshot.refresh(client, "demo").values())) == 4449
    client.values_batch_get.assert_called_once_with(
        "demo",
        [f"'{name}'" for name in SCHEMA],
        params={
            "valueRenderOption": "UNFORMATTED_VALUE",
            "dateTimeRenderOption": "SERIAL_NUMBER",
        },
    )
    assert len(client.mock_calls) == 2


@pytest.mark.parametrize(
    "failure",
    [
        "partial",
        "empty",
        "duplicate",
        "header",
        "extra",
        "tab",
        "id",
        "wrong customer",
        "missing row",
        "cent",
        "bad range",
        "invalid reply",
    ],
)
def test_failed_refresh_retains_snapshot(client, failure):
    snap = sheets.Snapshot()
    before = snap.refresh(client, "demo")
    timestamp = snap.updated
    batches = client.values_batch_get.return_value["valueRanges"]
    rows = batches[1]["values"]
    if failure == "partial":
        batches.pop()
    elif failure == "empty":
        rows.clear()
    elif failure == "duplicate":
        rows.append(rows[1])
    elif failure == "header":
        rows[0][0] = rows[0][1]
    elif failure == "extra":
        rows[0].append("extra")
    elif failure == "tab":
        client.fetch_sheet_metadata.return_value["sheets"].pop()
    elif failure == "id":
        client.values_batch_get.return_value["spreadsheetId"] = "wrong"
    elif failure == "wrong customer":
        rows[1][1] = "private marker"
    elif failure == "missing row":
        rows.pop()
    elif failure == "cent":
        rows[1][-1] = str(float(rows[1][-1]) + 0.01)
    elif failure == "bad range":
        batches[0]["range"] = "Other!A1"
    else:
        client.values_batch_get.return_value = {}
    with pytest.raises(SourceError, match="Retaining") as error:
        snap.refresh(client, "demo")
    assert snap.tables is before and snap.updated == timestamp and snap.warning
    assert "private marker" not in str(error.value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("Payment_Date", "2026-02-29"),
        ("Customer_Since", 1.5),
        ("Tax_Amount", "0.001"),
        ("Credit_Limit", "NaN"),
        ("Approval_Required", "yes"),
        ("Reminder_Level", 1.5),
        ("Currency", "USD"),
        ("Invoice_ID", 12),
    ],
)
def test_bad_value(field, value):
    with pytest.raises((ValueError, TypeError)):
        sheets.normalize(field, value)


def api_error(code):
    response = Mock(status_code=code, headers={})
    response.json.return_value = {
        "error": {"code": code, "message": "private marker", "status": "failed"}
    }
    return APIError(response)


@pytest.mark.parametrize(
    "failure",
    [api_error(401), api_error(403), api_error(404), RefreshError("private marker")],
)
def test_no_retry_or_leak(client, failure):
    client.fetch_sheet_metadata.side_effect = failure
    with pytest.raises(SourceError, match="No live snapshot") as exc:
        sheets.Snapshot().refresh(client, "demo")
    assert "private marker" not in str(exc.value)
    client.fetch_sheet_metadata.assert_called_once()
    client.values_batch_get.assert_not_called()


def test_retry_limit_and_recovery():
    with patch.object(sheets.time, "sleep") as pause:
        op = Mock(side_effect=[api_error(429), Timeout(), "ok"])
        assert sheets.request(op) == "ok"
        assert pause.call_count == 2
        op = Mock(side_effect=api_error(503))
        with pytest.raises(SourceError):
            sheets.request(op)
        assert op.call_count == 3


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.delenv("RECEIVABLE_AI_SHEET_ID", raising=False)
    tmp_path.chmod(0o700)
    for name, value in [
        (
            "client.json",
            json.dumps(
                {
                    "installed": {
                        "client_id": "test",
                        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token",
                    }
                }
            ),
        ),
        ("sheet_id", "demo"),
    ]:
        p = tmp_path / name
        p.write_text(value)
        p.chmod(0o600)
    return tmp_path


def test_authorization_and_reuse(config):
    scopes = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
    with patch.object(access.InstalledAppFlow, "from_client_config") as flow:
        with pytest.raises(SourceError, match="consent needed"):
            access.connect(config)
        flow.assert_not_called()
        flow.return_value.run_local_server.return_value = Credentials(
            "dummy",
            refresh_token="fake",
            client_id="test",
            client_secret="dummy",
            token_uri="https://oauth2.googleapis.com/token",
            scopes=scopes,
        )
        api, key = access.connect(config, authorize=True)
        assert key == "demo" and flow.call_args.args[1] == scopes
        assert api.timeout == (5, 30)
        token = config / "token.json"
        assert token.stat().st_mode & 0o077 == 0
        with patch.object(Credentials, "refresh") as renew:
            assert access.connect(config)[1] == "demo"
            renew.assert_called_once()
        with patch.object(
            Credentials, "refresh", side_effect=RefreshError("sensitive")
        ):
            with pytest.raises(SourceError, match="sign-in failed") as err:
                access.connect(config)
            assert "sensitive" not in str(err.value)
        flow.assert_called_once()
        data = json.loads(token.read_text())
        data["scopes"].append("write")
        token.write_text(json.dumps(data))
        with pytest.raises(SourceError, match="permissions"):
            access.connect(config)


def test_refuse_exposed_config(config):
    (config / "client.json").chmod(0o644)
    with pytest.raises(SourceError, match="Restrict"):
        access.connect(config)


def test_real_gspread_transport_uses_only_two_gets(client):
    api = access.HTTPClient(Credentials("dummy", scopes=access.SCOPES))
    replies = []
    for payload in (
        client.fetch_sheet_metadata.return_value,
        client.values_batch_get.return_value,
    ):
        reply = Mock(ok=True)
        reply.json.return_value = payload
        replies.append(reply)
    with patch.object(api.session, "request", side_effect=replies) as send:
        sheets.Snapshot().refresh(api, "demo")
        assert send.call_count == 2
        for call, suffix in zip(
            send.call_args_list, ("", "/values:batchGet"), strict=True
        ):
            assert call.kwargs["method"].lower() == "get"
            assert (
                call.kwargs["url"]
                == "https://sheets.googleapis.com/v4/spreadsheets/demo" + suffix
            )
