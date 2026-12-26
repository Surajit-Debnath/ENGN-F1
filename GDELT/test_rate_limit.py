import requests
import json
import random
import logging
import time
import sys

from pathlib import Path
from datetime import datetime


# ==========================================
# IMPORT SHARED QUERIES
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent

sys.path.insert(0, str(ROOT_DIR))

from queries import QUERIES


# ==========================================
# CONFIGURATION
# ==========================================

URL = "https://api.gdeltproject.org/api/v2/doc/doc"

MAX_RECORDS = 10
TIMESPAN = "24h"
REQUEST_INTERVAL = 10

USE_TEST_QUERIES = True

TEST_QUERIES = [
    "India",
    "Technology",
    "Economy",
    "Climate",
    "Government"
]


# ==========================================
# CREATE EXPERIMENT DIRECTORY
# ==========================================

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

OUTPUT_DIR = BASE_DIR / "data" / f"experiment_{timestamp}"

RESPONSE_DIR = OUTPUT_DIR / "responses"

RESPONSE_DIR.mkdir(parents=True, exist_ok=True)


# ==========================================
# LOGGING CONFIGURATION
# ==========================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s",
    handlers=[
        logging.FileHandler(
            OUTPUT_DIR / "experiment.log",
            encoding="utf-8"
        ),
        logging.StreamHandler()
    ]
)


# ==========================================
# STATISTICS
# ==========================================

request_count = 0

successful_requests = 0
failed_requests = 0

http_200_responses = 0
empty_json_responses = 0
empty_article_lists = 0
invalid_json_responses = 0

total_articles = 0
total_bytes = 0
invalid_urls = 0

unique_urls = set()
unique_publishers = set()
unique_countries = set()
unique_languages = set()

response_times = []

query_statistics = []

error_details = None
stop_reason = None

start_time = time.perf_counter()
last_request_time = None


# ==========================================
# QUERY SELECTION
# ==========================================

if USE_TEST_QUERIES:

    queries = TEST_QUERIES.copy()

else:

    queries = list(dict.fromkeys(
        query.strip()
        for query in QUERIES
        if query.strip()
    ))

    random.Random(42).shuffle(queries)


if not queries:
    raise SystemExit("No queries available")


# ==========================================
# SAVE JSON
# ==========================================

def save_json(filename, data):

    with open(
        filename,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            data,
            file,
            indent=4,
            ensure_ascii=False
        )


# ==========================================
# CALCULATE STATISTICS
# ==========================================

def get_statistics():

    elapsed = time.perf_counter() - start_time

    valid_articles = total_articles - invalid_urls

    duplicate_articles = (
        valid_articles - len(unique_urls)
    )

    return {

        "source": "GDELT DOC API",

        "experiment_timestamp": timestamp,

        "total_queries_available": len(queries),

        "total_requests_attempted": request_count,

        "successful_requests": successful_requests,

        "failed_requests": failed_requests,

        "http_200_responses": http_200_responses,

        "empty_json_responses": empty_json_responses,

        "empty_article_lists": empty_article_lists,

        "invalid_json_responses": invalid_json_responses,

        "total_articles": total_articles,

        "unique_articles": len(unique_urls),

        "duplicate_articles": duplicate_articles,

        "invalid_urls": invalid_urls,

        "unique_publishers": len(unique_publishers),

        "unique_countries": len(unique_countries),

        "unique_languages": len(unique_languages),

        "duplicate_percentage": round(
            duplicate_articles / valid_articles * 100,
            2
        ) if valid_articles else 0,

        "success_percentage": round(
            successful_requests / request_count * 100,
            2
        ) if request_count else 0,

        "total_data_bytes": total_bytes,

        "total_data_mb": round(
            total_bytes / 1000000,
            6
        ),

        "average_articles_per_request": round(
            total_articles / request_count,
            2
        ) if request_count else 0,

        "average_response_time_ms": round(
            sum(response_times) / len(response_times),
            2
        ) if response_times else None,

        "minimum_response_time_ms": round(
            min(response_times),
            2
        ) if response_times else None,

        "maximum_response_time_ms": round(
            max(response_times),
            2
        ) if response_times else None,

        "requests_per_second": round(
            request_count / elapsed,
            3
        ) if elapsed else 0,

        "articles_per_second": round(
            total_articles / elapsed,
            2
        ) if elapsed else 0,

        "execution_time_seconds": round(
            elapsed,
            2
        ),

        "request_interval_seconds": REQUEST_INTERVAL,

        "maximum_records": MAX_RECORDS,

        "timespan": TIMESPAN,

        "stop_reason": stop_reason,

        "error_details": error_details
    }


