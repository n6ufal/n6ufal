import json
import re
import sys
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


USER = "fokker"
API_URL = f"https://api.listenbrainz.org/1/user/{USER}/listens?count=3"
START_MARKER = '<!--START_LISTENBRAINZ_RECENT:{"rows": 3}-->'
END_MARKER = "<!--END_LISTENBRAINZ_RECENT-->"
README_PATH = "README.md"


def fetch_listens() -> List[Dict[str, Any]]:
    request = Request(API_URL, headers={"User-Agent": "n6ufal-profile-readme/1.0"})
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.load(response).get("payload", {})
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not fetch ListenBrainz listens: {error}") from error

    listens = payload.get("listens")
    if not isinstance(listens, list) or not listens:
        raise RuntimeError(f"ListenBrainz returned no listens for user {USER}")
    return listens[:3]


def markdown_text(value: str) -> str:
    for char in ("`", "*", "_", "[", "]"):
        value = value.replace(char, f"\\{char}")
    return value


def track_url(metadata: Dict[str, Any]) -> Optional[str]:
    additional = metadata.get("additional_info", {})
    mapping = metadata.get("mbid_mapping", {})

    for candidate in (additional.get("origin_url"), additional.get("spotify_id")):
        if isinstance(candidate, str) and candidate.startswith("https://"):
            return candidate

    for relation in mapping.get("url_rels", []):
        candidate = relation.get("url") if isinstance(relation, dict) else None
        if isinstance(candidate, str) and candidate.startswith("https://"):
            return candidate

    recording_mbid = mapping.get("recording_mbid")
    if isinstance(recording_mbid, str) and recording_mbid:
        return f"https://musicbrainz.org/recording/{quote(recording_mbid, safe='')}"
    return None


def format_listen(listen: Dict[str, Any]) -> Optional[str]:
    metadata = listen.get("track_metadata", {})
    title = metadata.get("track_name") or metadata.get("mbid_mapping", {}).get("recording_name")
    artist = metadata.get("artist_name")
    if not artist:
        artists = metadata.get("additional_info", {}).get("artist_names", [])
        artist = artists[0] if artists else None
    if not isinstance(title, str) or not title or not isinstance(artist, str) or not artist:
        return None

    safe_title = markdown_text(title)
    url = track_url(metadata)
    display_title = f"[{safe_title}]({quote(url, safe=':/?&=%#@+,-._~')})" if url else safe_title
    return f"> ∙ **{display_title}** - {markdown_text(artist)}<br/>"


def update_readme(listens: List[Dict[str, Any]]) -> None:
    try:
        with open(README_PATH, "r", encoding="utf-8") as readme:
            content = readme.read()
    except OSError as error:
        raise RuntimeError(f"Could not read {README_PATH}: {error}") from error

    block = "\n".join(line for line in (format_listen(listen) for listen in listens) if line)
    if not block:
        raise RuntimeError("ListenBrainz returned listens without usable track details")

    pattern = re.compile(re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER), re.DOTALL)
    replacement = f"{START_MARKER}\n{block}\n{END_MARKER}"
    updated, count = pattern.subn(replacement, content)
    if count != 1:
        raise RuntimeError(f"Expected one ListenBrainz section in {README_PATH}, found {count}")

    if updated != content:
        try:
            with open(README_PATH, "w", encoding="utf-8") as readme:
                readme.write(updated)
        except OSError as error:
            raise RuntimeError(f"Could not update {README_PATH}: {error}") from error


def main() -> int:
    try:
        update_readme(fetch_listens())
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
