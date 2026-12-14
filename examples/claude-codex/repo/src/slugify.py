def slugify(text: str, max_len: int = 60) -> str:
    """Turn text into a URL slug.

    - lowercase ASCII; accents are stripped ("Canción" -> "cancion")
    - any run of other characters becomes a single "-"
    - no leading or trailing "-"
    - at most max_len characters, cut at max_len on a "-" boundary
    """
    raise NotImplementedError
