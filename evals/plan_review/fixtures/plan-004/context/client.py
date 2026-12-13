import logging


def headers(session):
    # session.issue() returns a reusable bearer credential.
    return {"Authorization": "Bearer " + session.issue(), "Accept": "text/plain"}


def trace(event, fields):
    logging.info("%s %s", event, fields)


def sync(session, transport):
    return transport.get("/delta", headers=headers(session))
