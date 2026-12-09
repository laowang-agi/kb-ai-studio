import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

from app.services.digital_human_service import DigitalHumanService


def test_prepare_uploads_keeps_25fps_source_without_transcode():
    with tempfile.TemporaryDirectory() as tmpdir:
        temp_path = Path(tmpdir)
        db_path = temp_path / "app.db"
        storage_dir = temp_path / "digital_humans"
        source = temp_path / "avatar.mov"
        source.write_bytes(b"video")

        with patch.dict("os.environ", {"APP_DB_PATH": str(db_path)}, clear=False):
            svc = DigitalHumanService(storage_dir=storage_dir)
            with patch("app.services.digital_human_service.get_video_info", return_value=(25.0, "1280x720", "00:00:01", 25)), \
                 patch.object(svc, "_generate_thumbnail"), \
                 patch.object(svc, "_extract_metadata", return_value={"duration": 1.0, "resolution": "1280x720", "fps": 25.0, "file_size": 5}), \
                 patch("app.services.digital_human_service.subprocess.run") as mock_run:
                success, _, items = svc.prepare_uploads([str(source)], "default_user", ["avatar.mov"])

            assert success is True
            assert len(items) == 1
            assert items[0]["video_path"].endswith(".mov")
            mock_run.assert_not_called()

            conn = sqlite3.connect(db_path)
            try:
                row = conn.execute(
                    "SELECT original_name, suggested_name, video_path FROM digital_human_temp_uploads"
                ).fetchone()
            finally:
                conn.close()
        assert row is not None
        assert row[0] == "avatar.mov"
        assert row[1] == "avatar"
        assert row[2].endswith(".mov")


def test_prepare_uploads_transcodes_non_25fps_source():
    with tempfile.TemporaryDirectory() as tmpdir:
        temp_path = Path(tmpdir)
        db_path = temp_path / "app.db"
        storage_dir = temp_path / "digital_humans"
        source = temp_path / "avatar.mov"
        source.write_bytes(b"video")

        def fake_ffmpeg(cmd, check, capture_output, text, encoding, errors):
            output_path = Path(cmd[-1])
            output_path.write_bytes(b"normalized")

        with patch.dict("os.environ", {"APP_DB_PATH": str(db_path)}, clear=False):
            svc = DigitalHumanService(storage_dir=storage_dir)
            with patch("app.services.digital_human_service.get_video_info", side_effect=[(30.0, "1280x720", "00:00:01", 30)]), \
                 patch("app.services.digital_human_service.get_ffmpeg_path", return_value="ffmpeg"), \
                 patch("app.services.digital_human_service.subprocess.run", side_effect=fake_ffmpeg) as mock_run, \
                 patch.object(svc, "_generate_thumbnail"), \
                 patch.object(svc, "_extract_metadata", return_value={"duration": 1.0, "resolution": "1280x720", "fps": 25.0, "file_size": 10}):
                success, _, items = svc.prepare_uploads([str(source)], "default_user", ["avatar.mov"])

            assert success is True
            assert len(items) == 1
            assert items[0]["video_path"].endswith(".mp4")
            assert mock_run.call_count == 1
            ffmpeg_cmd = mock_run.call_args.args[0]
            assert "-r" in ffmpeg_cmd
            assert "25" in ffmpeg_cmd
            assert "-ar" in ffmpeg_cmd
            assert "16000" in ffmpeg_cmd

            conn = sqlite3.connect(db_path)
            try:
                row = conn.execute(
                    "SELECT video_path FROM digital_human_temp_uploads"
                ).fetchone()
            finally:
                conn.close()
        assert row is not None
        assert row[0].endswith(".mp4")


def test_commit_uploads_persists_entry_to_database():
    with tempfile.TemporaryDirectory() as tmpdir:
        temp_path = Path(tmpdir)
        db_path = temp_path / "app.db"
        storage_dir = temp_path / "digital_humans"
        source = temp_path / "avatar.mov"
        source.write_bytes(b"video")

        with patch.dict("os.environ", {"APP_DB_PATH": str(db_path)}, clear=False):
            svc = DigitalHumanService(storage_dir=storage_dir)
            with patch("app.services.digital_human_service.get_video_info", return_value=(25.0, "1280x720", "00:00:01", 25)), \
                 patch.object(svc, "_generate_thumbnail", side_effect=lambda _video, thumb: thumb.write_bytes(b"thumb")), \
                 patch.object(svc, "_extract_metadata", return_value={"duration": 1.0, "resolution": "1280x720", "fps": 25.0, "file_size": 5}):
                success, _, items = svc.prepare_uploads([str(source)], "default_user", ["avatar.mov"])

            assert success is True
            temp_id = items[0]["temp_id"]

            committed, _, created = svc.commit_uploads(
                [{"temp_id": temp_id, "name": "Avatar One", "description": "desc", "tags": ["demo"]}],
                "default_user",
            )
            assert committed is True
            assert len(created) == 1
            entry_id = created[0]["id"]

            conn = sqlite3.connect(db_path)
            try:
                entry_row = conn.execute(
                    "SELECT name, description, tags_json, video_path, thumbnail_path FROM digital_human_entries WHERE id = ?",
                    (entry_id,),
                ).fetchone()
                temp_row = conn.execute(
                    "SELECT temp_id FROM digital_human_temp_uploads WHERE temp_id = ?",
                    (temp_id,),
                ).fetchone()
            finally:
                conn.close()

        assert entry_row is not None
        assert entry_row[0] == "Avatar One"
        assert entry_row[1] == "desc"
        assert entry_row[2] == '["demo"]'
        assert Path(tmpdir, "digital_humans", entry_row[3]).exists()
        assert Path(tmpdir, "digital_humans", entry_row[4]).exists()
        assert temp_row is None


def test_clear_all_digital_humans_removes_db_rows_and_files():
    with tempfile.TemporaryDirectory() as tmpdir:
        temp_path = Path(tmpdir)
        db_path = temp_path / "app.db"
        storage_dir = temp_path / "digital_humans"

        with patch.dict("os.environ", {"APP_DB_PATH": str(db_path)}, clear=False):
            svc = DigitalHumanService(storage_dir=storage_dir)
            user_dir = storage_dir / "default_user"
            asset_dir = user_dir / "avatar-1"
            asset_dir.mkdir(parents=True, exist_ok=True)
            (asset_dir / "video.mp4").write_bytes(b"video")
            (asset_dir / "thumbnail.jpg").write_bytes(b"thumb")

            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    """
                    INSERT INTO digital_human_entries (
                        id, user_id, name, description, tags_json, status,
                        original_filename, video_path, thumbnail_path,
                        duration, resolution, fps, file_size, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "avatar-1",
                        "default_user",
                        "Avatar One",
                        "",
                        "[]",
                        "ready",
                        "avatar.mp4",
                        "default_user/avatar-1/video.mp4",
                        "default_user/avatar-1/thumbnail.jpg",
                        1.0,
                        "720x1280",
                        25.0,
                        5,
                        "2026-01-01T00:00:00",
                        "2026-01-01T00:00:00",
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            success, _, count = svc.clear_all_digital_humans("default_user")

            assert success is True
            assert count == 1
            assert not asset_dir.exists()
            assert user_dir.exists()

            conn = sqlite3.connect(db_path)
            try:
                row = conn.execute("SELECT COUNT(1) FROM digital_human_entries").fetchone()
            finally:
                conn.close()
            assert row is not None
            assert row[0] == 0
