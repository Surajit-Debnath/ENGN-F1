from fetch_article import download_html
import trafilatura

capture = {
    "url": "https://example.com/",
    "filename": (
        "crawl-data/CC-MAIN-2026-51/segments/"
        "1796106874220.62/warc/"
        "CC-MAIN-20261201074856-20261201104856-00162.warc.gz"
    ),
    "offset": "198631128",
    "length": "997"
}

html = download_html(capture)
article = trafilatura.extract(html)

print(article)