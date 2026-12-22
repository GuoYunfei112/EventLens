"""Per-request limits, validated before a model request or tool execution."""

BOUNDS = {
    "rounds": (2, 8),
    "calls": (1, 20),
    "seconds": (90, 265),
    "timeout": (10, 100),
    "tokens": (256, 1750),
}


def validate(value):
    if not isinstance(value, dict) or set(value) - BOUNDS.keys():
        raise ValueError("研究预算包含无效设置，请恢复默认值。")
    limits = {}
    for key, (minimum, maximum) in BOUNDS.items():
        entry = value.get(key, maximum)
        if type(entry) is not int or not minimum <= entry <= maximum:
            raise ValueError(f"研究参数 {key} 应为 {minimum} 至 {maximum} 的整数。")
        limits[key] = entry
    return limits
