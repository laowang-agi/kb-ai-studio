"""Compatibility helpers for IndexTTS2's vendored GPT code.

OmniVoice requires transformers 5.3+, while IndexTTS2 vendors code written
against transformers 4.x internals. Keep the default inference path available
by providing the small utility functions that moved or disappeared upstream.
"""

import torch
from torch import nn

from transformers.pytorch_utils import (
    Conv1D,
    apply_chunking_to_forward,
    id_tensor_storage,
    is_torch_greater_or_equal_than_1_13,
    prune_linear_layer,
)


def find_pruneable_heads_and_indices(heads, n_heads, head_size, already_pruned_heads):
    heads = set(heads) - already_pruned_heads
    mask = torch.ones(n_heads, head_size)
    for head in heads:
        head = head - sum(1 if h < head else 0 for h in already_pruned_heads)
        mask[head] = 0
    mask = mask.view(-1).contiguous().eq(1)
    index = torch.arange(len(mask))[mask].long()
    return heads, index


def prune_conv1d_layer(layer, index, dim=1):
    index = index.to(layer.weight.device)
    weight = layer.weight.index_select(dim, index).clone().detach()
    if dim == 0:
        bias = layer.bias.clone().detach()
    else:
        bias = layer.bias[index].clone().detach()

    new_size = list(layer.weight.size())
    new_size[dim] = len(index)
    new_layer = Conv1D(new_size[1], new_size[0]).to(layer.weight.device)
    new_layer.weight.requires_grad = False
    new_layer.weight.copy_(weight.contiguous())
    new_layer.weight.requires_grad = True
    new_layer.bias.requires_grad = False
    new_layer.bias.copy_(bias.contiguous())
    new_layer.bias.requires_grad = True
    return new_layer


def prune_layer(layer, index, dim=None):
    if isinstance(layer, nn.Linear):
        return prune_linear_layer(layer, index, dim=0 if dim is None else dim)
    if isinstance(layer, Conv1D):
        return prune_conv1d_layer(layer, index, dim=1 if dim is None else dim)
    raise ValueError(f"Cannot prune layer of class {layer.__class__}")
