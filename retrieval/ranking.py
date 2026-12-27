"""Shared deterministic selection of ranked passages."""


def select_hits(rows):
    """Collapse duplicate spans, retaining an exact literal candidate if fusion drops it."""
    hits = []
    for row in rows:
        if any(
            row["source"] == h["source"]
            and (
                row["body"] == h["body"]
                or min(row["end_offset"], h["end_offset"])
                > max(row["start_offset"], h["start_offset"])
            )
            for h in hits
        ):
            continue
        hits.append(row)
        if len(hits) == 8:
            break
    if hits and not any(h["matched"] for h in hits):
        exact = next((r for r in rows if r["matched"]), None)
        if exact:
            # Replace the overlapping neighbor where possible.
            replace = next(
                (
                    i
                    for i, h in enumerate(hits)
                    if h["source"] == exact["source"]
                    and min(h["end_offset"], exact["end_offset"])
                    > max(h["start_offset"], exact["start_offset"])
                ),
                len(hits) - 1,
            )
            hits[replace] = exact
            hits.sort(key=lambda r: (-r["score"], r["id"]))
    return hits