# ==========================================
# UPDATE LIVE STATISTICS
# ==========================================

def update_live_stats():

    save_json(
        OUTPUT_DIR / "live_stats.json",
        get_statistics()
    )

    save_json(
        OUTPUT_DIR / "query_statistics.json",
        query_statistics
    )


# ==========================================
# START EXPERIMENT
# ==========================================

session = requests.Session()

session.headers.update({
    "User-Agent": "GDELT-Research-Experiment/1.0",
    "Accept": "application/json"
})


logging.info("=" * 70)

logging.info("GDELT RATE LIMIT EXPERIMENT STARTED")

logging.info(f"Available queries: {len(queries)}")

logging.info(f"Maximum records: {MAX_RECORDS}")

logging.info(f"Request interval: {REQUEST_INTERVAL}s")

logging.info(f"Time span: {TIMESPAN}")

logging.info(f"Test mode: {USE_TEST_QUERIES}")

logging.info("=" * 70)


try:

    for query in queries:

        # ==================================
        # MAINTAIN REQUEST INTERVAL
        # ==================================

        if last_request_time is not None:

            elapsed = (
                time.perf_counter() - last_request_time
            )

            waiting_time = max(
                0,
                REQUEST_INTERVAL - elapsed
            )

            if waiting_time > 0:

                logging.info(
                    f"Waiting {waiting_time:.2f} seconds..."
                )

                time.sleep(waiting_time)

        request_count += 1

        params = {
            "query": query,
            "mode": "artlist",
            "format": "json",
            "maxrecords": MAX_RECORDS,
            "timespan": TIMESPAN,
            "sort": "datedesc"
        }

        logging.info(
            f"REQUEST #{request_count} | Query: {query}"
        )

        request_start = time.perf_counter()

        actual_interval = (
            round(request_start - last_request_time, 3)
            if last_request_time is not None
            else None
        )

        last_request_time = request_start

        # ==================================
        # SEND REQUEST
        # ==================================

        response = session.get(
            URL,
            params=params,
            timeout=(30, 120),
            allow_redirects=False
        )

        latency = (
            time.perf_counter() - request_start
        ) * 1000

        response_times.append(latency)

        response_size = len(response.content)

        total_bytes += response_size

        logging.info(
            f"HTTP Status: {response.status_code}"
        )

        logging.info(
            f"Response time: {latency:.2f} ms"
        )

        logging.info(
            f"Response size: {response_size} bytes"
        )

        logging.info(
            f"Request URL: {response.url}"
        )

        # ==================================
        # PARSE RESPONSE
        # ==================================

        try:

            data = response.json()
            valid_json = True

        except ValueError:

            data = None
            valid_json = False
            invalid_json_responses += 1

        # ==================================
        # SAVE COMPLETE RESPONSE
        # ==================================

        response_record = {

            "request_number": request_count,

            "query": query,

            "timestamp": datetime.now().isoformat(),

            "request_url": response.url,

            "http_status": response.status_code,

            "response_time_ms": round(latency, 2),

            "request_interval_seconds": actual_interval,

            "response_size_bytes": response_size,

            "response_headers": dict(response.headers),

            "valid_json": valid_json,

            "response": (
                data if valid_json else response.text
            )
        }

        save_json(
            RESPONSE_DIR / f"request_{request_count:04d}.json",
            response_record
        )

        query_record = {

            "request_number": request_count,

            "query": query,

            "http_status": response.status_code,

            "response_time_ms": round(latency, 2),

            "response_size_bytes": response_size,

            "articles_received": 0,

            "new_unique_articles": 0,

            "status": None
        }

        # ==================================
        # HANDLE HTTP ERRORS
        # ==================================

        if response.status_code != 200:

            failed_requests += 1

            if response.status_code == 429:

                stop_reason = "RATE_LIMITED"

            elif response.status_code == 503:

                stop_reason = "SERVICE_UNAVAILABLE"

            elif response.status_code == 403:

                stop_reason = "ACCESS_FORBIDDEN"

            elif response.status_code == 400:

                stop_reason = "BAD_REQUEST"

            elif response.status_code == 502:

                stop_reason = "BAD_GATEWAY"

            elif response.status_code == 504:

                stop_reason = "GATEWAY_TIMEOUT"

            else:

                stop_reason = "HTTP_ERROR"

            error_details = {

                "request_number": request_count,

                "query": query,

                "http_status": response.status_code,

                "error_message": response.text[:2000],

                "retry_after": response.headers.get(
                    "Retry-After"
                ),

                "stop_reason": stop_reason
            }

            query_record["status"] = stop_reason

            query_statistics.append(query_record)

            logging.error("=" * 70)

            logging.error(
                f"ERROR AT REQUEST #{request_count}"
            )

            logging.error(
                f"HTTP STATUS: {response.status_code}"
            )

            logging.error(
                f"MESSAGE: {response.text[:1000]}"
            )

            logging.error(
                f"STOP REASON: {stop_reason}"
            )

            logging.error("=" * 70)

            save_json(
                OUTPUT_DIR / "error.json",
                error_details
            )

            break

        http_200_responses += 1

        # ==================================
        # HANDLE EMPTY JSON OBJECT {}
        # ==================================

        if data == {}:

            empty_json_responses += 1

            query_record["status"] = "EMPTY_JSON"

            query_statistics.append(query_record)

            logging.warning(
                f"REQUEST #{request_count} | "
                f"HTTP 200 | Empty JSON object"
            )

            logging.warning(
                "Moving to next query..."
            )

            update_live_stats()

            continue

        # ==================================
        # HANDLE INVALID JSON
        # ==================================

        if not valid_json:

            failed_requests += 1

            stop_reason = "INVALID_JSON"

            error_details = {

                "request_number": request_count,

                "query": query,

                "http_status": response.status_code,

                "message": response.text[:2000]
            }

            query_record["status"] = stop_reason

            query_statistics.append(query_record)

            logging.error(
                f"Invalid JSON: {response.text[:500]}"
            )

            save_json(
                OUTPUT_DIR / "error.json",
                error_details
            )

            break

        # ==================================
        # HANDLE UNEXPECTED RESPONSE
        # ==================================

        if (
            not isinstance(data, dict)
            or not isinstance(data.get("articles"), list)
        ):

            failed_requests += 1

            stop_reason = "UNEXPECTED_RESPONSE"

            error_details = {

                "request_number": request_count,

                "query": query,

                "http_status": response.status_code,

                "message": response.text[:2000]
            }

            query_record["status"] = stop_reason

            query_statistics.append(query_record)

            logging.error(
                "Unexpected response structure"
            )

            save_json(
                OUTPUT_DIR / "error.json",
                error_details
            )

            break

        articles = data["articles"]

        # ==================================
        # HANDLE EMPTY ARTICLE LIST
        # ==================================

        if not articles:

            empty_article_lists += 1

            query_record["status"] = "EMPTY_ARTICLE_LIST"

            query_statistics.append(query_record)

            logging.warning(
                f"REQUEST #{request_count} | "
                "No matching articles found"
            )

            update_live_stats()

            continue

        # ==================================
        # SUCCESSFUL RESPONSE
        # ==================================

        successful_requests += 1

        total_articles += len(articles)

        previous_unique = len(unique_urls)

        for article in articles:

            if not isinstance(article, dict):

                invalid_urls += 1
                continue

            article_url = article.get("url")

            publisher = article.get("domain")

            country = article.get("sourcecountry")

            language = article.get("language")

            if article_url:

                unique_urls.add(article_url)

            else:

                invalid_urls += 1

            if publisher:

                unique_publishers.add(publisher)

            if country:

                unique_countries.add(country)

            if language:

                unique_languages.add(language)

        new_articles = (
            len(unique_urls) - previous_unique
        )

        query_record["status"] = "SUCCESS"

        query_record["articles_received"] = len(articles)

        query_record["new_unique_articles"] = new_articles

        query_statistics.append(query_record)

        # ==================================
        # DISPLAY LIVE STATISTICS
        # ==================================

        logging.info(
            f"RESPONSE #{request_count} | "
            f"HTTP: {response.status_code} | "
            f"Received: {len(articles)} | "
            f"New: {new_articles}"
        )

        logging.info(
            f"Total articles: {total_articles} | "
            f"Unique: {len(unique_urls)}"
        )

        logging.info(
            f"Publishers: {len(unique_publishers)} | "
            f"Countries: {len(unique_countries)} | "
            f"Languages: {len(unique_languages)}"
        )

        logging.info(
            f"Empty JSON responses: {empty_json_responses}"
        )

        logging.info(
            f"Empty article lists: {empty_article_lists}"
        )

        logging.info("-" * 70)

        update_live_stats()

    else:

        stop_reason = "QUERIES_COMPLETED"


