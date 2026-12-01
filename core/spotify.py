"""Read track / album / playlist names from public Spotify links (no API key needed).

Spotify audio can't be streamed, so the bot takes the song names from the public
embed page and searches them on YouTube.
"""
import json
import re

import aiohttp

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
LINK = re.compile(r"(?:open\.spotify\.com/(?:intl-[a-z]+/)?|spotify:)(track|playlist|album)[/:]([A-Za-z0-9]+)")
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)
MAX_TRACKS = 100


class SpotifyError(Exception):
    pass


def is_spotify(text: str) -> bool:
    return "spotify.com" in text or "spotify.link" in text or text.startswith("spotify:")


def _find_entity(node):
    """Find the dict holding the track list / track info, wherever Spotify put it."""
    if isinstance(node, dict):
        if isinstance(node.get("trackList"), list) and node["trackList"]:
            return node
        if node.get("type") == "track" and node.get("name") and isinstance(node.get("artists"), list):
            return node
        for v in node.values():
            found = _find_entity(v)
            if found:
                return found
    elif isinstance(node, list):
        for v in node:
            found = _find_entity(v)
            if found:
                return found
    return None


def parse(html: str):
    m = NEXT_DATA.search(html)
    if not m:
        raise SpotifyError("I couldn't read that Spotify link (Spotify may have changed its page).")
    entity = _find_entity(json.loads(m.group(1)))
    if not entity:
        raise SpotifyError("No songs found — the playlist may be private or empty.")
    label = entity.get("name") or entity.get("title") or "Spotify"
    tracks = []
    for t in entity.get("trackList") or []:
        title = (t.get("title") or "").replace("\xa0", " ").strip()
        artist = (t.get("subtitle") or "").replace("\xa0", " ").strip()
        if title:
            tracks.append(f"{title} - {artist}" if artist else title)
    if not tracks and entity.get("artists"):
        artists = ", ".join(a.get("name", "") for a in entity["artists"] if isinstance(a, dict))
        tracks = [f"{entity.get('name')} - {artists}".strip(" -")]
    if not tracks:
        raise SpotifyError("No songs found — the playlist may be private or empty.")
    return label, tracks[:MAX_TRACKS]


async def load(link: str):
    """Returns (name, ['Song - Artist', ...])."""
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                                     timeout=timeout) as session:
        if "spotify.link" in link or "spotify.app.link" in link:  # short share links
            async with session.get(link, allow_redirects=True) as r:
                link = str(r.url)
        m = LINK.search(link)
        if not m:
            raise SpotifyError("That doesn't look like a Spotify track, album or playlist link.")
        kind, sid = m.groups()
        try:
            async with session.get(f"https://open.spotify.com/embed/{kind}/{sid}") as r:
                if r.status != 200:
                    raise SpotifyError(f"Spotify answered with error {r.status}. Is the link public?")
                html = await r.text()
        except aiohttp.ClientError as e:
            raise SpotifyError(f"Couldn't reach Spotify: {e}")
    return parse(html)