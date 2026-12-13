def display(code):
    return {"Q": "Queued", "D": "Done"}[code]


def panel(code):
    return display(code)


def archive_row(code):
    return {"status": display(code)}
