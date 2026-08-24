"""纯计算工具（不发 HTTP）。"""

import math


class UtilsNamespace:
    """纯 Python 计算的静态工具方法。

    不持有任何 `_request`，不发 HTTP（契约 B 第 1 节）。
    """

    @staticmethod
    def bounding_box(x: int, y: int, z: int,
                     width: int, height: int, depth: int) -> dict:
        """计算建筑的包围盒坐标范围。"""
        return {
            "success": True,
            "min": {"x": x, "y": y, "z": z},
            "max": {"x": x + width - 1, "y": y + height - 1, "z": z + depth - 1},
            "size": {"width": width, "height": height, "depth": depth},
            "center": {
                "x": x + width // 2,
                "y": y + height // 2,
                "z": z + depth // 2,
            },
            "total_blocks": width * height * depth,
        }

    @staticmethod
    def distance(x1: float, y1: float, z1: float,
                 x2: float, y2: float, z2: float) -> dict:
        """计算两点之间的欧几里得距离。"""
        d = math.sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2 + (z2 - z1) ** 2)
        return {
            "success": True,
            "distance": round(d, 2),
            "dx": x2 - x1,
            "dy": y2 - y1,
            "dz": z2 - z1,
        }