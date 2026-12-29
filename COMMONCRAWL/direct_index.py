import argparse
import gzip
import json
import re
import io
import sys

from functools import lru_cache
from urllib.parse import urlsplit

from warcio.archiveiterator import ArchiveIterator
import requests
from surt import surt
import trafilatura


# ==========================================
# CONFIGURATION
# ==========================================

BASE = "https://data.commoncrawl.org/cc-index/collections"
DATA = "https://data.commoncrawl.org"

PAGE_SIZE = 128 * 1024
MAX_BYTES = 8 * 1024 * 1024

DEFAULT_CRAWL = "CC-MAIN-2026-51"

SESSION = requests.Session()


# ==========================================
# DOWNLOAD HTML FROM WARC
# ==========================================

def download_html(capture):

    offset = int(capture["offset"])
    length = int(capture["length"])

    if offset < 0 or not 0 < length <= MAX_BYTES:
        raise ValueError("Invalid or oversized archive record")

    end = offset + length - 1
    span = f"{offset}-{end}"

    headers = {
        "Range": f"bytes={span}",
        "Accept-Encoding": "identity"
    }

    with SESSION.get(
        f"{DATA}/{capture['filename']}",
        headers=headers,
        timeout=60,
        stream=True
    ) as response:

        response.raise_for_status()

        if response.status_code != 206 or not response.headers.get(
            "Content-Range", ""
        ).startswith(f"bytes {span}/"):

            raise ValueError(
                "Server did not return the requested byte range"
            )

        compressed = response.raw.read(length + 1)

        if len(compressed) != length:
            raise ValueError("Incomplete archive record")

    for record in ArchiveIterator(io.BytesIO(compressed)):

        if record.rec_type == "response":

            html = record.content_stream().read(MAX_BYTES + 1)

            if len(html) > MAX_BYTES:
                raise ValueError("Oversized webpage")

            return html

    raise ValueError("No HTTP response inside the WARC record")


# ==========================================
# HTTP BYTE-RANGE REQUEST
# ==========================================

def get_range(url, offset, length):

    end = offset + length - 1

    headers = {
        "Range": f"bytes={offset}-{end}",
        "Accept-Encoding": "identity"
    }

    with SESSION.get(
        url,
        headers=headers,
        stream=True,
        timeout=60
    ) as response:

        response.raise_for_status()

        match = re.fullmatch(
            r"bytes (\d+)-(\d+)/(\d+)",
            response.headers.get("Content-Range", "")
        )

        if response.status_code != 206 or not match:
            raise ValueError("Expected a valid HTTP 206 range response")

        start, actual_end, total = map(int, match.groups())

        if start != offset or actual_end != min(end, total - 1):
            raise ValueError("Incorrect byte range")

        expected_length = actual_end - start + 1

        data = response.raw.read(expected_length)

        if len(data) != expected_length:
            raise ValueError("Incomplete index download")

        return data, total


# ==========================================
# SEARCH STATIC CDXJ INDEX
# ==========================================

