from crash_geocoder import __version__, config


def test_version():
    assert __version__


def test_config_constants():
    assert config.CRASHES_ID == "h9gi-nx95"
    assert config.CENTERLINE_ID == "inkn-q76z"
    assert config.SOCRATA_DOMAIN == "data.cityofnewyork.us"
    assert config.PAGE_SIZE == 50_000
    assert config.RAW_DIR == config.DATA_DIR / "raw"


def test_app_token_none_when_unset(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: False)
    monkeypatch.delenv("SOCRATA_APP_TOKEN", raising=False)
    assert config.get_app_token() is None
