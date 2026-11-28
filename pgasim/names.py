"""Matching player names between ESPN and Kalshi.

ESPN and Kalshi differ in nicknames (Matt / Matthew, Cam / Cameron), Nordic letters (ø, å, æ),
suffixes (III, Jr.) and initials (K.H. Lee). Matching goes from strict to loose and only accepts
a looser match when it is unambiguous on both sides:
  1. full normalised name
  2. last name + first initial
  3. last name alone, only when the first initials agree (a Kalshi player who is not in the
     field must not take a namesake's id: "Masanori Kobayashi" vs "Taiga Kobayashi")
  4. first initial + any surname token (Spanish compound surnames: Kalshi "Ivan Cantero
     Gutierrez" vs ESPN "Ivan Cantero")
"""
from __future__ import annotations

import re
import unicodedata

import pandas as pd

_TRANS = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "Ae", "å": "a", "Å": "A", "ß": "ss",
                        "ð": "d", "þ": "th", "ł": "l", "Ł": "L", "đ": "d"})
_SUFFIX = {"jr", "sr", "ii", "iii", "iv"}
# first names a player is listed under that share no initial with the other source's
_ALIAS = {"joohyung": "tom"}


def tokens(name: str) -> list[str]:
    s = str(name).translate(_TRANS)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'`]", "", s)
    t = [w for w in re.split(r"[^a-z]+", s) if w and w not in _SUFFIX]
    if t:
        t[0] = _ALIAS.get(t[0], t[0])
    return t


def keys(name: str) -> tuple[str, str, str]:
    t = tokens(name)
    if not t:
        return "", "", ""
    last = t[-1]
    return "".join(t), f"{t[0][0]}:{last}", last


def _initial(name: str) -> str:
    t = tokens(name)
    return t[0][0] if t else ""


def _surname_keys(name: str) -> set[str]:
    t = tokens(name)
    return {f"{t[0][0]}:{x}" for x in t[1:]} if len(t) >= 2 else set()


def match(espn: pd.DataFrame, kalshi: pd.DataFrame, espn_name="name", kalshi_name="yes_sub_title",
          espn_id="player_id", kalshi_id="ticker") -> dict:
    """kalshi id -> espn id. Pair markets (names with '/') are ignored."""
    e = espn[[espn_id, espn_name]].drop_duplicates(espn_id)
    k = kalshi[[kalshi_id, kalshi_name]].drop_duplicates(kalshi_id)
    k = k[~k[kalshi_name].astype(str).str.contains("/")]
    ek = {lvl: {} for lvl in range(3)}
    for pid, nm in zip(e[espn_id], e[espn_name]):
        for lvl, key in enumerate(keys(nm)):
            ek[lvl].setdefault(key, []).append(pid)
    kk = {lvl: {} for lvl in range(3)}
    for tid, nm in zip(k[kalshi_id], k[kalshi_name]):
        for lvl, key in enumerate(keys(nm)):
            kk[lvl].setdefault(key, []).append(tid)
    ename = dict(zip(e[espn_id], e[espn_name]))
    out, used = {}, set()
    for lvl in range(3):
        for tid, nm in zip(k[kalshi_id], k[kalshi_name]):
            if tid in out:
                continue
            key = keys(nm)[lvl]
            cand = [p for p in ek[lvl].get(key, []) if p not in used]
            if lvl == 2:
                cand = [p for p in cand if _initial(ename[p]) == _initial(nm)]
            if key and len(cand) == 1 and len(kk[lvl].get(key, [])) == 1:
                out[tid] = cand[0]
                used.add(cand[0])
    # level 4: compound surnames, unambiguous on both sides among the still unmatched
    left_e = {p: _surname_keys(ename[p]) for p in e[espn_id] if p not in used}
    left_k = {t: _surname_keys(nm) for t, nm in zip(k[kalshi_id], k[kalshi_name]) if t not in out}
    for tid, ks in left_k.items():
        cand = [p for p, es in left_e.items() if ks & es]
        if len(cand) == 1 and sum(bool(left_e[cand[0]] & o) for o in left_k.values()) == 1:
            out[tid] = cand[0]
    return out
