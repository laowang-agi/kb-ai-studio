import sqlite3
from pathlib import Path

from app.services.bgm_service import BgmService


def test_save_bgm_stores_relative_audio_path(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    source = tmp_path / "music.mp3"
    source.write_bytes(b"fake audio")

    service = BgmService()
    result = service.save_bgm(str(source), name="Music")

    assert result["success"] is True
    with sqlite3.connect(db_path) as conn:
        stored_path = conn.execute("SELECT audio_path FROM bgm_library_entries").fetchone()[0]

    assert stored_path.startswith("bgm/")
    assert not Path(stored_path).is_absolute()
    assert Path(service.get_audio_path(result["item"]["id"])).exists()


def test_absolute_audio_path_is_normalized_to_packaged_bgm_file(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    first_service = BgmService()
    packaged_audio = data_dir / "bgm" / "seed.mp3"
    packaged_audio.write_bytes(b"fake audio")

    legacy_path = str(tmp_path / "old-machine" / "seed.mp3")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO bgm_library_entries (
                id, user_id, name, description, audio_path, source_audio_filename, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("seed", "default_user", "Seed", "", legacy_path, "seed.mp3", "2026-01-01 00:00", "2026-01-01 00:00"),
        )
        conn.commit()

    service = BgmService()

    with sqlite3.connect(db_path) as conn:
        stored_path = conn.execute("SELECT audio_path FROM bgm_library_entries WHERE id = 'seed'").fetchone()[0]

    assert stored_path == "bgm/seed.mp3"
    assert Path(service.get_audio_path("seed")).resolve() == packaged_audio.resolve()
