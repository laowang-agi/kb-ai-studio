from typing import Tuple, List, Optional
import torch

# Compatibility shim for typeguard 4.x
try:
    from typeguard import check_argument_types
except ImportError:
    def check_argument_types():
        return True

from tysync.wenet.transformer.attention import MultiHeadedAttention
from tysync.wenet.transformer.attention import RelPositionMultiHeadedAttention
from tysync.wenet.transformer.convolution import ConvolutionModule
from tysync.wenet.transformer.embedding import PositionalEncoding
from tysync.wenet.transformer.embedding import RelPositionalEncoding
from tysync.wenet.transformer.embedding import NoPositionalEncoding
from tysync.wenet.transformer.encoder_layer import TransformerEncoderLayer
from tysync.wenet.transformer.encoder_layer import ConformerEncoderLayer
from tysync.wenet.transformer.positionwise_feed_forward import PositionwiseFeedForward
from tysync.wenet.transformer.subsampling import Conv2dSubsampling4
from tysync.wenet.transformer.subsampling import Conv2dSubsampling6
from tysync.wenet.transformer.subsampling import Conv2dSubsampling8
from tysync.wenet.transformer.subsampling import LinearNoSubsampling
from tysync.wenet.transformer.subsampling import Conv2dNoSubsampling
from tysync.wenet.utils.common import get_activation
from tysync.wenet.utils.mask import make_pad_mask
from tysync.wenet.utils.mask import add_optional_chunk_mask

