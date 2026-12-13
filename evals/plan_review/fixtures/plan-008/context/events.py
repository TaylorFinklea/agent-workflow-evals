def recent(events):
    """Events have unique integer sequence numbers."""
    return sorted(events, key=lambda event: event["seq"], reverse=True)


def digest(events):
    return [event["title"] for event in recent(events)]
