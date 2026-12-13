def page(records, offset, size):
    return records[offset:offset + size]


def first(records):
    return page(records, 0, 10)