# ==========================================
# NETWORK ERROR
# ==========================================

except requests.RequestException as error:

    failed_requests += 1

    stop_reason = "NETWORK_ERROR"

    error_details = {

        "request_number": request_count,

        "query": query,

        "error_type": type(error).__name__,

        "message": str(error),

        "elapsed_ms": round(
            (time.perf_counter() - request_start) * 1000,
            2
        )
    }

    query_statistics.append({

        "request_number": request_count,

        "query": query,

        "status": "NETWORK_ERROR",

        "error": str(error)
    })

    logging.error(error_details)

    save_json(
        OUTPUT_DIR / "error.json",
        error_details
    )


# ==========================================
# MANUAL TERMINATION
# ==========================================

except KeyboardInterrupt:

    stop_reason = "MANUAL_STOP"

    logging.info(
        "Experiment stopped manually."
    )


# ==========================================
# FINAL REPORT
# ==========================================

finally:

    session.close()

    statistics = get_statistics()

    save_json(
        OUTPUT_DIR / "summary.json",
        statistics
    )

    save_json(
        OUTPUT_DIR / "live_stats.json",
        statistics
    )

    save_json(
        OUTPUT_DIR / "query_statistics.json",
        query_statistics
    )

    save_json(
        OUTPUT_DIR / "unique_urls.json",
        sorted(unique_urls)
    )

    save_json(
        OUTPUT_DIR / "publishers.json",
        sorted(unique_publishers)
    )

    save_json(
        OUTPUT_DIR / "countries.json",
        sorted(unique_countries)
    )

    save_json(
        OUTPUT_DIR / "languages.json",
        sorted(unique_languages)
    )

    logging.info("=" * 70)

    logging.info("FINAL EXPERIMENT STATISTICS")

    logging.info("=" * 70)

    for key, value in statistics.items():

        logging.info(f"{key}: {value}")

    logging.info("=" * 70)

    logging.info(
        f"Results saved in: {OUTPUT_DIR}"
    )