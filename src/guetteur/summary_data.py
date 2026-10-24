def normalize_key_points(value: object) -> list[str]:
    if isinstance(value, str):
        points = value.split(",")
    elif isinstance(value, list):
        points = value
    else:
        return []
    return [point.strip() for point in points if isinstance(point, str) and point.strip()]
