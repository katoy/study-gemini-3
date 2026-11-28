from __future__ import annotations

from datetime import datetime
from pathlib import Path

from keyring.errors import KeyringError

from aircheck.core import config as config_mod
from aircheck.core.config import AppSettings, ConfigStore, _detect_binary, default_config_dir
from aircheck.core.filename import build_recording_path, sanitize_filename
from aircheck.core.models import (
    OnDemandSeries,
    OutputFormat,
    PlayerBackend,
    Program,
    ServiceType,
    Station,
)


def test_sanitize_filename():
    assert sanitize_filename('番組: "テスト"/2026?*') == "番組_ _テスト_2026_"
    assert sanitize_filename("   ...  ") == "untitled"
    assert len(sanitize_filename("a" * 200, max_length=50)) == 50


def test_build_recording_path_collision(tmp_path: Path):
    ts = datetime(2026, 11, 28, 12, 30, 0)
    p1 = build_recording_path(tmp_path, "TBSラジオ", "テスト番組", "m4a", timestamp=ts)
    assert p1.name == "[TBSラジオ]_20261128123000_テスト番組.m4a"
    p1.write_text("dummy", encoding="utf-8")

    p2 = build_recording_path(tmp_path, "TBSラジオ", "テスト番組", "m4a", timestamp=ts)
    assert p2.name == "[TBSラジオ]_20261128123000_テスト番組_1.m4a"

    p_tf = build_recording_path(tmp_path, "TBSラジオ", "過去回", "mp3", timestamp=ts, is_timefree=True)
    assert p_tf.name == "[TBSラジオ]_20261128123000_過去回(TimeFree).mp3"


def test_config_store_settings_and_favorites(tmp_path: Path):
    store = ConfigStore(config_dir=tmp_path)
    default_settings = store.load_settings()
    assert default_settings.format_enum == OutputFormat.M4A
    assert default_settings.player_enum == PlayerBackend.AUTO

    custom = AppSettings(
        save_dir=str(tmp_path / "recs"),
        output_format=OutputFormat.MP3.value,
        player_backend=PlayerBackend.VLC.value,
        radiko_email="user@example.com",
    )
    store.save_settings(custom)
    loaded = store.load_settings()
    assert loaded.save_dir == str(tmp_path / "recs")
    assert loaded.format_enum == OutputFormat.MP3
    assert loaded.player_enum == PlayerBackend.VLC
    assert loaded.radiko_email == "user@example.com"

    station = Station(
        station_id="TBS",
        name="TBSラジオ",
        service=ServiceType.RADIKO,
        area_id="JP13",
        timefree=True,
    )
    assert store.is_favorite(station) is False
    assert store.toggle_favorite(station) is True
    assert store.is_favorite(station) is True
    assert len(store.load_favorites()) == 1
    assert store.toggle_favorite(station) is False
    assert store.load_favorites() == []


def test_config_edge_cases_and_keyring(tmp_path: Path, monkeypatch):
    # default_config_dir env override, macOS path, and fallback path
    monkeypatch.setenv("AIRCHECK_CONFIG_DIR", str(tmp_path / "env_cfg"))
    assert default_config_dir() == tmp_path / "env_cfg"
    monkeypatch.delenv("AIRCHECK_CONFIG_DIR")

    fake_home_mac = tmp_path / "home_mac"
    (fake_home_mac / "Library" / "Application Support").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home_mac))
    assert default_config_dir() == fake_home_mac / "Library" / "Application Support" / "AirCheck"

    fake_home = tmp_path / "home_no_lib"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert default_config_dir() == fake_home / ".config" / "aircheck"

    # _detect_binary fallback and missing
    monkeypatch.setattr(config_mod.shutil, "which", lambda _name: None)
    fb = tmp_path / "fake_bin"
    fb.write_text("", encoding="utf-8")
    assert _detect_binary("nope", [str(fb)]) == str(fb)
    assert _detect_binary("nope", [str(tmp_path / "missing")]) == "nope"

    # AppSettings invalid enum values & save_path
    bad = AppSettings(save_dir=str(tmp_path), output_format="wav", player_backend="unknown")
    assert bad.save_path == tmp_path
    assert bad.format_enum == OutputFormat.M4A
    assert bad.player_enum == PlayerBackend.AUTO

    # Corrupted settings & favorites JSON
    store = ConfigStore(config_dir=tmp_path / "corrupt")
    store.ensure_dir()
    store.settings_file.write_text("{bad json", encoding="utf-8")
    assert isinstance(store.load_settings(), AppSettings)
    store.favorites_file.write_text("{bad json", encoding="utf-8")
    assert store.load_favorites() == []

    # Keyring success, clear, empty email, and error branches
    mem_kr: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(config_mod.keyring, "get_password", lambda s, u: mem_kr.get((s, u)))
    monkeypatch.setattr(config_mod.keyring, "set_password", lambda s, u, p: mem_kr.__setitem__((s, u), p))
    monkeypatch.setattr(config_mod.keyring, "delete_password", lambda s, u: mem_kr.pop((s, u), None))

    assert store.get_radiko_password("") == ""
    assert store.set_radiko_password("", "pw") is False
    store.delete_radiko_password("")
    assert store.set_radiko_password("a@b.c", "secret") is True
    assert store.get_radiko_password("a@b.c") == "secret"
    assert store.set_radiko_password("a@b.c", "") is True
    assert store.get_radiko_password("a@b.c") == ""

    def _boom(*_args, **_kwargs):
        raise KeyringError("boom")

    monkeypatch.setattr(config_mod.keyring, "get_password", _boom)
    monkeypatch.setattr(config_mod.keyring, "set_password", _boom)
    monkeypatch.setattr(config_mod.keyring, "delete_password", _boom)
    assert store.get_radiko_password("a@b.c") == ""
    assert store.set_radiko_password("a@b.c", "pw") is False
    store.delete_radiko_password("a@b.c")

    # Model properties: Program.time_range_str and OnDemandSeries.display_title without corner
    prog = Program(
        station_id="TBS",
        station_name="TBS",
        service=ServiceType.RADIKO,
        title="T",
        start_time=datetime(2026, 11, 28, 8, 0),
        end_time=datetime(2026, 11, 28, 9, 0),
    )
    assert prog.time_range_str == "08:00 - 09:00"
    assert OnDemandSeries(site_id="1", corner_site_id="", title="番組X").display_title == "番組X"
