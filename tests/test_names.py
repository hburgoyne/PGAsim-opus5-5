import pandas as pd

from pgasim.names import match


def test_nicknames_diacritics_suffixes_and_ambiguity():
    espn = pd.DataFrame(dict(player_id=["1", "2", "3", "4", "5", "6"],
                             name=["Matt McCarty", "Nicolai Højgaard", "Rasmus Højgaard",
                                   "Frankie Capan III", "Ben James", "Tom Kim"]))
    kalshi = pd.DataFrame(dict(ticker=["A", "B", "C", "D", "E", "F", "G"],
                               yes_sub_title=["Matthew McCarty", "Nicolai Hojgaard", "Rasmus Hojgaard",
                                              "Frankie Capan", "Benjamin James", "Joohyung Kim",
                                              "M.McCarty / M.Meissner"]))
    m = match(espn, kalshi)
    assert m == {"A": "1", "B": "2", "C": "3", "D": "4", "E": "5", "F": "6"}