class BaseEncoder(torch.nn.Module):

    def __init__(self, input_size, output_size=256, attention_heads=4, linear_units=2048, num_blocks=6, dropout_rate=0.1, positional_dropout_rate=0.1, attention_dropout_rate=0.0, input_layer='conv2d', pos_enc_layer_type='abs_pos', normalize_before=True, concat_after=False, static_chunk_size=0, use_dynamic_chunk=False, global_cmvn=None, use_dynamic_left_chunk=False):
        if not check_argument_types():
            raise AssertionError
        else:
            super().__init__()
            self._output_size = output_size
            if pos_enc_layer_type == "abs_pos":
                pos_enc_class = PositionalEncoding
            else:
                if pos_enc_layer_type == "rel_pos":
                    pos_enc_class = RelPositionalEncoding
                else:
                    if pos_enc_layer_type == "no_pos":
                        pos_enc_class = NoPositionalEncoding
                    else:
                        raise ValueError("unknown pos_enc_layer: " + pos_enc_layer_type)
            if input_layer == "linear":
                subsampling_class = LinearNoSubsampling
            else:
                if input_layer == "conv2d":
                    subsampling_class = Conv2dSubsampling4
                else:
                    if input_layer == "conv2d6":
                        subsampling_class = Conv2dSubsampling6
                    else:
                        if input_layer == "conv2d8":
                            subsampling_class = Conv2dSubsampling8
                        else:
                            if input_layer == "conv2dno":
                                subsampling_class = Conv2dNoSubsampling
                            else:
                                raise ValueError("unknown input_layer: " + input_layer)
        self.global_cmvn = global_cmvn
        self.embed = subsampling_class(input_size, output_size, dropout_rate, pos_enc_class(output_size, positional_dropout_rate))
        self.normalize_before = normalize_before
        self.after_norm = torch.nn.LayerNorm(output_size, eps=1e-12)
        self.static_chunk_size = static_chunk_size
        self.use_dynamic_chunk = use_dynamic_chunk
        self.use_dynamic_left_chunk = use_dynamic_left_chunk

    def output_size(self) -> int:
        return self._output_size

    def forward(self, xs: torch.Tensor, xs_lens: torch.Tensor, decoding_chunk_size: int=0, num_decoding_left_chunks: int=-1) -> Tuple[(torch.Tensor, torch.Tensor)]:
        masks = ~make_pad_mask(xs_lens).unsqueeze(1)
        if self.global_cmvn is not None:
            xs = self.global_cmvn(xs)
        xs, pos_emb, masks = self.embed(xs, masks)
        mask_pad = masks
        chunk_masks = add_optional_chunk_mask(xs, masks, self.use_dynamic_chunk, self.use_dynamic_left_chunk, decoding_chunk_size, self.static_chunk_size, num_decoding_left_chunks)
        for layer in self.encoders:
            xs, chunk_masks, _ = layer(xs, chunk_masks, pos_emb, mask_pad)
        else:
            if self.normalize_before:
                xs = self.after_norm(xs)
            return (
             xs, masks)

    def forward_chunk(self, xs: torch.Tensor, offset: int, required_cache_size: int, subsampling_cache: Optional[torch.Tensor]=None, elayers_output_cache: Optional[List[torch.Tensor]]=None, conformer_cnn_cache: Optional[List[torch.Tensor]]=None) -> Tuple[(torch.Tensor, torch.Tensor, List[torch.Tensor],
 List[torch.Tensor])]:
        if not xs.size(0) == 1:
            raise AssertionError
        else:
            tmp_masks = torch.ones(1, (xs.size(1)),
              device=(xs.device),
              dtype=(torch.bool))
            tmp_masks = tmp_masks.unsqueeze(1)
            if self.global_cmvn is not None:
                xs = self.global_cmvn(xs)
            xs, pos_emb, _ = self.embed(xs, tmp_masks, offset)
            if subsampling_cache is not None:
                cache_size = subsampling_cache.size(1)
                xs = torch.cat((subsampling_cache, xs), dim=1)
            else:
                cache_size = 0
            pos_emb = self.embed.position_encoding(offset - cache_size, xs.size(1))
            if required_cache_size < 0:
                next_cache_start = 0
            else:
                if required_cache_size == 0:
                    next_cache_start = xs.size(1)
                else:
                    next_cache_start = max(xs.size(1) - required_cache_size, 0)
        r_subsampling_cache = xs[:, next_cache_start:, :]
        masks = torch.ones(1, (xs.size(1)), device=(xs.device), dtype=(torch.bool))
        masks = masks.unsqueeze(1)
        r_elayers_output_cache = []
        r_conformer_cnn_cache = []
        for i, layer in enumerate(self.encoders):
            if elayers_output_cache is None:
                attn_cache = None
            else:
                attn_cache = elayers_output_cache[i]
            if conformer_cnn_cache is None:
                cnn_cache = None
            else:
                cnn_cache = conformer_cnn_cache[i]
            xs, _, new_cnn_cache = layer(xs, masks,
              pos_emb,
              output_cache=attn_cache,
              cnn_cache=cnn_cache)
            r_elayers_output_cache.append(xs[:, next_cache_start:, :])
            r_conformer_cnn_cache.append(new_cnn_cache)
        else:
            if self.normalize_before:
                xs = self.after_norm(xs)
            return (xs[:, cache_size:, :], r_subsampling_cache,
             r_elayers_output_cache, r_conformer_cnn_cache)

    def forward_chunk_by_chunk(self, xs: torch.Tensor, decoding_chunk_size: int, num_decoding_left_chunks: int=-1) -> Tuple[(torch.Tensor, torch.Tensor)]:

        assert decoding_chunk_size > 0
        if not self.static_chunk_size > 0:
            assert self.use_dynamic_chunk
        subsampling = self.embed.subsampling_rate
        context = self.embed.right_context + 1
        stride = subsampling * decoding_chunk_size
        decoding_window = (decoding_chunk_size - 1) * subsampling + context
        num_frames = xs.size(1)
        subsampling_cache = None
        elayers_output_cache = None
        conformer_cnn_cache = None
        outputs = []
        offset = 0
        required_cache_size = decoding_chunk_size * num_decoding_left_chunks
        for cur in range(0, num_frames - context + 1, stride):
            end = min(cur + decoding_window, num_frames)
            chunk_xs = xs[:, cur:end, :]
            y, subsampling_cache, elayers_output_cache, conformer_cnn_cache = self.forward_chunk(chunk_xs, offset, required_cache_size, subsampling_cache, elayers_output_cache, conformer_cnn_cache)
            outputs.append(y)
            offset += y.size(1)
        else:
            ys = torch.cat(outputs, 1)
            masks = torch.ones(1, (ys.size(1)), device=(ys.device), dtype=(torch.bool))
            masks = masks.unsqueeze(1)
            return (ys, masks)


