from pathlib import Path

import torch

from libs.voicevloning.omnivoice import inference


class _FakeOmniVoice:
    sampling_rate = 24000

    def __init__(self):
        self.loaded_asr_model = None
        self.prompt_calls = []
        self.generate_calls = []
        self._asr_pipe = None

    def load_asr_model(self, model_name):
        self.loaded_asr_model = model_name
        self._asr_pipe = object()

    def create_voice_clone_prompt(self, **kwargs):
        self.prompt_calls.append(kwargs)
        return {"prompt": "voice"}

    def generate(self, **kwargs):
        self.generate_calls.append(kwargs)
        return [torch.zeros(1, 240)]


def test_zero_shot_can_auto_transcribe_reference_text(monkeypatch, tmp_path: Path):
    fake_model = _FakeOmniVoice()
    ref_audio = tmp_path / "ref.wav"
    output_path = tmp_path / "out.wav"
    ref_audio.write_bytes(b"fake wav")

    monkeypatch.setattr(inference, "get_omnivoice_instance", lambda: fake_model)
    monkeypatch.setenv("OMNIVOICE_ASR_MODEL", "local-whisper")

    inference.tts_v3_infer(
        ref_audio=str(ref_audio),
        text="它不是情感控制特别强的模型，Voice Design 也不是百分百稳定。",
        output_path=str(output_path),
        mode="zero_shot",
    )

    assert output_path.exists()
    assert fake_model.loaded_asr_model == "local-whisper"
    assert fake_model.prompt_calls[0]["ref_text"] is None
    assert fake_model.generate_calls[0]["language"] is None
    assert fake_model.generate_calls[0]["voice_clone_prompt"] == {"prompt": "voice"}
    assert "ref_audio" not in fake_model.generate_calls[0]
    assert "ref_text" not in fake_model.generate_calls[0]


def test_zero_shot_uses_explicit_reference_text_when_provided(monkeypatch, tmp_path: Path):
    fake_model = _FakeOmniVoice()
    ref_audio = tmp_path / "ref.wav"
    output_path = tmp_path / "out.wav"
    ref_audio.write_bytes(b"fake wav")

    monkeypatch.setattr(inference, "get_omnivoice_instance", lambda: fake_model)

    inference.tts_v3_infer(
        ref_audio=str(ref_audio),
        text="测试文本",
        output_path=str(output_path),
        prompt_text="参考文本",
        mode="zero_shot",
    )

    assert fake_model.loaded_asr_model is None
    assert fake_model.prompt_calls[0]["ref_text"] == "参考文本"


def test_zero_shot_can_force_supported_language(monkeypatch, tmp_path: Path):
    fake_model = _FakeOmniVoice()
    ref_audio = tmp_path / "ref.wav"
    output_path = tmp_path / "out.wav"
    ref_audio.write_bytes(b"fake wav")

    monkeypatch.setattr(inference, "get_omnivoice_instance", lambda: fake_model)

    inference.tts_v3_infer(
        ref_audio=str(ref_audio),
        text="This is an English test.",
        output_path=str(output_path),
        prompt_text="参考文本",
        mode="zero_shot",
        language="en",
    )

    assert output_path.exists()
    assert fake_model.generate_calls[0]["language"] == "English"
    assert fake_model.generate_calls[0]["instruct"] is None


def test_instruct_combines_design_attributes_with_chinese_dialect(monkeypatch, tmp_path: Path):
    fake_model = _FakeOmniVoice()
    output_path = tmp_path / "out.wav"

    monkeypatch.setattr(inference, "get_omnivoice_instance", lambda: fake_model)

    inference.tts_v3_infer(
        ref_audio="",
        text="测试文本",
        output_path=str(output_path),
        mode="instruct",
        instruct_text="female, young adult",
        dialect="四川话",
    )

    assert output_path.exists()
    assert fake_model.prompt_calls == []
    assert fake_model.generate_calls[0]["language"] == "zh"
    assert fake_model.generate_calls[0]["instruct"] == "female, young adult, 四川话"


def test_instruct_cantonese_keeps_design_attributes(monkeypatch, tmp_path: Path):
    fake_model = _FakeOmniVoice()
    output_path = tmp_path / "out.wav"

    monkeypatch.setattr(inference, "get_omnivoice_instance", lambda: fake_model)

    inference.tts_v3_infer(
        ref_audio="",
        text="今日我哋试下本地声音设计。",
        output_path=str(output_path),
        mode="instruct",
        instruct_text="female",
        dialect="粤语",
    )

    assert output_path.exists()
    assert fake_model.generate_calls[0]["language"] == "yue"
    assert fake_model.generate_calls[0]["instruct"] == "female"


def test_instruct_cantonese_drops_legacy_dialect_instruct(monkeypatch, tmp_path: Path):
    fake_model = _FakeOmniVoice()
    output_path = tmp_path / "out.wav"

    monkeypatch.setattr(inference, "get_omnivoice_instance", lambda: fake_model)

    inference.tts_v3_infer(
        ref_audio="",
        text="今日我哋试下粤语。",
        output_path=str(output_path),
        mode="instruct",
        instruct_text="粤语",
        dialect="粤语",
    )

    assert output_path.exists()
    assert fake_model.generate_calls[0]["language"] == "yue"
    assert fake_model.generate_calls[0]["instruct"] is None
