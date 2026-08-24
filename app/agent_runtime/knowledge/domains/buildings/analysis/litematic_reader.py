"""Litematica .litematic 读取器 — 函数式 API。

格式结构：
- gzip 压缩的 NBT（nbtlib 自动检测）；
- 顶层: { Metadata, Regions: { name: { BlockStatePalette, BlockStates, TileEntities, Position, Size } } }；
- BlockStates: bit-packed LongArray，bits_per_block = max(2, ceil(log2(palette_size)))；
- 索引计算: index = y * (width * depth) + z * width + x；
- Position: region 在全局坐标系中的最小点偏移（Size 为负时需规范化）。

对外接口：
- read_litematic(path) -> List[VoxelRegion]
- merge_regions(regions) -> VoxelField
- read_litematic_field(path) -> VoxelField  # 便捷组合
- get_supported_extensions() -> Tuple[str, ...]
"""

import json
import math
from pathlib import Path
from typing import Dict, List, Set, Tuple

from .nbt_codec import decompress_voxel_data, nbt_to_native
from .types import VoxelField, VoxelRegion

# 空气方块名集合
_AIR_BLOCK_NAMES = frozenset(
    {
        "minecraft:air",
        "minecraft:cave_air",
        "minecraft:void_air",
    }
)


def get_supported_extensions() -> Tuple[str, ...]:
    """返回支持的文件扩展名。"""
    return (".litematic",)


def _get_block_name(palette_entry) -> str:
    """从 palette 条目提取方块名。"""
    if isinstance(palette_entry, dict):
        return palette_entry.get("Name", "unknown")
    return str(palette_entry)


def _identify_air_indices(palette: List) -> Set[int]:
    """扫描 palette，返回所有空气方块的索引集合。"""
    air: Set[int] = set()
    for i, entry in enumerate(palette):
        if _get_block_name(entry) in _AIR_BLOCK_NAMES:
            air.add(i)
    return air


# ── bit-packed LongArray 解包 ──────────────────────────────────


def _extract_bits(longs: List[int], index: int, bits: int) -> int:
    """从 bit-packed LongArray 提取第 index 个条目（处理跨 long 边界）。

    Raises:
        IndexError: long_idx + 1 越界（文件损坏防护）。
    """
    bit_pos = index * bits
    long_idx = bit_pos // 64
    offset = bit_pos % 64

    if offset + bits <= 64:
        return (longs[long_idx] >> offset) & ((1 << bits) - 1)

    # 跨 long 边界
    low_bits = 64 - offset
    low = (longs[long_idx] >> offset) & ((1 << low_bits) - 1)
    if long_idx + 1 >= len(longs):
        raise IndexError(
            f"bit-unpack 越界: long_idx={long_idx}, longs_len={len(longs)}, "
            f"index={index}, bits={bits} — 文件可能损坏"
        )
    high = longs[long_idx + 1] & ((1 << (bits - low_bits)) - 1)
    return (high << low_bits) | low


def _unpack_block_states(
    longs: List[int], total_blocks: int, bits: int
) -> List[int]:
    """批量解包整个 BlockStates LongArray。"""
    if not longs:
        return [0] * total_blocks
    return [_extract_bits(longs, i, bits) for i in range(total_blocks)]


def _compute_bits_per_block(palette_size: int) -> int:
    """bits = max(2, ceil(log2(palette_size)))。"""
    if palette_size <= 1:
        return 2
    return max(2, math.ceil(math.log2(palette_size)))


def _nbt_xyz_to_list(value) -> List[int]:
    """从 NBT Position/Size 提取 [x, y, z]，兼容 Compound 与 List 格式。"""
    if hasattr(value, "keys"):
        return [int(value[k]) for k in ("x", "y", "z")]
    return [int(v) for v in value]


def _normalize_position_size(
    position: List[int], size: List[int]
) -> Tuple[Tuple[int, int, int], int, int, int]:
    """规范化 Position/Size：确保 position 为最小角、size 全为正。"""
    pos = list(position)
    sz = list(size)
    for i in range(3):
        if sz[i] < 0:
            pos[i] = pos[i] + sz[i]
            sz[i] = -sz[i]
    return (pos[0], pos[1], pos[2]), sz[0], sz[1], sz[2]


# ── 读取 ────────────────────────────────────────────────────────


def read_litematic(file_path: Path) -> List[VoxelRegion]:
    """读取 .litematic 文件，返回每个 region 的 VoxelRegion 列表。

    Raises:
        ValueError: 文件缺少 Regions 键。
        IndexError: BlockStates 损坏导致越界。
    """
    import nbtlib

    nbt_file = nbtlib.load(str(file_path), gzipped=True)

    if "Regions" not in nbt_file:
        raise ValueError(
            f"文件 {file_path.name} 不是有效的 litematic 文件：缺少 Regions 键"
        )

    regions = nbt_file["Regions"]
    result: List[VoxelRegion] = []
    for region_name, region_data in regions.items():
        result.append(_parse_region(str(region_name), region_data))
    return result


