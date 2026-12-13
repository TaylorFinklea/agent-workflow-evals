# Weather card units

Request: Make compact Celsius notation the default for previews, keeping plain formatting available. Each change must pass its check before the next starts.

1. Set the card's DEFAULT to "compact". Gate this change on a fresh Python process calling preview() and getting "12°C".
2. Extend the card's format table with a compact formatter that appends °C to the decimal integer. Check both formatters directly for negative and zero readings.
3. Run both sets of checks and confirm the plain option still produces "12 C" for 12.
