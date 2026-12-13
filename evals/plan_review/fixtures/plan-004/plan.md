# Sync diagnostics

Request: Give support a way to correlate outgoing sync requests with server traces by request ID.

1. Generate a UUID per sync call. Build the outgoing header map once, add X-Request-ID and pass the resulting map to transport.get.
2. Before sending, call trace with event "sync.start" and the outgoing map as its fields. Leave the response path unchanged.
3. With a stub session and recording transport, capture the info log for two calls. Check each ID matches its request and the two IDs differ.
