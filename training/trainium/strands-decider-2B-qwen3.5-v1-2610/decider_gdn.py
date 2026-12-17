# Copyright 2026 Amazon.com, Inc. or its affiliates. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Select the Qwen3.5 Gated DeltaNet chunk rule used on Neuron during training.

transformers 5.17's reference `torch_chunk_gated_delta_rule` performs two
`torch.linalg.solve_triangular` calls per GDN layer on the same 64x64 unit
lower-triangular system. The pinned upstream Decider package ships
`chunk_gated_delta_rule_mps`, a device-agnostic PyTorch rewrite that forms the
inverse once by recursive block inversion (six levels of batched matmuls) and
applies it to both right-hand sides. Every other step is unchanged.

Matmuls map onto the NeuronCore tensor engine; triangular solves are sequential.
`block-inverse` routes Neuron tensors to the upstream rewrite. `reference` keeps
the transformers implementation. CPU tensors always use the reference, so CPU
preparation, verification and parity tests are unaffected. The choice is part of
the training signature: checkpoints do not resume across kernels.
"""

GDN_KERNELS = ("block-inverse", "reference")


def install(kernel, device_type="neuron"):
    """Route `device_type` calls through `kernel`. Returns the installed rule name."""
    if kernel not in GDN_KERNELS:
        raise ValueError(f"Unknown GDN kernel {kernel!r}; choose from {GDN_KERNELS}")
    from transformers.models.qwen3_5 import modeling_qwen3_5 as qwen

    current = qwen.torch_chunk_gated_delta_rule
    reference = getattr(current, "__decider_reference__", current)
    if kernel == "reference":
        qwen.torch_chunk_gated_delta_rule = reference
        return kernel
    from strands_decider.mps_kernels import chunk_gated_delta_rule_mps

    def dispatch(query, *args, **kwargs):
        if query.device.type == device_type:
            return chunk_gated_delta_rule_mps(query, *args, **kwargs)
        return reference(query, *args, **kwargs)

    dispatch.__decider_reference__ = reference
    dispatch.__wrapped__ = reference
    qwen.torch_chunk_gated_delta_rule = dispatch
    return kernel
