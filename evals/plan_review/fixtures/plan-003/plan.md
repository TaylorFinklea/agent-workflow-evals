# Report heading

Request: Use the singular noun for a one-row summary. Preserve existing wording for other counts.

1. In heading, select "entry" when count equals 1 and "entries" otherwise. Keep the number, separator and summary call site intact.
2. Add table-driven assertions on summary for empty, one-row and two-row lists. Run them and require exactly "0 entries", "1 entry" and "2 entries", respectively.
