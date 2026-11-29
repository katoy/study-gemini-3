from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aircheck.services import gdrive as gdrive_mod
from aircheck.services.gdrive import GDriveError, GoogleDriveClient, resolve_rclone_path


def test_resolve_rclone_path(tmp_path: Path, monkeypatch):
    fake_bin = tmp_path / "rclone"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    assert resolve_rclone_path(str(fake_bin)) == str(fake_bin)

    monkeypatch.setattr(gdrive_mod.shutil, "which", lambda _n: str(fake_bin))
    assert resolve_rclone_path("") == str(fake_bin)

    monkeypatch.setattr(gdrive_mod.shutil, "which", lambda _n: None)
    monkeypatch.setattr(Path, "is_file", lambda self: False)
    assert resolve_rclone_path("") is None


def test_gdrive_client_connect_disconnect_and_upload(tmp_path: Path, monkeypatch):
    conf = tmp_path / "rclone.conf"
    fake_bin = tmp_path / "rclone"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    client = GoogleDriveClient(config_path=conf, rclone_path=str(fake_bin))
    assert client.is_connected() is False

    # rclone missing
    monkeypatch.setattr(gdrive_mod, "resolve_rclone_path", lambda _p="": None)
    with pytest.raises(GDriveError, match="brew install rclone"):
        client.connect()

    monkeypatch.setattr(gdrive_mod, "resolve_rclone_path", lambda _p="": str(fake_bin))

    # connect success -> writes config and chmod 0600
    def _fake_run_connect_ok(cmd, **kwargs):
        assert "config" in cmd and "create" in cmd and "scope=drive.file" in cmd
        conf.write_text("[aircheck_gdrive]\ntype = drive\ntoken = {\"access_token\":\"x\"}\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(gdrive_mod.subprocess, "run", _fake_run_connect_ok)
    client.connect()
    assert client.is_connected() is True
    assert (conf.stat().st_mode & 0o777) == 0o600

    # is_connected OSError branch
    monkeypatch.setattr(Path, "read_text", lambda self, **kw: (_ for _ in ()).throw(OSError("denied")))
    assert client.is_connected() is False
    monkeypatch.undo()
    monkeypatch.setattr(gdrive_mod, "resolve_rclone_path", lambda _p="": str(fake_bin))

    # connect failure / timeout / OSError
    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="auth failed"),
    )
    with pytest.raises(GDriveError, match="auth failed"):
        client.connect()

    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 1.0)),
    )
    with pytest.raises(GDriveError, match="タイムアウト"):
        client.connect()

    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: (_ for _ in ()).throw(OSError("exec err")),
    )
    with pytest.raises(GDriveError, match="起動に失敗"):
        client.connect()

    # upload missing file
    with pytest.raises(GDriveError, match="見つかりません"):
        client.upload_file(tmp_path / "missing.m4a")

    # upload success
    audio = tmp_path / "show.m4a"
    audio.write_bytes(b"m4a-bytes")

    def _fake_run_upload_ok(cmd, **kwargs):
        assert "copyto" in cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(gdrive_mod.subprocess, "run", _fake_run_upload_ok)
    dest = client.upload_file(audio, folder_name="/MyRadio/")
    assert dest == "aircheck_gdrive:MyRadio/show.m4a"
    dest_sub = client.upload_file(audio, folder_name="/MyRadio/", subfolder="TBSラジオ")
    assert dest_sub == "aircheck_gdrive:MyRadio/TBSラジオ/show.m4a"

    # upload error / timeout / OSError
    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="quota"),
    )
    with pytest.raises(GDriveError, match="quota"):
        client.upload_file(audio)

    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 1.0)),
    )
    with pytest.raises(GDriveError, match="タイムアウト"):
        client.upload_file(audio)

    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: (_ for _ in ()).throw(OSError("boom")),
    )
    with pytest.raises(GDriveError, match="実行に失敗"):
        client.upload_file(audio)

    # disconnect -> upload & list_recordings fail as not connected
    client.disconnect()
    assert client.is_connected() is False
    with pytest.raises(GDriveError, match="接続されていません"):
        client.upload_file(audio)
    with pytest.raises(GDriveError, match="接続されていません"):
        client.list_recordings()

    # list_recordings & update_catalog tests
    conf.write_text('[aircheck_gdrive]\ntype = drive\ntoken = {"access_token":"x"}\n', encoding="utf-8")
    lsjson_out = (
        '[{"Path":"TBSラジオ/[TBSラジオ]番組_20261129060000.m4a","Size":2048,"ModTime":"2026-11-29T06:00:00Z"},'
        '{"Path":"AirCheck_録音一覧.xlsm","Size":5000,"ModTime":""},'
        '{"Path":"NHK/[NHK]体操_20261128050000.mp3","Size":1024,"ModTime":"invalid"},'
        '{"Path":"J-WAVE/plain.m4a","Size":512,"ModTime":""},'
        '"not-a-dict"]'
    )
    uploaded_cmds: list[list[str]] = []
    cat_cmds: list[list[str]] = []
    # 15分0秒 (900秒) の最小 MP4 バイナリ
    import struct

    mvhd_payload = struct.pack(">B3sIIII", 0, b"\x00\x00\x00", 0, 0, 1000, 900 * 1000)
    mvhd_box = struct.pack(">I4s", 8 + len(mvhd_payload), b"mvhd") + mvhd_payload
    moov_box = struct.pack(">I4s", 8 + len(mvhd_box), b"moov") + mvhd_box
    sample_mp4 = struct.pack(">I4s4sI", 16, b"ftyp", b"M4A ", 0) + moov_box

    def _fake_catalog_run(cmd, **kwargs):
        if "lsjson" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=lsjson_out, stderr="")
        if "cat" in cmd:
            cat_cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=sample_mp4, stderr=b"")
        uploaded_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(gdrive_mod.subprocess, "run", _fake_catalog_run)
    dest_cat = client.update_catalog(folder_name="AirCheck")
    assert dest_cat == "aircheck_gdrive:AirCheck/AirCheck_録音一覧.xlsx"
    # .m4a ファイルについて rclone cat で再生時間を取得していること
    assert len(cat_cmds) == 2
    assert "--count" in cat_cmds[0]
    # 1 回目は --drive-import-formats xlsx で Google スプレッドシートとしてアップロード
    assert len(uploaded_cmds) == 2
    sheet_cmd, gas_cmd = uploaded_cmds
    assert "--drive-import-formats" in sheet_cmd
    idx = sheet_cmd.index("--drive-import-formats")
    assert sheet_cmd[idx + 1] == "xlsx"
    assert sheet_cmd[-1] == dest_cat
    # 2 回目は Google スプレッドシート用 Apps Script (.gs) を同梱アップロード
    assert gas_cmd[-1] == "aircheck_gdrive:AirCheck/AirCheck_録音一覧_GAS.gs"
    assert "--drive-import-formats" not in gas_cmd

    # list_recordings(probe_durations=True) で再生時間が取得されること
    probed = client.list_recordings(folder_name="AirCheck", probe_durations=True)
    m4a_entries = [e for e in probed if e.ext == "M4A"]
    assert all(e.duration_sec == 900.0 for e in m4a_entries)

    # list_recordings error branches (exit 1, bad JSON, OSError)
    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ls err"),
    )
    with pytest.raises(GDriveError, match="ls err"):
        client.list_recordings()

    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="{bad", stderr=""),
    )
    with pytest.raises(GDriveError, match="JSON"):
        client.list_recordings()

    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: (_ for _ in ()).throw(OSError("io")),
    )
    with pytest.raises(GDriveError, match="一覧取得に失敗"):
        client.list_recordings()
