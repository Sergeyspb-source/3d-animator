"""Stand-in for the four flash-attn 2 calls Direct3D-V3 and VecShape make, on PyTorch SDPA.

PyTorch's own SDPA picks its FlashAttention-2 kernel for fp16/bf16 on sm80+ (RTX 4060 = sm89), so the maths is the
same kernel family; only the variable-length calls are split into one SDPA call per sequence (Direct3D-V3 has few,
long sequences: windows of 64 patches and one cross-attention per image). No flash-attn source build needed.
Layouts follow flash-attn: dense [B, N, H, C], varlen [total, H, C] with int32 cu_seqlens.
"""
import torch
import torch.nn.functional as F

__version__ = "2.7.0+sdpa-shim"


def _sdpa(q, k, v, causal=False, softmax_scale=None):
    # q, k, v: [B, N, H, C] -> SDPA wants [B, H, N, C]
    out = F.scaled_dot_product_attention(
        q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2), is_causal=causal, scale=softmax_scale
    )
    return out.transpose(1, 2)


def flash_attn_func(q, k, v, dropout_p=0.0, softmax_scale=None, causal=False, **_):
    return _sdpa(q, k, v, causal, softmax_scale)


def flash_attn_qkvpacked_func(qkv, dropout_p=0.0, softmax_scale=None, causal=False, **_):
    q, k, v = qkv.unbind(dim=2)            # [B, N, 3, H, C]
    return _sdpa(q, k, v, causal, softmax_scale)


def _bounds(cu):
    cu = cu.tolist()
    return list(zip(cu[:-1], cu[1:]))


def flash_attn_varlen_qkvpacked_func(qkv, cu_seqlens, max_seqlen, dropout_p=0.0, softmax_scale=None,
                                     causal=False, **_):
    out = torch.empty_like(qkv[:, 0])       # [M, H, C]
    for a, b in _bounds(cu_seqlens):
        q, k, v = qkv[a:b].unsqueeze(0).unbind(dim=2)
        out[a:b] = _sdpa(q, k, v, causal, softmax_scale)[0]
    return out


def flash_attn_varlen_kvpacked_func(q, kv, cu_seqlens_q, cu_seqlens_k, max_seqlen_q, max_seqlen_k,
                                    dropout_p=0.0, softmax_scale=None, causal=False, **_):
    out = torch.empty_like(q)               # [Mq, H, C]
    for (qa, qb), (ka, kb) in zip(_bounds(cu_seqlens_q), _bounds(cu_seqlens_k)):
        k, v = kv[ka:kb].unsqueeze(0).unbind(dim=2)
        out[qa:qb] = _sdpa(q[qa:qb].unsqueeze(0), k, v, causal, softmax_scale)[0]
    return out
