import http.client
import json
import os
import re
import sys
import time
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


USER = "fokker"
API_URL = f"https://api.listenbrainz.org/1/user/{USER}/listens?count=3"
START_MARKER = '<!--START_LISTENBRAINZ_RECENT:{"rows": 3}-->'
END_MARKER = "<!--END_LISTENBRAINZ_RECENT-->"
README_PATH = "README.md"
MAX_ATTEMPTS = 4
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
BASE_RETRY_DELAY = 2.0
MAX_RETRY_DELAY = 60.0


def request_headers() -> Dict[str, str]:
    headers = {"User-Agent": "n6ufal-profile-readme/1.0"}
    token = os.environ.get("LISTENBRAINZ_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Token {token}"
    return headers


def server_retry_delay(error: HTTPError) -> float:
    if error.headers is None:
        return 0.0
    for name in ("Retry-After", "X-RateLimit-Reset-In"):
        value = error.headers.get(name)
        if not value:
            continue
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                continue
            return max(0.0, retry_at.timestamp() - time.time())
    return 0.0


def retry_delay(attempt: int, error: Exception) -> float:
    delay = BASE_RETRY_DELAY * (2 ** (attempt - 1))
    if isinstance(error, HTTPError):
        delay = max(delay, server_retry_delay(error))
    return min(delay, MAX_RETRY_DELAY)


def describe_http_error(error: HTTPError) -> str:
    message = f"HTTP {error.code} {error.reason}"
    try:
        body = error.read().decode("utf-8", errors="replace")
    except OSError:
        return message
    detail = " ".join(body.split())[:200]
    return f"{message}: {detail}" if detail else message


def fetch_listens() -> List[Dict[str, Any]]:
    last_error: Optional[Exception] = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        request = Request(API_URL, headers=request_headers())
        try:
            with urlopen(request, timeout=20) as response:
                payload = json.load(response).get("payload", {})
            break
        except HTTPError as error:
            if error.code == 401:
                raise RuntimeError(
                    "ListenBrainz rejected LISTENBRAINZ_TOKEN (HTTP 401). "
                    "Check the repository secret."
                ) from error
            if error.code not in RETRYABLE_STATUS or attempt == MAX_ATTEMPTS:
                raise RuntimeError(
                    f"Could not fetch ListenBrainz listens: {describe_http_error(error)}"
                ) from error
            last_error = error
        except (
            URLError,
            TimeoutError,
            json.JSONDecodeError,
            http.client.HTTPException,
            OSError,
        ) as error:
            if attempt == MAX_ATTEMPTS:
                raise RuntimeError(f"Could not fetch ListenBrainz listens: {error}") from error
            last_error = error

        assert last_error is not None
        delay = retry_delay(attempt, last_error)
        print(
            f"ListenBrainz request failed (attempt {attempt}/{MAX_ATTEMPTS}): "
            f"{last_error}; retrying in {delay:.1f}s",
            file=sys.stderr,
        )
        time.sleep(delay)
    else:
        raise RuntimeError(f"Could not fetch ListenBrainz listens: {last_error}")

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
