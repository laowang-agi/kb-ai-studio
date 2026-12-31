from pathlib import Path

import pytest

from app.api.routers import emotion_reference, voice_library


@pytest.mark.parametrize(
    "module,handler",
    [
        (voice_library, voice_library._run_process_voice_reference_audio_task),
        (emotion_reference, emotion_reference._run_process_emotion_reference_audio_task),
    ],
)
def test_reference_upload_is_deleted_when_sensitive_consent_recheck_fails(
    monkeypatch,
    tmp_path: Path,
    module,
    handler,
) -> None:
    saved_path = tmp_path / "phone.amr"
    saved_path.write_bytes(b"saved-upload")

    def reject(_user_id):
        raise RuntimeError("consent revoked")

    monkeypatch.setattr(module, "require_sensitive_consent_for_user", reject)

    with pytest.raises(RuntimeError, match="consent revoked"):
        handler(str(saved_path), "phone.amr", user_id="user-a")

    assert not saved_path.exists()
