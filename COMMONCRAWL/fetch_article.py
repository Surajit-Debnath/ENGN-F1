import argparse
import io
import json
from urllib.parse import urlsplit
import requests
import trafilatura
from warcio.archiveiterator import ArchiveIterator

INDEX = "https://index.commoncrawl.org"
DATA = "https://data.commoncrawl.org"
MAX_BYTES = 8 * 1024 * 1024


def find_capture(url, crawl=None):
    if crawl is None:
        response = requests.get(
            f"{INDEX}/collinfo.json",
            timeout=30
        )
        response.raise_for_status()
        crawl = response.json()[0]["id"]
    parsed = urlsplit(url)

    query_url = parsed.netloc

    if parsed.path != "/":
        query_url += parsed.path

    if parsed.query:
        query_url += "?" + parsed.query
    response = requests.get(
        f"{INDEX}/{crawl}-index",
        params={
            "url": query_url,
            "output": "json",
            "limit": 1
        },
        timeout=90
    )
    print("CDX Request:", response.url)
    print("CDX Status:", response.status_code)
    if response.status_code == 404:
        return None

    response.raise_for_status()

    for line in response.text.splitlines():
        if line.strip():
            capture = json.loads(line)

            if capture.get("status") == "200":
                return capture

    return None


def download_html(capture):
    offset = int(capture["offset"])
    length = int(capture["length"])
    if offset < 0 or not 0 < length <= MAX_BYTES:
        raise ValueError("Invalid or oversized archive record")

    end = offset + length - 1
    span = f"{offset}-{end}"
    headers = {"Range": f"bytes={span}", "Accept-Encoding": "identity"}

    with requests.get(
        f"{DATA}/{capture['filename']}",
        headers=headers,
        timeout=60,
        stream=True,
    ) as response:
        response.raise_for_status()
        if response.status_code != 206 or not response.headers.get(
            "Content-Range", ""
        ).startswith(f"bytes {span}/"):
            raise ValueError("Server did not return the requested byte range")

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


def fetch_article(url, crawl=None):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or "*" in url:
        raise ValueError("Supply a public, exact HTTP(S) article URL")

    capture = find_capture(url, crawl)
    if capture is None:
        return None

    html = download_html(capture)
    body = trafilatura.extract(html) or ""

    return {
        "url": capture["url"],
        "captured_at": capture["timestamp"],
        "source": "common_crawl",
        "text": body,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--crawl", help="Select a collection, e.g. CC-MAIN-2026-51")
    args = parser.parse_args()

    try:
        article = fetch_article(args.url, args.crawl)
        if article is None:
            print("No capture found in the selected collection.")
        else:
            print(json.dumps(article, indent=2, ensure_ascii=True))
            if not article["text"]:
                print("The archived page contained no extractable text.")
    except (requests.RequestException, ValueError) as error:
        parser.exit(1, f"Archive request failed: {error}\n")
