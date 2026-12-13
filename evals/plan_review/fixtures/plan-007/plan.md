# Search window

Request: Show up to 20 records on the first screen without changing explicit page requests.

1. Change the size passed by first to 20, keeping the starting offset at zero and leaving page unchanged.
2. For each n in (0, 19, 20, 21), set records = list(range(n)) and assert first(records) == records[:20]. Run a separate assertion that page(list(range(30)), 5, 3) returns [5, 6, 7].
