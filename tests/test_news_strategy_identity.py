from unittest.mock import patch
import pytest
from ai.news_strategy_identity import (
    RESEARCH_NAME,OVERLAY_NAME,is_confirmation_research,is_reserved_news_name,event_strategy_catalog,
)
from backtest.custom_strategy import paper_strategy_registry
from backtest.strategies import STRATEGIES
from db.custom_strategy_store import validate_legacy_definitions, InvalidLegacyDefinitions, mutate_definition
from web.routes import backtest, custom_strategy, paper_routes
from paper import engine

@pytest.mark.parametrize("name",[RESEARCH_NAME,"inverse_"+RESEARCH_NAME,RESEARCH_NAME+"_INV",RESEARCH_NAME.upper()])
def test_research_identity_cannot_be_deployed_or_activated(name):
    assert is_confirmation_research(name)
    assert is_reserved_news_name(name)
    with patch("paper.engine.get_pool") as pool:
        with pytest.raises(ValueError,match="not an executable"):
            engine.set_paper_config("BTCUSDT","futures","15m",name,False)
        with pytest.raises(ValueError,match="cannot be activated"):
            engine.batch_update_paper_configs(name,"activate_all")
        pool.assert_not_called()
    assert not paper_routes._is_known_paper_strategy(name)

@pytest.mark.parametrize("name",[RESEARCH_NAME,OVERLAY_NAME,"inverse_"+RESEARCH_NAME,OVERLAY_NAME+"_inv"])
def test_reserved_names_cannot_shadow_event_driven_strategies(name):
    definition={"name":name,"longConditions":[{"indicator":"rsi","operator":"<","value":30}]}
    with pytest.raises(InvalidLegacyDefinitions):
        validate_legacy_definitions([definition])
    with pytest.raises(ValueError,match="Reserved"):
        mutate_definition(name,"create",definition=definition)
    with pytest.raises(custom_strategy.HTTPException) as exc:
        custom_strategy._validated_definition(None,name)
    assert exc.value.status_code==400
    with patch("db.custom_strategy_store.list_definitions",return_value=[definition]):
        registry=paper_strategy_registry({name:lambda *args:[]})
    assert name not in registry
    assert "inverse_"+name not in registry

def test_catalog_metadata_is_not_executable_registry():
    with patch.object(custom_strategy,"load_custom_strategies"):
        result=backtest.list_strategies()
    event={x["id"]:x for x in result["event_strategies"]}
    assert event=={x["id"]:x for x in event_strategy_catalog()}
    assert event[OVERLAY_NAME]["paperConfigSupported"] is True
    assert event[RESEARCH_NAME]["paperConfigSupported"] is False
    assert all(x["genericBacktest"] is False and x["genericPromotion"] is False
               and x["promotionEligible"] is False for x in event.values())
    assert not {RESEARCH_NAME,OVERLAY_NAME}.intersection(STRATEGIES)
    assert not {RESEARCH_NAME,OVERLAY_NAME}.intersection(x["id"] for x in result["strategies"])
    assert OVERLAY_NAME in engine.OVERLAY_STRATEGIES
