from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from web.app import app,_role_allowed
from web.routes import wallet_routes as routes
from db.hyperliquid_monitor_selection import normalize_selection,SelectionConflict

W="0x"+"ab"*20
PATH="/api/wallets/hyperliquid/selection"
def actor(role):
    return {"id":1,"username":"researcher","role":role,"must_change_password":0,"is_active":1}

def test_selection_validation():
    assert normalize_selection([])==[]
    assert normalize_selection(["0x"+"AB"*20])==[W]
    for invalid in ([W,W],[W]*6,["bad"],"bad"):
        with pytest.raises(ValueError):
            normalize_selection(invalid)

def test_authenticated_selection_boundary():
    client=TestClient(app,raise_server_exceptions=False)
    assert client.get(PATH).status_code==401
    assert _role_allowed("GET",PATH,"viewer")
    assert not _role_allowed("PUT",PATH,"viewer")
    with patch("web.app.authenticate_request",return_value=actor("viewer")),patch.object(routes,"overview",return_value={"wallets":[]}) as read,patch.object(routes,"save_selection") as save:
        assert client.get(PATH).status_code==200
        assert client.put(PATH,json={"wallets":[W],"revision":0}).status_code==403
        save.assert_not_called()
        read.assert_called_once()

def test_explicit_test_selection_save_and_conflict():
    user=actor("trader")
    client=TestClient(app,raise_server_exceptions=False)
    with patch("web.app.authenticate_request",return_value=user),patch("web.auth.authenticate_request",return_value=user),patch.object(routes,"audit") as audit,patch.object(routes,"save_selection",return_value={"wallets":[W],"revision":1}) as save:
        result=client.put(PATH,json={"wallets":[W],"revision":0})
        assert result.status_code==200,result.text
        save.assert_called_once_with([W],0)
        audit.assert_called_once()
        save.side_effect=SelectionConflict("reload")
        assert client.put(PATH,json={"wallets":[W],"revision":0}).status_code==409
        save.side_effect=PermissionError()
        assert client.put(PATH,json={"wallets":[W],"revision":0}).status_code==403
        assert client.put(PATH,json={"wallets":[W],"revision":0,"telegram_enabled":True}).status_code==422

def test_dashboard_validates_before_reading():
    client=TestClient(app,raise_server_exceptions=False)
    with patch("web.app.authenticate_request",return_value=actor("viewer")),patch.object(routes,"dashboard",return_value={"execution_authorized":False}) as read:
        assert client.get("/api/wallets/hyperliquid/dashboard",params={"wallet":W,"days":7,"coin":"BTC"}).status_code==200
        assert read.call_args.args[:3]==(W,7,"BTC")
        assert client.get("/api/wallets/hyperliquid/dashboard",params={"wallet":W,"days":31}).status_code==422
        assert read.call_count==1
