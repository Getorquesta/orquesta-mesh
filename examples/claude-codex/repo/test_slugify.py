from src.slugify import slugify


def test_basic():
    assert slugify("  Hola, Canción del Año! ") == "hola-cancion-del-ano"


def test_max_len():
    assert slugify("one two three four", max_len=9) == "one-two"
