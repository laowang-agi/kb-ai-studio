from pathlib import Path

from libs.voicevloning.omnivoice import inference


def test_omnivoice_prefers_project_local_model(monkeypatch, tmp_path: Path):
    local_model = tmp_path / "models" / "k2-fsa" / "OmniVoice"
    local_model.mkdir(parents=True)

    monkeypatch.delenv("OMNIVOICE_MODEL", raising=False)
    monkeypatch.setattr(inference, "_backend_dir", lambda: tmp_path)

    assert inference._model_name_or_path() == str(local_model)


def test_omnivoice_asr_prefers_project_local_whisper(monkeypatch, tmp_path: Path):
    (tmp_path / "models" / "k2-fsa" / "OmniVoice").mkdir(parents=True)
    local_whisper = tmp_path / "models" / "openai" / "whisper-large-v3-turbo"
    local_whisper.mkdir(parents=True)

    monkeypatch.delenv("OMNIVOICE_MODEL", raising=False)
    monkeypatch.delenv("OMNIVOICE_ASR_MODEL", raising=False)
    monkeypatch.setattr(inference, "_backend_dir", lambda: tmp_path)

    assert inference._asr_model_name() == str(local_whisper)


def test_omnivoice_model_env_override_wins(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(inference, "_backend_dir", lambda: tmp_path)
    monkeypatch.setenv("OMNIVOICE_MODEL", "custom/OmniVoice")

    assert inference._model_name_or_path() == "custom/OmniVoice"