class TransformerEncoder(BaseEncoder):
    __doc__ = "Transformer encoder module."

    def __init__(self, input_size, output_size=256, attention_heads=4, linear_units=2048, num_blocks=6, dropout_rate=0.1, positional_dropout_rate=0.1, attention_dropout_rate=0.0, input_layer='conv2d', pos_enc_layer_type='abs_pos', normalize_before=True, concat_after=False, static_chunk_size=0, use_dynamic_chunk=False, global_cmvn=None, use_dynamic_left_chunk=False):
        assert check_argument_types()
        super().__init__(input_size, output_size, attention_heads, linear_units, num_blocks, dropout_rate, positional_dropout_rate, attention_dropout_rate, input_layer, pos_enc_layer_type, normalize_before, concat_after, static_chunk_size, use_dynamic_chunk, global_cmvn, use_dynamic_left_chunk)
        self.encoders = torch.nn.ModuleList([TransformerEncoderLayer(output_size, MultiHeadedAttention(attention_heads, output_size, attention_dropout_rate), PositionwiseFeedForward(output_size, linear_units, dropout_rate), dropout_rate, normalize_before, concat_after) for _ in range(num_blocks)])


class ConformerEncoder(BaseEncoder):
    __doc__ = "Conformer encoder module."

    def __init__(self, input_size, output_size=256, attention_heads=4, linear_units=2048, num_blocks=6, dropout_rate=0.1, positional_dropout_rate=0.1, attention_dropout_rate=0.0, input_layer='conv2d', pos_enc_layer_type='rel_pos', normalize_before=True, concat_after=False, static_chunk_size=0, use_dynamic_chunk=False, global_cmvn=None, use_dynamic_left_chunk=False, positionwise_conv_kernel_size=1, macaron_style=True, selfattention_layer_type='rel_selfattn', activation_type='swish', use_cnn_module=True, cnn_module_kernel=15, causal=False, cnn_module_norm='batch_norm'):
        if not check_argument_types():
            raise AssertionError
        else:
            super().__init__(input_size, output_size, attention_heads, linear_units, num_blocks, dropout_rate, positional_dropout_rate, attention_dropout_rate, input_layer, pos_enc_layer_type, normalize_before, concat_after, static_chunk_size, use_dynamic_chunk, global_cmvn, use_dynamic_left_chunk)
            activation = get_activation(activation_type)
            if pos_enc_layer_type == "no_pos":
                encoder_selfattn_layer = MultiHeadedAttention
            else:
                encoder_selfattn_layer = RelPositionMultiHeadedAttention
        encoder_selfattn_layer_args = (
         attention_heads,
         output_size,
         attention_dropout_rate)
        positionwise_layer = PositionwiseFeedForward
        positionwise_layer_args = (
         output_size,
         linear_units,
         dropout_rate,
         activation)
        convolution_layer = ConvolutionModule
        convolution_layer_args = (output_size, cnn_module_kernel, activation,
         cnn_module_norm, causal)
        self.encoders = torch.nn.ModuleList([ConformerEncoderLayer(output_size, encoder_selfattn_layer(*encoder_selfattn_layer_args), positionwise_layer(*positionwise_layer_args), positionwise_layer(*positionwise_layer_args) if macaron_style else None, convolution_layer(*convolution_layer_args) if use_cnn_module else None, dropout_rate, normalize_before, concat_after) for _ in range(num_blocks)])
