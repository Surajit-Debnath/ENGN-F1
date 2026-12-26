import requests
import time
import re
import json
import random
import logging
import itertools

from pathlib import Path
from datetime import datetime
from queries import QUERIES


from dotenv import dotenv_values

# ==========================================
# CONFIGURATION
# ==========================================

ENV_PATH = Path(__file__).resolve().parent / ".env"

config = dotenv_values(ENV_PATH, encoding="utf-8-sig", interpolate=False)
names = sorted(
    (name for name in config if re.fullmatch(r"NEWSAPI_KEY_[1-9][0-9]*", name)),
    key=lambda name: int(name.rsplit("_", 1)[1])
)
credentials = {}
for name in names:
    value = (config[name] or "").strip()
    if value:
        credentials.setdefault(value, name)

if not credentials:
    raise SystemExit("Add NEWSAPI_KEY_1 to .env beside this script.")

API_KEYS = list(credentials)


def redact(text):
    for secret in API_KEYS:
        text = text.replace(secret, "[REDACTED]")
    return text


def redact_fields(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_fields(v) for v in value]
    if isinstance(value, dict):
        return {redact(k): redact_fields(v) for k, v in value.items()}
    return value


print(f"Loaded {len(API_KEYS)} credentials")

URL = "https://newsapi.org/v2/everything"

PAGE_SIZE = 100

current_key_index = 0

API_KEY = API_KEYS[current_key_index]

HEADERS = {
    "X-Api-Key": API_KEY
}

# ==========================================
# CREATE EXPERIMENT DIRECTORY
# ==========================================

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

OUTPUT_DIR = Path("data") / f"experiment_{timestamp}"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

RESPONSE_DIR = OUTPUT_DIR / "responses"

RESPONSE_DIR.mkdir(exist_ok=True)


# ==========================================
# LOGGING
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

total_articles = 0
total_bytes = 0
invalid_urls = 0

unique_urls = set()
unique_sources = set()

response_times = []

error_details = None
stop_reason = None

start_time = time.perf_counter()


# ==========================================
# QUERY GENERATION
# ==========================================

queries = list(QUERIES)
if not queries:
    raise SystemExit("QUERIES cannot be empty.")

random.shuffle(queries)

query_generator = itertools.cycle(queries)


# ==========================================
# SAVE JSON
# ==========================================

def save_json(filename, data):

    with open(filename, "w", encoding="utf-8") as file:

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

    duplicate_articles = valid_articles - len(unique_urls)

    return {

        "total_requests_attempted": request_count,

        "successful_requests": successful_requests,

        "failed_requests": failed_requests,

        "total_articles": total_articles,

        "unique_articles": len(unique_urls),

        "duplicate_articles": duplicate_articles,

        "invalid_urls": invalid_urls,

        "unique_publishers": len(unique_sources),

        "duplicate_percentage": round(
            duplicate_articles / valid_articles * 100, 2
        ) if valid_articles else 0,

        "total_data_mb": round(
            total_bytes / 1000000, 3
        ),

        "average_response_time_ms": round(
            sum(response_times) / len(response_times), 2
        ) if response_times else 0,

        "minimum_response_time_ms": round(
            min(response_times), 2
        ) if response_times else 0,

        "maximum_response_time_ms": round(
            max(response_times), 2
        ) if response_times else 0,

        "requests_per_second": round(
            request_count / elapsed, 2
        ) if elapsed else 0,

        "articles_per_second": round(
            total_articles / elapsed, 2
        ) if elapsed else 0,

        "execution_time_seconds": round(
            elapsed, 2
        ),

        "stop_reason": stop_reason,

        "error_details": error_details
    }


# ==========================================
# START EXPERIMENT
# ==========================================

session = requests.Session()

session.headers.update(HEADERS)

logging.info("=" * 70)
logging.info("NEWSAPI CONTINUOUS EXPERIMENT STARTED")
logging.info(f"Available queries: {len(queries)}")
logging.info(f"Page size: {PAGE_SIZE}")
logging.info("Maximum requests: No local maximum")
logging.info("=" * 70)