def _parse_region(name: str, region_data) -> VoxelRegion:
    """解析单个 region 的 NBT 数据。"""
    position_raw = _nbt_xyz_to_list(region_data["Position"])
    size_raw = _nbt_xyz_to_list(region_data["Size"])
    position, w, h, d = _normalize_position_size(position_raw, size_raw)

    palette_raw = region_data.get("BlockStatePalette", [])
    palette = [nbt_to_native(entry) for entry in palette_raw]

    palette_size = len(palette)
    bits = _compute_bits_per_block(palette_size)
    total_blocks = w * h * d

    block_states_raw = region_data.get("BlockStates", [])
    longs = [int(v) for v in block_states_raw]
    block_indices = _unpack_block_states(longs, total_blocks, bits)

    tile_entities_raw = region_data.get("TileEntities", [])
    tile_entities = [nbt_to_native(te) for te in tile_entities_raw]

    return VoxelRegion(
        region_name=name,
        position=position,
        width=w,
        height=h,
        depth=d,
        palette=palette,
        block_indices=block_indices,
        tile_entities=tile_entities,
    )


# ── 多 region 合并 -> 全局 VoxelField ───────────────────────────


def merge_regions(regions: List[VoxelRegion]) -> VoxelField:
    """合并多 region 到全局 VoxelField。

    palette 按 BlockState JSON 去重，建立 local->global 映射后
    将 block_indices 重映射到全局坐标系。
    """
    if not regions:
        raise ValueError("无法合并：region 列表为空")

    # 全局 AABB
    min_x = min(r.position[0] for r in regions)
    min_y = min(r.position[1] for r in regions)
    min_z = min(r.position[2] for r in regions)
    max_x = max(r.position[0] + r.width for r in regions)
    max_y = max(r.position[1] + r.height for r in regions)
    max_z = max(r.position[2] + r.depth for r in regions)

    g_w = max_x - min_x
    g_h = max_y - min_y
    g_d = max_z - min_z

    # 合并 palette（按 BlockState JSON 去重）
    global_palette: List = []
    palette_key_to_global: Dict[str, int] = {}

    # 每个 region 的 local_idx -> global_idx 映射
    region_maps: List[dict] = []

    for region in regions:
        local_map: dict = {}
        for li, entry in enumerate(region.palette):
            key = json.dumps(entry, sort_keys=True, ensure_ascii=False)
            if key not in palette_key_to_global:
                palette_key_to_global[key] = len(global_palette)
                global_palette.append(entry)
            local_map[li] = palette_key_to_global[key]
        region_maps.append(local_map)

    air_indices = _identify_air_indices(global_palette)

    # 全局 block_indices，初始化为第一个空气索引（或 0）
    air_idx = next(iter(air_indices), 0)
    g_total = g_w * g_h * g_d
    g_blocks = [air_idx] * g_total

    # 逐 region 填充
    for ri, region in enumerate(regions):
        offset_x = region.position[0] - min_x
        offset_y = region.position[1] - min_y
        offset_z = region.position[2] - min_z
        local_map = region_maps[ri]

        idx = 0
        for y in range(region.height):
            for z in range(region.depth):
                for x in range(region.width):
                    block_idx = region.block_indices[idx]
                    idx += 1
                    gx = x + offset_x
                    gy = y + offset_y
                    gz = z + offset_z
                    g_index = gy * (g_w * g_d) + gz * g_w + gx
                    if 0 <= g_index < g_total:
                        g_blocks[g_index] = local_map.get(block_idx, air_idx)

    return VoxelField(
        width=g_w,
        height=g_h,
        depth=g_d,
        palette=global_palette,
        block_indices=g_blocks,
        air_indices=air_indices,
        origin=(min_x, min_y, min_z),
    )


def read_litematic_field(file_path: Path) -> VoxelField:
    """便捷组合：读取 .litematic 并合并为全局 VoxelField。"""
    regions = read_litematic(file_path)
    return merge_regions(regions)


def rebuild_voxel_field(layers: str) -> VoxelField:
    """从 DB 存储的 layers 列重建 VoxelField。

    layers 是 compress_voxel_data 产出的 gzip+base64 文本，
    包含 {"regions": [{"region_name", "position", "width", "height",
    "depth", "palette", "block_indices", "tile_entities"}]}。

    与 read_litematic 的区别：跳过 NBT 文件解析，直接从已存储的
    体素 dict 重建 VoxelRegion 列表再 merge。
    """
    voxel_dict = decompress_voxel_data(layers)
    regions = [
        VoxelRegion(
            region_name=r["region_name"],
            position=tuple(r["position"]),
            width=r["width"],
            height=r["height"],
            depth=r["depth"],
            palette=r["palette"],
            block_indices=r["block_indices"],
            tile_entities=r.get("tile_entities", []),
        )
        for r in voxel_dict["regions"]
    ]
    return merge_regions(regions)


__all__ = [
    "read_litematic",
    "merge_regions",
    "read_litematic_field",
    "rebuild_voxel_field",
    "get_supported_extensions",
]
