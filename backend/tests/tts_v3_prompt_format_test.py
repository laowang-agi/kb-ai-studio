from pathlib import Path
import sys
import types

import torch

from libs.voicevloning.cosyvoice3 import inference_v3


SYNTH_TEXT = "\u6211\u7684\u4e16\u754c\u662f\u5c5e\u4e8e\u6211\u7684\uff0c\u4f60\u7684\u4e16\u754c\u662f\u5c5e\u4e8e\u6211\u7684"
PROMPT_TEXT = "\u4e3b\u64ad\u8bf4\u8054\u64ad\uff0c\u4eca\u5929\u6211\u6765\u8bf4\uff0c\u4eca\u5929\u65b0\u95fb\u8054\u64ad\u3002"
INSTRUCT_TEXT = "\u8bf7\u7528\u5e7f\u4e1c\u8bdd\u8868\u8fbe\u3002"


class _FakeCosyVoice3:
    sample_rate = 24000

    def __init__(self):
        self.calls = []

    def inference_zero_shot(self, **kwargs):
        self.calls.append(("zero_shot", kwargs))
        yield {"tts_speech": torch.zeros(1, 240)}

    def inference_cross_lingual(self, **kwargs):
        self.calls.append(("cross_lingual", kwargs))
        yield {"tts_speech": torch.zeros(1, 240)}

    def inference_instruct2(self, **kwargs):
        self.calls.append(("instruct", kwargs))
        yield {"tts_speech": torch.zeros(1, 240)}


def _run_infer(monkeypatch, tmp_path: Path, *, mode: str, prompt_text: str = "", instruct_text: str = ""):
    fake_model = _FakeCosyVoice3()
    ref_audio = tmp_path / "ref.wav"
    output_path = tmp_path / "out.wav"
    ref_audio.write_bytes(b"fake wav")

    monkeypatch.setattr(inference_v3, "get_tts_v3_instance", lambda: fake_model)
    monkeypatch.setitem(
        sys.modules,
        "torchaudio",
        types.SimpleNamespace(save=lambda *args, **kwargs: output_path.write_bytes(b"out")),
    )

    inference_v3.tts_v3_infer(
        ref_audio=str(ref_audio),
        text=SYNTH_TEXT,
        output_path=str(output_path),
        prompt_text=prompt_text,
        mode=mode,
        instruct_text=instruct_text,
    )
    assert output_path.exists()
    return fake_model.calls[0]


def test_zero_shot_keeps_synthesis_text_clean(monkeypatch, tmp_path: Path):
    mode, kwargs = _run_infer(monkeypatch, tmp_path, mode="zero_shot", prompt_text=PROMPT_TEXT)

    assert mode == "zero_shot"
    assert kwargs["tts_text"] == SYNTH_TEXT
    assert kwargs["prompt_text"].startswith("You are a helpful assistant.<|endofprompt|>")
    assert kwargs["prompt_text"].endswith(PROMPT_TEXT)


def test_instruct_keeps_synthesis_text_clean(monkeypatch, tmp_path: Path):
    mode, kwargs = _run_infer(monkeypatch, tmp_path, mode="instruct", instruct_text=INSTRUCT_TEXT)

    assert mode == "instruct"
    assert kwargs["tts_text"] == SYNTH_TEXT
    assert kwargs["instruct_text"] == f"You are a helpful assistant. {INSTRUCT_TEXT}<|endofprompt|>"


def test_cross_lingual_adds_required_prompt_marker(monkeypatch, tmp_path: Path):
    mode, kwargs = _run_infer(monkeypatch, tmp_path, mode="cross_lingual")

    assert mode == "cross_lingual"
    assert kwargs["tts_text"] == f"You are a helpful assistant.<|endofprompt|>{SYNTH_TEXT}"
