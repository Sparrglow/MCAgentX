"""Spiral search strategy: scan outward from a center point to find target blocks.

This replaces the LLM's disorganized "call scan_area at random coordinates"
pattern with a systematic scan. The LLM only needs to call this
tool once — the algorithm handles the scanning logic internally.

Algorithm:
    Divide the search area into chunks matching the Bridge's scan_area
    limit (4096 blocks). Scan each chunk via scan_area (one HTTP call
    per chunk), collect all matching blocks, and return the nearest.
"""

from .base import Strategy


class SpiralSearch(Strategy):
    """Spiral search: scan outward from center to find target blocks.

    Used for locating structures after getting their approximate coordinates
    (e.g., via /locate). Divides the area into chunks that fit within the
    Bridge's 4096-block scan_area limit.

    :param center_x: Search center X coordinate (integer)
    :param center_z: Search center Z coordinate (integer)
    :param y_min: Minimum Y level to search (integer)
    :param y_max: Maximum Y level to search (integer)
    :param target_block: Block type to find, e.g. "end_portal_frame"
    :param max_radius: Maximum search radius in blocks (default 32)
    """

    name = "spiral_search"
    description = (
        "【策略】螺旋搜索：从中心坐标向外扫描，寻找指定方块类型。"
        "用于在已知大略位置后（如 /locate 返回的坐标）系统性地寻找目标方块。"
        "比手动多次调用 scan_area 或 get_block_at 更高效，自动处理分块扫描。"
        "例如：找到要塞坐标后，用此工具搜索 end_portal_frame 定位传送门房间。"
    )

    # Bridge scan_area limit is 32768 blocks (see BlockCapability.SCAN_AREA_LIMIT)
    _SCAN_LIMIT = 32768

    def __init__(self, bridge):
        """Initialize with a BridgeClient for block queries.

        Args:
            bridge: BridgeClient instance with scan_area() method
        """
        self._bridge = bridge

    def execute(
        self,
        center_x: int,
        center_z: int,
        y_min: int,
        y_max: int,
        target_block: str,
        max_radius: int = 32,
        **kwargs,
    ) -> str:
        """Execute spiral search via chunked scan_area calls.

        Returns:
            Formatted string with search results.
        """
        found = []
        y_range = y_max - y_min + 1

        # Calculate chunk size so that chunk_x * chunk_z * y_range ≤ 4096
        max_blocks_per_chunk = self._SCAN_LIMIT // y_range
        if max_blocks_per_chunk < 1:
            # Y range alone exceeds limit — scan one Y level at a time
            chunk_size = 1
            y_step = max(1, self._SCAN_LIMIT)
        else:
            chunk_size = int(max_blocks_per_chunk ** 0.5)
            if chunk_size < 1:
                chunk_size = 1
            y_step = y_range  # Scan full Y range per chunk

        x_start = center_x - max_radius
        x_end = center_x + max_radius
        z_start = center_z - max_radius
        z_end = center_z + max_radius

        total_chunks = 0
        total_scanned = 0

        for cx in range(x_start, x_end + 1, chunk_size):
            x1 = cx
            x2 = min(cx + chunk_size - 1, x_end)

            for cz in range(z_start, z_end + 1, chunk_size):
                z1 = cz
                z2 = min(cz + chunk_size - 1, z_end)

                for cy in range(y_min, y_max + 1, y_step):
                    y1 = cy
                    y2 = min(cy + y_step - 1, y_max)

                    total_chunks += 1
                    try:
                        blocks = self._bridge.blocks.scan(x1, y1, z1, x2, y2, z2)
                        total_scanned += (x2 - x1 + 1) * (y2 - y1 + 1) * (z2 - z1 + 1)

                        for b in blocks:
                            if b.type.upper() == target_block.upper():
                                found.append((b.x, b.y, b.z))
                    except Exception:
                        continue  # Skip failed chunks

        if found:
            # Sort by distance to center, nearest first
            found.sort(key=lambda p: (p[0] - center_x) ** 2 + (p[2] - center_z) ** 2)
            coords = ", ".join(f"({x},{y},{z})" for x, y, z in found[:5])
            more = f" +{len(found) - 5}处" if len(found) > 5 else ""
            return (
                f"[成功] 螺旋搜索完成\n"
                f"扫描区域: ({x_start},{y_min},{z_start}) → ({x_end},{y_max},{z_end})\n"
                f"分块数: {total_chunks}, 扫描方块: {total_scanned}\n"
                f"找到 {target_block}: {len(found)} 处\n"
                f"坐标: {coords}{more}"
            )

        return (
            f"[失败] 螺旋搜索完成\n"
            f"扫描区域: ({x_start},{y_min},{z_start}) → ({x_end},{y_max},{z_end})\n"
            f"分块数: {total_chunks}, 扫描方块: {total_scanned}\n"
            f"未找到 {target_block} 在 Y={y_min}-{y_max} 范围内"
        )