query = next(query_generator)
try:

    while True:

        request_count += 1

        params = {
            "q": query,
            "pageSize": PAGE_SIZE,
            "page": 1,
            "sortBy": "publishedAt"
        }

        logging.info(
            f"REQUEST #{request_count} | {credentials[API_KEY]} | Query: {query}"
        )

        request_start = time.perf_counter()

        response = session.get(
            URL,
            params=params,
            timeout=30,
            allow_redirects=False
        )

        latency = (
            time.perf_counter() - request_start
        ) * 1000

        response_times.append(latency)

        response_size = len(response.content)

        total_bytes += response_size

        try:

            data = response.json()

        except ValueError:

            data = {
                "status": "error",
                "code": "invalid_json",
                "message": response.text[:2000]
            }

        if not isinstance(data, dict):

            data = {
                "status": "error",
                "code": "unexpected_response"
            }

        data = redact_fields(data)

        # Record the credential label only.

        response_record = {
            "credential": credentials[API_KEY],
            "request_number": request_count,
            "query": query,
            "timestamp": datetime.now().isoformat(),
            "http_status": response.status_code,
            "response_time_ms": round(latency, 2),
            "response_size_bytes": response_size,
            "response_headers": {
                key: redact(value)
                for key, value in response.headers.items()
                if key.lower() in {
                    "date",
                    "content-type",
                    "retry-after",
                    "x-ratelimit-limit",
                    "x-ratelimit-remaining",
                    "x-ratelimit-reset"
                }
            },
            "response": data
        }

        save_json(
            RESPONSE_DIR / f"request_{request_count:04d}.json",
            response_record
        )

      
        # ==================================
        # ERROR HANDLING
        # ==================================

        if (
            response.status_code != 200
            or data.get("status") != "ok"
            or not isinstance(data.get("articles"), list)
        ):
        
            failed_requests += 1
        
    # Check whether the API key is invalid
            invalid_key = (
                response.status_code == 401
                and data.get("code") == "apiKeyInvalid"
            )
        
            # Check whether the API key has reached its limit
            rate_limited = (
                response.status_code == 429
                or data.get("code") in (
                    "rateLimited",
                    "apiKeyExhausted"
                )
            )
        
            # Switch to the next key if appropriate
            if invalid_key or rate_limited:
        
                if current_key_index + 1 < len(API_KEYS):
        
                    previous = credentials[API_KEY]
        
                    current_key_index += 1
                    API_KEY = API_KEYS[current_key_index]
        
                    session.headers.update({
                        "X-Api-Key": API_KEY
                    })
        
                    logging.warning(
                        f"{previous} exhausted or invalid. "
                        f"Switching to {credentials[API_KEY]}"
                    )
        
                    save_json(
                        OUTPUT_DIR / "live_stats.json",
                        get_statistics()
                    )
        
                    # Retry the SAME query with the new key
                    continue
        
                stop_reason = (
                    "NO_VALID_CREDENTIALS"
                    if invalid_key
                    else "ALL_KEYS_RATE_LIMITED"
                )
        
            else:
                stop_reason = "API_ERROR"
        
            error_details = {
                "credential": credentials[API_KEY],
                "request_number": request_count,
                "query": query,
                "http_status": response.status_code,
                "error_code": data.get("code"),
                "error_message": data.get("message"),
                "retry_after": response.headers.get("Retry-After")
            }
        
            logging.error("=" * 70)
            logging.error(f"ERROR AT REQUEST #{request_count}")
            logging.error(f"HTTP STATUS: {response.status_code}")
            logging.error(f"ERROR CODE: {data.get('code')}")
            logging.error(f"MESSAGE: {data.get('message')}")
            logging.error("=" * 70)
        
            save_json(
                OUTPUT_DIR / "error.json",
                error_details
            )
        
            break
        
        # ==================================
        # SUCCESSFUL RESPONSE
        # ==================================

        successful_requests += 1

        articles = data["articles"]
        query = next(query_generator)

        total_articles += len(articles)

        previous_unique = len(unique_urls)

        for article in articles:

            article_url = article.get("url")

            source = article.get("source") or {}

            source_name = source.get("name")

            if article_url:
                unique_urls.add(article_url)
            else:
                invalid_urls += 1

            if source_name:
                unique_sources.add(source_name)

        new_articles = len(unique_urls) - previous_unique

        logging.info(
            f"RESPONSE #{request_count} | "
            f"HTTP: {response.status_code} | "
            f"Matches: {data.get('totalResults')} | "
            f"Received: {len(articles)} | "
            f"New: {new_articles}"
        )

        logging.info(
            f"Latency: {latency:.2f} ms | "
            f"Size: {response_size / 1024:.2f} KB | "
            f"Total articles: {total_articles} | "
            f"Unique: {len(unique_urls)}"
        )

        logging.info("-" * 70)

        # Update statistics after every request

        save_json(
            OUTPUT_DIR / "live_stats.json",
            get_statistics()
        )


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
        "message": redact(str(error))
    }

    logging.error(
        f"Network error at request #{request_count}"
    )

    save_json(
        OUTPUT_DIR / "error.json",
        error_details
    )


# ==========================================
# MANUAL TERMINATION
# ==========================================

except KeyboardInterrupt:

    stop_reason = "MANUAL_STOP"

    logging.info("Experiment manually stopped.")


# ==========================================
# FINAL REPORT
# ==========================================

finally:

    session.close()

    statistics = get_statistics()
    save_json(OUTPUT_DIR / "live_stats.json", statistics)

    save_json(
        OUTPUT_DIR / "summary.json",
        statistics
    )

    save_json(
        OUTPUT_DIR / "unique_urls.json",
        sorted(unique_urls)
    )

    logging.info("=" * 70)
    logging.info("FINAL EXPERIMENT STATISTICS")
    logging.info("=" * 70)

    for key, value in statistics.items():

        logging.info(
            f"{key}: {value}"
        )

    logging.info("=" * 70)

    logging.info(
        f"Results saved in: {OUTPUT_DIR}"
    )