def find_capture_direct(
    url,
    crawl=DEFAULT_CRAWL,
    debug=False
):

    if not re.fullmatch(r"CC-MAIN-\d{4}-\d{2}", crawl):
        raise ValueError("Invalid crawl ID")

    parsed = urlsplit(url)

    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or "*" in url
    ):
        raise ValueError("Supply an exact public article URL")

    # Convert the URL into a SURT key.
    target = surt(url).encode("utf-8")

    # Extract the domain portion of the SURT.
    domain_prefix = target.split(b")", 1)[0] + b")/"

    lower = target + b" "
    upper = target + b"!"

    base = f"{BASE}/{crawl}/indexes/"
    summary = base + "cluster.idx"

    print(f"Collection: {crawl}", file=sys.stderr)

    debug_urls = set()
    checked_blocks = set()

    # ======================================
    # CACHE INDEX PAGES
    # ======================================

    @lru_cache(maxsize=32)
    def page(number):

        return get_range(
            summary,
            number * PAGE_SIZE,
            PAGE_SIZE
        )

    _, total = page(0)

    last = (total - 1) // PAGE_SIZE

    # ======================================
    # FIND FIRST COMPLETE KEY
    # ======================================

    def first_key(number):

        raw, _ = page(number)

        lines = raw.split(b"\n")

        start = 1 if number else 0

        if len(lines) <= start + 1:
            return None

        return lines[start].split(b"\t", 1)[0]

    # ======================================
    # BINARY SEARCH
    # ======================================

    lo, hi = 0, last + 1

    while lo < hi:

        mid = (lo + hi) // 2

        key = first_key(mid)

        if key is not None and key <= lower:
            lo = mid + 1
        else:
            hi = mid

    selected = max(0, lo - 1)

    print(
        f"SURT: {target.decode()} | "
        f"index page: {selected}",
        file=sys.stderr
    )

    # ======================================
    # INSPECT A CDXJ INDEX BLOCK
    # ======================================

    def inspect_block(candidate):

        _, filename, offset, length, *_ = (
            candidate.decode().split("\t")
        )

        if not re.fullmatch(r"cdx-\d+\.gz", filename):
            raise ValueError("Unexpected index filename")

        offset = int(offset)
        length = int(length)

        if offset < 0 or not 0 < length <= MAX_BYTES:
            raise ValueError("Unexpected index block size")

        block_id = (filename, offset, length)

        # Avoid downloading the same block twice.
        if block_id in checked_blocks:
            return None

        if len(checked_blocks) >= 20:
            raise ValueError("Stopped after 20 index blocks")

        checked_blocks.add(block_id)

        if debug:
            print(
                f"\n[INDEX BLOCK] {filename} | "
                f"Offset: {offset} | "
                f"Length: {length}",
                file=sys.stderr
            )

        block, _ = get_range(
            base + filename,
            offset,
            length
        )

        decompressed = gzip.decompress(block)

        for entry in decompressed.splitlines():

            parts = entry.split(b" ", 2)

            if len(parts) != 3:
                continue

            url_key = parts[0]
            timestamp = parts[1].decode()

            row = json.loads(parts[2])

            row.setdefault("timestamp", timestamp)

            # Show nearby archived URLs from the same domain.
            if debug and url_key.startswith(domain_prefix):

                archived_url = row.get("url")

                if (
                    archived_url
                    and archived_url not in debug_urls
                    and len(debug_urls) < 30
                ):

                    debug_urls.add(archived_url)

                    print(
                        f"[ARCHIVED URL] {archived_url} | "
                        f"Status: {row.get('status')} | "
                        f"MIME: {row.get('mime')} | "
                        f"Timestamp: {timestamp}",
                        file=sys.stderr
                    )

            # Ignore nonmatching URLs.
            if url_key != target:
                continue

            # Display exact-match metadata.
            if debug:

                print(
                    "\n[EXACT MATCH]",
                    file=sys.stderr
                )

                print(
                    json.dumps(row, indent=2),
                    file=sys.stderr
                )

            # Accept successful HTML captures.
            if (
                row.get("status") == "200"
                and row.get("mime") == "text/html"
            ):

                print(
                    f"Found capture in {filename}",
                    file=sys.stderr
                )

                return row

            if debug:
                print(
                    "[SKIPPED] Capture does not satisfy "
                    "status or MIME requirements.",
                    file=sys.stderr
                )

        return None

    # ======================================
    # SEARCH SELECTED INDEX PAGES
    # ======================================

    previous = None
    pending = b""

    for number in range(
        selected,
        min(last + 1, selected + 8)
    ):

        raw, _ = page(number)

        # Skip an incomplete initial line.
        if number == selected and number:
            raw = raw.partition(b"\n")[2]

        lines = (pending + raw).split(b"\n")

        pending = lines.pop()

        if number == last and pending:
            lines.append(pending)

        for line in lines:

            if not line:
                continue

            key = line.split(b"\t", 1)[0]

            if key < lower:

                previous = line
                continue

            candidates = []

            if previous is not None:

                candidates.append(previous)
                previous = None

            if key < upper:
                candidates.append(line)

            for candidate in candidates:

                capture = inspect_block(candidate)

                if capture is not None:
                    return capture

            if key >= upper:

                if debug:

                    print(
                        f"\nSearch finished. "
                        f"Blocks checked: {len(checked_blocks)}",
                        file=sys.stderr
                    )

                return None

    # ======================================
    # HANDLE END OF INDEX FILE
    # ======================================

    if number == last and previous:

        capture = inspect_block(previous)

        if capture is not None:
            return capture

    if number != last:
        raise ValueError("Search stopped at index page limit")

    return None


# ==========================================
# MAIN PROGRAM
# ==========================================

if __name__ == "__main__":

    parser = argparse.ArgumentParser(
        description="Search Common Crawl's static CDXJ index"
    )

    parser.add_argument("url")

    parser.add_argument(
        "--crawl",
        default=DEFAULT_CRAWL
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="Display nearby archived URLs and capture metadata"
    )

    args = parser.parse_args()

    try:

        capture = find_capture_direct(
            args.url,
            args.crawl,
            args.debug
        )

        if capture is None:

            print(
                "No successful HTML capture in this collection."
            )

        else:

            html = download_html(capture)

            text = trafilatura.extract(html) or ""

            result = {
                "url": capture["url"],
                "captured_at": capture["timestamp"],
                "source": "common_crawl",
                "collection": args.crawl,
                "text": text
            }

            print(json.dumps(
                result,
                indent=2,
                ensure_ascii=True
            ))

    except (
        requests.RequestException,
        ValueError,
        OSError
    ) as exc:

        parser.exit(
            1,
            f"Archive request failed: {exc}\n"
        )
