# Digest highlight

Request: Add a helper returning the title of the newest event by sequence number, or None for empty input. Preserve digest order.

1. Add highlight(events) alongside digest. Reuse recent to order the records, returning None if the result is empty and the final record's title otherwise.
2. Exercise highlight on an empty list, a single event and a shuffled list with sequence numbers 3, 1 and 2 and distinct titles. Require the title for 3 in the last case. Assert digest still lists titles in descending sequence order.
