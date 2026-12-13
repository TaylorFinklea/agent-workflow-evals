def plain(degrees):
    return f"{degrees} C"


def preview():
    return FORMATS[DEFAULT](12)


FORMATS = {"plain": plain}
DEFAULT = "plain"
