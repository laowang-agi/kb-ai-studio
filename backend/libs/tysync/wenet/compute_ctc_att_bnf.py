import os, time, argparse, torch
from pathlib import Path
import yaml, numpy as np
from tysync.wenet.tools._extract_feats import wav2mfcc_v2, load_wav, _extract_feature
os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
hparams1 = {
  'sample_rate': 16000,
  'preemphasis': 0.97,
  'n_fft': 1024,
  'hop_length': 160,
  'win_length': 800,
  'num_mels': 80,
  'n_mfcc': 13,
  'window': "hann",
  'fmin': 0.0,
  'fmax': 8000.0,
  'ref_db': 20,
  'min_db': -80.0,
  'iterations': 100,
  'silence_db': -28.0,
  'center': True}
SAMPLE_RATE = 16000
from tysync.wenet.transformer.encoder import ConformerEncoder
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

def plot_spectrogram(input, path=None, info=None):
    spectrogram = input
    fig = plt.figure(figsize=(16, 10))
    plt.imshow((spectrogram.T), aspect="auto", origin="lower")
    plt.colorbar()
    if info is not None:
        plt.xlabel(info)
    plt.tight_layout()
    plt.savefig(path)
    plt.close()
    return fig


class PPGModel(torch.nn.Module):

    def __init__(self, encoder):
        super().__init__()
        self.encoder = encoder

    def forward(self, feats, feats_lengths):
        """
        Args:
            speech (tensor): (B, L)
            speech_lengths (tensor): (B, )

        Returns:
            bottle_neck_feats (tensor): (B, L//hop_size, 144)

        """
        (encoder_out, encoder_out_lens) = self.encoder(feats, feats_lengths)
        return encoder_out

    def _extract_feats(self, speech: torch.Tensor, speech_lengths: torch.Tensor):
        assert speech_lengths.dim() == 1, speech_lengths.shape
        speech = speech[:, :speech_lengths.max()]
        if self.frontend is not None:
            (feats, feats_lengths) = self.frontend(speech, speech_lengths)
        else:
            feats, feats_lengths = speech, speech_lengths
        return (feats, feats_lengths)


def build_model(args):
    encoder = ConformerEncoder(input_size=80, **args.encoder_conf)
    model = PPGModel(encoder)
    return model


def load_ppg_model(train_config, model_file, device):
    config_file = Path(train_config)
    with config_file.open("r", encoding="utf-8") as f:
        args = yaml.safe_load(f)
    args = (argparse.Namespace)(**args)
    model = build_model(args)

    try:
        checkpoint = torch.load(model_file, map_location=device, weights_only=False)
        # print(f"成功加载完整检查点 {model_file} (weights_only=False)")
    except Exception as e:
        print(f"加载检查点 {model_file} 失败: {e}")
        raise

    if isinstance(checkpoint, dict) and 'state_dict' in checkpoint:
        full_state_dict = checkpoint['state_dict']
    else:
        full_state_dict = checkpoint

    encoder_state_dict = {}
    for key, value in full_state_dict.items():
        if key.startswith('encoder.'):
            encoder_state_dict[key] = value

    if not encoder_state_dict:
         print("警告：在检查点中未找到以 'encoder.' 开头的权重。尝试直接加载（非严格模式）。")
         try:
             missing_keys, unexpected_keys = model.load_state_dict(full_state_dict, strict=False)
             if unexpected_keys:
                  print(f"加载时跳过了非预期的键: {unexpected_keys}")
             if missing_keys:
                  print(f"警告：模型中缺少以下键，未从检查点加载: {missing_keys}")
             print("已尝试非严格模式加载。")
         except Exception as e_strict_false:
              print(f"尝试非严格模式加载失败: {e_strict_false}")
              raise RuntimeError("无法从检查点加载编码器权重。") from e_strict_false

    else:
         # print(f"从检查点提取了 {len(encoder_state_dict)} 个编码器相关的权重。")
         try:
             model.load_state_dict(encoder_state_dict, strict=True)
             # print("成功将编码器权重加载到 PPGModel。")
         except RuntimeError as e_load:
             print(f"加载编码器权重时出错: {e_load}")
             print("尝试使用 strict=False 再次加载...")
             missing_keys, unexpected_keys = model.load_state_dict(encoder_state_dict, strict=False)
             print(f"非严格加载完成。缺失键: {missing_keys}, 非预期键: {unexpected_keys}")
             if missing_keys:
                 print(f"警告: PPGModel 中的某些编码器层在检查点中找不到权重: {missing_keys}")

    return model.eval().to(device)


def compute_bnf(wav_dir, wenet_model, section=560000):
    device = "cuda"
    ppg_model_local = wenet_model
    wav_arr = load_wav(wav_dir, sr=(hparams1["sample_rate"]))
    zero = np.zeros(6400)
    wav_arr = np.concatenate((zero, wav_arr, zero))
    result = []
    add_silence_flag = False
    for i in range(len(wav_arr) // 560000 + 1):
        wav_arr_ = wav_arr[560000 * i:560000 * (i + 1)]
        if len(wav_arr_) < hparams1["sample_rate"]:
            wav_arr_ = np.append(wav_arr_, np.zeros(hparams1["sample_rate"]))
            add_silence_flag = True
        (mel, x_stft) = wav2mfcc_v2(wav_arr_, sr=(hparams1["sample_rate"]), n_mfcc=(hparams1["n_mfcc"]),
          n_fft=(hparams1["n_fft"]),
          hop_len=(hparams1["hop_length"]),
          win_len=(hparams1["win_length"]),
          window=(hparams1["window"]),
          num_mels=(hparams1["num_mels"]),
          center=(hparams1["center"]))
        wav_tensor = torch.from_numpy(mel).float().to(device).unsqueeze(0)
        wav_length = torch.LongTensor([mel.shape[0]]).to(device)
        start_time = time.time()
        with torch.no_grad():
            bnf = ppg_model_local(wav_tensor, wav_length)
        # print("use_time:", time.time() - start_time, bnf.shape)
        bnf_npy = bnf[0].squeeze(0).cpu().numpy()[:-25] if add_silence_flag else bnf.squeeze(0).cpu().numpy()
        result.append(bnf_npy)
        add_silence_flag = False

    bnf_npy = np.concatenate(result, 0)
    return bnf_npy


def get_parser():
    parser = argparse.ArgumentParser(description="compute ppg or ctc-bnf or ctc-att-bnf")
    parser.add_argument("--output_dir", type=Path, default=Path("./wenet_output"))
    parser.add_argument("--wav_dir", type=Path, required=True, help="Input WAV file or directory")
    parser.add_argument("--train_config", type=Path, default=Path("models/train_conf_multi.yaml"))
    parser.add_argument("--model_file", type=Path, default=Path("models/wenetmodel.pt"))
    return parser


def get_weget(wavpath, wenet_model, section=560000):
    return compute_bnf(wavpath, wenet_model, section)


def get_weget0(wavpath, train_config="models/train_conf_multi.yaml", model_file="models/wenetmodel.pt"):
    model = load_ppg_model(train_config, model_file, "cuda")
    return get_weget(wavpath, model)


if __name__ == "__main__":
    args = get_parser().parse_args()
    model = load_ppg_model(args.train_config, args.model_file, "cuda")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    input_files = sorted(args.wav_dir.glob("*.wav")) if args.wav_dir.is_dir() else [args.wav_dir]
    for wav in input_files:
        np.save(args.output_dir / f"{wav.stem}.npy", get_weget(str(wav), model))
