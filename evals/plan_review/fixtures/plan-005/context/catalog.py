def export(items, *, preview=False):
    if preview:
        return sorted(items)[:3]
    return list(items)


def sample():
    return export(["pear", "apple", "fig"], preview=True)
