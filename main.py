from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import time
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from urllib.request import Request, urlopen


ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config" / "appsettings.json"

SORT_COLUMN_MAP = {
    "publishedAt": "published_at",
    "title": "title",
    "city": "city",
    "salaryMin": "salary_min",
    "salaryMax": "salary_max",
    "company": "company",
    "createdAt": "created_at",
}


def configure_console_encoding() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text


def strip_html(value: str | None) -> str | None:
    text = clean_text(value)
    if text is None:
        return None
    without_tags = re.sub(r"<[^>]+>", " ", text)
    normalized = re.sub(r"\s+", " ", without_tags).strip()
    return clean_text(unescape(normalized))


def decode_json_escaped(value: str | None) -> str | None:
    text = clean_text(value)
    if text is None:
        return None
    try:
        decoded = json.loads(f"\"{text}\"")
        return clean_text(decoded)
    except json.JSONDecodeError:
        return clean_text(text.replace("\\/", "/"))


def resolve_path(base_dir: Path, value: str | Path) -> Path:
    path_value = Path(value)
    if path_value.is_absolute():
        return path_value.resolve()
    return (base_dir / path_value).resolve()


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def deep_get(data: Any, path: str | None) -> Any:
    if not path:
        return data

    current = data
    for segment in path.split("."):
        match = re.fullmatch(r"(?P<name>[^\[]+)(?:\[(?P<index>\d+)\])?", segment)
        if not match:
            return None

        key = match.group("name")
        index_raw = match.group("index")

        if isinstance(current, dict):
            current = current.get(key)
        else:
            current = getattr(current, key, None)

        if current is None:
            return None

        if index_raw is not None:
            try:
                current = current[int(index_raw)]
            except (IndexError, TypeError, ValueError):
                return None

    return current


def parse_date_to_iso(value: Any) -> str | None:
    text = clean_text(value)
    if text is None:
        return None

    iso_candidate = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso_candidate).isoformat()
    except ValueError:
        pass

    formats = [
        "%Y-%m-%d",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%d.%m.%Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).isoformat()
        except ValueError:
            continue

    return text


def parse_regex_flags(flags_value: str | None) -> int:
    if not flags_value:
        return re.IGNORECASE | re.DOTALL

    flags_map = {
        "IGNORECASE": re.IGNORECASE,
        "I": re.IGNORECASE,
        "MULTILINE": re.MULTILINE,
        "M": re.MULTILINE,
        "DOTALL": re.DOTALL,
        "S": re.DOTALL,
    }
    result = 0
    for token in flags_value.split(","):
        cleaned = token.strip().upper()
        if cleaned in flags_map:
            result |= flags_map[cleaned]

    if result == 0:
        return re.IGNORECASE | re.DOTALL
    return result


def stable_hash(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def absolute_url(base_url: str | None, raw_url: str | None) -> str | None:
    url = clean_text(raw_url)
    if url is None:
        return None
    if base_url is None:
        return url
    return urljoin(base_url, url)


def salary_bounds(salary_min_value: Any, salary_max_value: Any, salary_text: str | None) -> tuple[int | None, int | None]:
    salary_min: int | None = None
    salary_max: int | None = None

    try:
        if salary_min_value not in (None, ""):
            salary_min = int(round(float(str(salary_min_value).replace(",", "."))))
    except ValueError:
        salary_min = None

    try:
        if salary_max_value not in (None, ""):
            salary_max = int(round(float(str(salary_max_value).replace(",", "."))))
    except ValueError:
        salary_max = None

    if salary_min is None and salary_max is None and salary_text:
        candidates = []
        for match in re.findall(r"\d[\d\s,.]{1,}", salary_text):
            raw = re.sub(r"[^\d,.]", "", match).replace(" ", "")
            if raw.count(",") == 1 and "." not in raw:
                raw = raw.replace(",", ".")
            try:
                parsed = float(raw)
            except ValueError:
                continue
            if parsed > 0:
                candidates.append(int(round(parsed)))
        if candidates:
            salary_min = candidates[0]
        if len(candidates) > 1:
            salary_max = candidates[1]

    if salary_min is not None and salary_max is None:
        salary_max = salary_min
    if salary_max is not None and salary_min is None:
        salary_min = salary_max

    return salary_min, salary_max


def dedupe_key(job: dict[str, Any]) -> str | None:
    raw_id = clean_text(job.get("id"))
    if raw_id:
        return f"id:{raw_id}"

    url = clean_text(job.get("url"))
    if url:
        return f"url:{url}"

    title = clean_text(job.get("title"))
    company = clean_text(job.get("company"))
    source = clean_text(job.get("source"))
    if not title and not company:
        return None

    return f"hash:{stable_hash(f'{title}|{company}|{source}')}"


def write_error_log(error_log_path: Path, stage: str, message: str) -> None:
    ensure_parent(error_log_path)
    safe_stage = clean_text(stage) or "unknown"
    safe_message = (clean_text(message) or "No message").replace("\n", " ").replace("\r", " ")
    with error_log_path.open("a", encoding="utf-8") as handle:
        handle.write(f"{utc_now_iso()} | {safe_stage} | {safe_message}\n")


def normalize_job(raw_job: dict[str, Any], source_name: str, source_url: str | None) -> dict[str, Any] | None:
    title = clean_text(raw_job.get("title"))
    url = absolute_url(source_url, clean_text(raw_job.get("url")))
    if not title and not url:
        return None

    company = clean_text(raw_job.get("company"))
    city = clean_text(raw_job.get("city"))
    salary_text = clean_text(raw_job.get("salaryText"))
    description = clean_text(raw_job.get("description"))
    salary_min, salary_max = salary_bounds(raw_job.get("salaryMin"), raw_job.get("salaryMax"), salary_text)
    published_at = parse_date_to_iso(raw_job.get("publishedAt"))

    job_id = clean_text(raw_job.get("id"))
    if job_id is None:
        job_id = stable_hash(f"{title}|{company}|{url}|{source_name}")

    now = utc_now_iso()
    return {
        "id": job_id,
        "source": source_name,
        "title": title,
        "company": company,
        "city": city,
        "salaryText": salary_text,
        "salaryMin": salary_min,
        "salaryMax": salary_max,
        "url": url,
        "publishedAt": published_at,
        "description": description,
        "createdAt": now,
        "lastSeenAt": now,
    }


def matches_criteria(job: dict[str, Any], criteria: dict[str, Any] | None) -> bool:
    if not criteria:
        return True

    keywords = criteria.get("keywordsAny") or []
    if keywords:
        keyword_values = [clean_text(item) for item in keywords]
        keyword_values = [item for item in keyword_values if item]
        if keyword_values:
            search_area = " ".join(
                [
                    clean_text(job.get("title")) or "",
                    clean_text(job.get("company")) or "",
                    clean_text(job.get("description")) or "",
                ]
            ).lower()
            if not any(keyword.lower() in search_area for keyword in keyword_values):
                return False

    cities = criteria.get("citiesAny") or []
    if cities:
        city_values = [clean_text(item) for item in cities]
        city_values = [item for item in city_values if item]
        if city_values:
            city_text = (clean_text(job.get("city")) or "").lower()
            if not city_text:
                return False
            if not any(city.lower() in city_text for city in city_values):
                return False

    salary_min_required = criteria.get("salaryMin")
    try:
        needed = int(round(float(salary_min_required))) if salary_min_required not in (None, "") else 0
    except ValueError:
        needed = 0

    if needed > 0:
        job_salary_max = job.get("salaryMax")
        job_salary_min = job.get("salaryMin")
        comparison = 0
        if isinstance(job_salary_max, int):
            comparison = job_salary_max
        elif isinstance(job_salary_min, int):
            comparison = job_salary_min
        if comparison < needed:
            return False

    return True


def parse_json_source(content: str, source: dict[str, Any]) -> list[dict[str, Any]]:
    payload = json.loads(content)
    items_path = clean_text(source.get("itemsPath"))
    items_raw = deep_get(payload, items_path)
    if items_raw is None:
        return []

    if isinstance(items_raw, list):
        items = items_raw
    else:
        items = [items_raw]

    result: list[dict[str, Any]] = []
    field_map = source.get("fieldMap") or {}
    canonical_fields = [
        "id",
        "title",
        "company",
        "city",
        "salaryText",
        "salaryMin",
        "salaryMax",
        "url",
        "publishedAt",
        "description",
    ]

    for item in items:
        mapped: dict[str, Any] = {}
        if field_map:
            for target_name, source_path in field_map.items():
                mapped[target_name] = deep_get(item, str(source_path))
        else:
            for field in canonical_fields:
                mapped[field] = item.get(field) if isinstance(item, dict) else None
        result.append(mapped)

    return result


def parse_html_regex_source(content: str, source: dict[str, Any]) -> list[dict[str, Any]]:
    pattern = clean_text(source.get("itemPattern"))
    if pattern is None:
        raise ValueError("Source type 'html_regex' requires itemPattern.")

    flags = parse_regex_flags(clean_text(source.get("regexOptions")))
    matches = re.finditer(pattern, content, flags)

    canonical_fields = [
        "id",
        "title",
        "company",
        "city",
        "salaryText",
        "salaryMin",
        "salaryMax",
        "url",
        "publishedAt",
        "description",
    ]
    result: list[dict[str, Any]] = []

    for match in matches:
        mapped: dict[str, Any] = {}
        for field in canonical_fields:
            mapped[field] = clean_text(match.groupdict().get(field))
        result.append(mapped)

    return result


def parse_cvmarket_html_source(content: str, source: dict[str, Any]) -> list[dict[str, Any]]:
    article_pattern = re.compile(
        r"<article[^>]*data-component=\"jobad\"[^>]*>(?P<body>.*?)</article>",
        re.IGNORECASE | re.DOTALL,
    )
    result: list[dict[str, Any]] = []

    for article_match in article_pattern.finditer(content):
        block = article_match.group("body")

        id_match = re.search(r"data-component-jobId=\"(?P<id>\d+)\"", article_match.group(0))
        url_match = re.search(r"<a[^>]*href=\"(?P<url>/[^\"]+-\d+)\"", block, re.IGNORECASE | re.DOTALL)
        title_match = re.search(r"<h2[^>]*>(?P<title>.*?)</h2>", block, re.IGNORECASE | re.DOTALL)
        company_match = re.search(
            r"<span[^>]*class=\"[^\"]*job-company[^\"]*\"[^>]*>(?P<company>.*?)</span>",
            block,
            re.IGNORECASE | re.DOTALL,
        )
        city_match = re.search(r"location_id&quot;:&quot;(?P<city>[^\"]*?)&quot;", article_match.group(0))
        salary_block_match = re.search(
            r"<div[^>]*class=\"[^\"]*salary-block[^\"]*\"[^>]*>(?P<salaryText>.*?)</div>",
            block,
            re.IGNORECASE | re.DOTALL,
        )
        salary_min_match = re.search(r"data-salary-from=\"(?P<salaryMin>\d+)\"", block)
        salary_max_match = re.search(r"data-salary-to=\"(?P<salaryMax>\d+)\"", block)

        visible_text = strip_html(article_match.group(0)) or ""
        published_pattern = (
            r"\b(?P<published>"
            r"(?:JAUNS\s+)?pirms\s+(?:\d+\s+)?(?:"
            "min\u016bt(?:es|\u0113m)|"
            "stund(?:as|\u0101m)|"
            "dien(?:as|\u0101m)|"
            "ned\u0113\u013c(?:as|\u0101m)|"
            "m\u0113ne(?:\u0161a|\u0161iem)"
            r")"
            "|\u0160odien"
            r"|Vakar"
            r"|\d{4}[./-]\d{2}[./-]\d{2}"
            r"|\d{2}[./-]\d{2}[./-]\d{4}"
            r")\b"
        )
        published_at_match = re.search(
            published_pattern,
            visible_text,
            re.IGNORECASE,
        )

        item: dict[str, Any] = {
            "id": clean_text(id_match.group("id")) if id_match else None,
            "url": clean_text(url_match.group("url")) if url_match else None,
            "title": strip_html(title_match.group("title")) if title_match else None,
            "company": strip_html(company_match.group("company")) if company_match else None,
            "city": decode_json_escaped(city_match.group("city")) if city_match else None,
            "salaryText": strip_html(salary_block_match.group("salaryText")) if salary_block_match else None,
            "salaryMin": clean_text(salary_min_match.group("salaryMin")) if salary_min_match else None,
            "salaryMax": clean_text(salary_max_match.group("salaryMax")) if salary_max_match else None,
            "publishedAt": clean_text(published_at_match.group("published")) if published_at_match else None,
            "description": None,
        }
        result.append(item)

    return result


def fetch_source_content(source: dict[str, Any]) -> str:
    url = clean_text(source.get("url"))
    if url is None:
        raise ValueError("Source URL is missing.")

    method = clean_text(source.get("method")) or "GET"
    headers = dict(source.get("headers") or {})
    if "User-Agent" not in headers:
        headers["User-Agent"] = "JobHarvester/1.0 (Python)"

    request = Request(url=url, method=method, headers=headers)
    with urlopen(request, timeout=60) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def parse_source_rows(content: str, source: dict[str, Any]) -> list[dict[str, Any]]:
    source_type = (clean_text(source.get("type")) or "json_api").lower()
    if source_type == "json_api":
        return parse_json_source(content, source)
    if source_type == "html_regex":
        return parse_html_regex_source(content, source)
    if source_type == "cvmarket_html":
        return parse_cvmarket_html_source(content, source)
    raise ValueError(f"Unsupported source type: {source_type}")


def extract_next_page_url(content: str, base_url: str) -> str | None:
    for tag_match in re.finditer(r"<link\b[^>]*>", content, re.IGNORECASE):
        tag = tag_match.group(0)
        rel_match = re.search(r"rel=(\"|')(?P<rel>[^\"']+)(\"|')", tag, re.IGNORECASE)
        if not rel_match:
            continue
        rel_value = rel_match.group("rel").lower()
        if "next" not in rel_value.split():
            continue
        href_match = re.search(r"href=(\"|')(?P<href>[^\"']+)(\"|')", tag, re.IGNORECASE)
        if not href_match:
            continue
        return absolute_url(base_url, href_match.group("href"))
    return None


def collect_source_rows(source: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    source_type = (clean_text(source.get("type")) or "json_api").lower()
    if source_type != "cvmarket_html":
        content = fetch_source_content(source)
        return parse_source_rows(content, source), 1

    start_url = clean_text(source.get("url"))
    if start_url is None:
        raise ValueError("Source URL is missing.")

    max_pages_raw = source.get("maxPages", 500)
    try:
        max_pages = int(max_pages_raw)
    except (TypeError, ValueError):
        max_pages = 500
    if max_pages < 1:
        max_pages = 1

    rows: list[dict[str, Any]] = []
    visited: set[str] = set()
    current_url: str | None = start_url
    page_count = 0

    while current_url and current_url not in visited and page_count < max_pages:
        visited.add(current_url)
        page_source = dict(source)
        page_source["url"] = current_url

        content = fetch_source_content(page_source)
        rows.extend(parse_cvmarket_html_source(content, source))
        page_count += 1
        current_url = extract_next_page_url(content, current_url)

    return rows, page_count


def load_config(config_path: Path, allow_empty_sources: bool = False) -> dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}. Run 'python main.py init' first.")

    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    storage = config.setdefault("storage", {})
    storage.setdefault("database", "data/jobs.db")
    storage.setdefault("errorLogFile", "logs/errors.log")

    filters = config.setdefault("filters", {})
    filters.setdefault("keywordsAny", [])
    filters.setdefault("citiesAny", [])
    filters.setdefault("salaryMin", 0)

    sources = config.setdefault("sources", [])
    if not allow_empty_sources and not sources:
        raise ValueError("Add at least one source in config before running harvest.")

    return config


def build_context(config_path_value: str, require_sources: bool = True) -> dict[str, Any]:
    config_path = resolve_path(ROOT_DIR, config_path_value)
    config = load_config(config_path, allow_empty_sources=not require_sources)
    storage = config["storage"]

    database_path = resolve_path(ROOT_DIR, storage.get("database", "data/jobs.db"))
    error_log_path = resolve_path(ROOT_DIR, storage.get("errorLogFile", "logs/errors.log"))

    return {
        "configPath": config_path,
        "config": config,
        "databasePath": database_path,
        "errorLogPath": error_log_path,
    }


def ensure_database(database_path: Path) -> None:
    ensure_parent(database_path)
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                dedupe_key TEXT PRIMARY KEY,
                id TEXT,
                source TEXT,
                title TEXT,
                company TEXT,
                city TEXT,
                salary_text TEXT,
                salary_min INTEGER,
                salary_max INTEGER,
                url TEXT,
                published_at TEXT,
                description TEXT,
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_published ON jobs (published_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_title ON jobs (title)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_city ON jobs (city)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                fetched INTEGER NOT NULL,
                matched INTEGER NOT NULL,
                added INTEGER NOT NULL,
                updated INTEGER NOT NULL,
                total_stored INTEGER NOT NULL,
                errors INTEGER NOT NULL,
                duration_seconds REAL NOT NULL,
                source_reports_json TEXT NOT NULL
            )
            """
        )
        conn.commit()


def upsert_jobs(conn: sqlite3.Connection, jobs: list[dict[str, Any]]) -> tuple[int, int, int]:
    existing_keys = {row[0] for row in conn.execute("SELECT dedupe_key FROM jobs")}
    added = 0
    updated = 0

    for job in jobs:
        key = dedupe_key(job)
        if key is None:
            continue

        if key in existing_keys:
            updated += 1
        else:
            added += 1
            existing_keys.add(key)

        conn.execute(
            """
            INSERT INTO jobs (
                dedupe_key, id, source, title, company, city, salary_text,
                salary_min, salary_max, url, published_at, description, created_at, last_seen_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(dedupe_key) DO UPDATE SET
                id = excluded.id,
                source = excluded.source,
                title = excluded.title,
                company = excluded.company,
                city = excluded.city,
                salary_text = excluded.salary_text,
                salary_min = excluded.salary_min,
                salary_max = excluded.salary_max,
                url = excluded.url,
                published_at = excluded.published_at,
                description = excluded.description,
                last_seen_at = excluded.last_seen_at
            """,
            (
                key,
                job.get("id"),
                job.get("source"),
                job.get("title"),
                job.get("company"),
                job.get("city"),
                job.get("salaryText"),
                job.get("salaryMin"),
                job.get("salaryMax"),
                job.get("url"),
                job.get("publishedAt"),
                job.get("description"),
                job.get("createdAt"),
                job.get("lastSeenAt"),
            ),
        )

    total_stored = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    conn.commit()
    return added, updated, total_stored


def store_run(conn: sqlite3.Connection, run_record: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO runs (
            timestamp, fetched, matched, added, updated, total_stored, errors, duration_seconds, source_reports_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_record["timestamp"],
            run_record["fetched"],
            run_record["matched"],
            run_record["added"],
            run_record["updated"],
            run_record["totalStored"],
            run_record["errors"],
            run_record["durationSeconds"],
            json.dumps(run_record["sourceReports"], ensure_ascii=False),
        ),
    )
    conn.commit()


def run_harvest(config_path_value: str) -> dict[str, Any]:
    ctx = build_context(config_path_value, require_sources=True)
    config = ctx["config"]
    database_path: Path = ctx["databasePath"]
    error_log_path: Path = ctx["errorLogPath"]

    ensure_database(database_path)
    ensure_parent(error_log_path)
    if not error_log_path.exists():
        error_log_path.touch()

    incoming_jobs: list[dict[str, Any]] = []
    source_reports: list[dict[str, Any]] = []
    total_fetched = 0
    total_matched = 0
    errors = 0
    started = time.perf_counter()

    for source in config.get("sources", []):
        source_name = clean_text(source.get("name")) or "unnamed-source"
        source_type = clean_text(source.get("type")) or "json_api"
        source_started = time.perf_counter()
        source_fetched = 0
        source_matched = 0
        source_pages = 0

        try:
            rows, source_pages = collect_source_rows(source)
            for row in rows:
                normalized = normalize_job(row, source_name, clean_text(source.get("url")))
                if normalized is None:
                    continue
                source_fetched += 1
                if matches_criteria(normalized, config.get("filters")):
                    incoming_jobs.append(normalized)
                    source_matched += 1

            source_reports.append(
                {
                    "name": source_name,
                    "type": source_type,
                    "fetched": source_fetched,
                    "matched": source_matched,
                    "status": "ok",
                    "pages": source_pages,
                    "durationSeconds": round(time.perf_counter() - source_started, 2),
                }
            )
        except Exception as exc:  # noqa: BLE001
            errors += 1
            write_error_log(error_log_path, f"source:{source_name}", str(exc))
            source_reports.append(
                {
                    "name": source_name,
                    "type": source_type,
                    "fetched": 0,
                    "matched": 0,
                    "status": "error",
                    "pages": source_pages,
                    "durationSeconds": round(time.perf_counter() - source_started, 2),
                    "errorMessage": str(exc),
                }
            )

        total_fetched += source_fetched
        total_matched += source_matched

    with sqlite3.connect(database_path) as conn:
        added, updated, total_stored = upsert_jobs(conn, incoming_jobs)
        run_record = {
            "timestamp": utc_now_iso(),
            "fetched": total_fetched,
            "matched": total_matched,
            "added": added,
            "updated": updated,
            "totalStored": total_stored,
            "errors": errors,
            "durationSeconds": round(time.perf_counter() - started, 2),
            "sourceReports": source_reports,
        }
        store_run(conn, run_record)

    return run_record


def query_jobs(
    conn: sqlite3.Connection,
    title_contains: str | None,
    city_contains: str | None,
    min_salary: int,
    sort_by: str,
    descending: bool,
    top: int | None = None,
) -> list[dict[str, Any]]:
    sort_column = SORT_COLUMN_MAP.get(sort_by, "published_at")
    direction = "DESC" if descending else "ASC"

    where_parts: list[str] = []
    params: list[Any] = []

    title_filter = clean_text(title_contains)
    if title_filter:
        where_parts.append("LOWER(COALESCE(title, '')) LIKE ?")
        params.append(f"%{title_filter.lower()}%")

    city_filter = clean_text(city_contains)
    if city_filter:
        where_parts.append("LOWER(COALESCE(city, '')) LIKE ?")
        params.append(f"%{city_filter.lower()}%")

    if min_salary > 0:
        where_parts.append("COALESCE(salary_max, salary_min, 0) >= ?")
        params.append(min_salary)

    where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
    limit_sql = ""
    if top is not None and top > 0:
        limit_sql = "LIMIT ?"
        params.append(top)

    sql = f"""
        SELECT
            dedupe_key, id, source, title, company, city,
            salary_text, salary_min, salary_max, url, published_at, description, created_at, last_seen_at
        FROM jobs
        {where_sql}
        ORDER BY {sort_column} {direction}
        {limit_sql}
    """

    conn.row_factory = sqlite3.Row
    rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def print_jobs(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("No matching jobs found.")
        return

    for index, row in enumerate(rows, start=1):
        title = row.get("title") or "-"
        company = row.get("company") or "-"
        city = row.get("city") or "-"
        salary = row.get("salary_text") or (
            f"{row.get('salary_min')}-{row.get('salary_max')}"
            if row.get("salary_min") is not None
            else "-"
        )
        published = row.get("published_at") or "-"
        url = row.get("url") or "-"
        print(f"{index}. {title} | {company} | {city} | {salary} | {published}")
        print(f"   {url}")

    print(f"\nDisplayed {len(rows)} job(s).")


def command_list(args: argparse.Namespace) -> int:
    ctx = build_context(args.config, require_sources=False)
    ensure_database(ctx["databasePath"])
    with sqlite3.connect(ctx["databasePath"]) as conn:
        rows = query_jobs(
            conn=conn,
            title_contains=args.title_contains,
            city_contains=args.city_contains,
            min_salary=args.min_salary,
            sort_by=args.sort_by,
            descending=args.descending,
            top=args.top,
        )
    print_jobs(rows)
    return 0


def command_export(args: argparse.Namespace) -> int:
    ctx = build_context(args.config, require_sources=False)
    ensure_database(ctx["databasePath"])

    with sqlite3.connect(ctx["databasePath"]) as conn:
        rows = query_jobs(
            conn=conn,
            title_contains=args.title_contains,
            city_contains=args.city_contains,
            min_salary=args.min_salary,
            sort_by=args.sort_by,
            descending=args.descending,
            top=None,
        )

    if not rows:
        print("No jobs to export.")
        return 0

    output_value = clean_text(args.output)
    if output_value is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        extension = "csv" if args.format == "csv" else "json"
        output_path = resolve_path(ROOT_DIR, f"exports/jobs-{stamp}.{extension}")
    else:
        output_path = resolve_path(ROOT_DIR, output_value)

    ensure_parent(output_path)

    if args.format == "csv":
        field_names = [
            "dedupe_key",
            "id",
            "source",
            "title",
            "company",
            "city",
            "salary_text",
            "salary_min",
            "salary_max",
            "url",
            "published_at",
            "description",
            "created_at",
            "last_seen_at",
        ]
        with output_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=field_names)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
    else:
        with output_path.open("w", encoding="utf-8") as handle:
            json.dump(rows, handle, ensure_ascii=False, indent=2)

    print(f"Export completed: {output_path}")
    return 0


def command_run(args: argparse.Namespace) -> int:
    run_record = run_harvest(args.config)
    print(
        "Run finished: "
        f"fetched={run_record['fetched']}, "
        f"matched={run_record['matched']}, "
        f"added={run_record['added']}, "
        f"updated={run_record['updated']}, "
        f"totalStored={run_record['totalStored']}, "
        f"errors={run_record['errors']}"
    )
    return 0


def command_watch(args: argparse.Namespace) -> int:
    if args.interval_minutes < 1:
        raise ValueError("interval-minutes must be at least 1.")

    print(f"Watch mode started. Interval: {args.interval_minutes} minute(s). Press Ctrl+C to stop.")
    while True:
        run_record = run_harvest(args.config)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(
            f"[{now}] fetched={run_record['fetched']}, matched={run_record['matched']}, "
            f"added={run_record['added']}, updated={run_record['updated']}, errors={run_record['errors']}"
        )
        time.sleep(args.interval_minutes * 60)


def command_init(args: argparse.Namespace) -> int:
    config_path = resolve_path(ROOT_DIR, args.config)
    sample_path = ROOT_DIR / "config" / "appsettings.sample.json"

    for directory in [
        ROOT_DIR / "config",
        ROOT_DIR / "data",
        ROOT_DIR / "logs",
        ROOT_DIR / "exports",
        ROOT_DIR / ".vscode",
    ]:
        directory.mkdir(parents=True, exist_ok=True)

    if not config_path.exists():
        if sample_path.exists() and sample_path.resolve() != config_path.resolve():
            shutil.copy2(sample_path, config_path)
        else:
            base_config = {
                "storage": {"database": "data/jobs.db", "errorLogFile": "logs/errors.log"},
                "filters": {"keywordsAny": [], "citiesAny": [], "salaryMin": 0},
                "sources": [],
            }
            with config_path.open("w", encoding="utf-8") as handle:
                json.dump(base_config, handle, ensure_ascii=False, indent=2)
        print(f"Created configuration: {config_path}")
    else:
        print(f"Configuration already exists: {config_path}")

    config = load_config(config_path, allow_empty_sources=True)
    database_path = resolve_path(ROOT_DIR, config["storage"].get("database", "data/jobs.db"))
    error_log_path = resolve_path(ROOT_DIR, config["storage"].get("errorLogFile", "logs/errors.log"))
    ensure_database(database_path)
    ensure_parent(error_log_path)
    if not error_log_path.exists():
        error_log_path.touch()

    print("Workspace initialized.")
    print("1) Edit config/appsettings.json")
    print("2) Run: python main.py run")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Job Harvester (Python)")
    subparsers = parser.add_subparsers(dest="command")

    init_cmd = subparsers.add_parser("init", help="Create folders and config file")
    init_cmd.add_argument("--config", default=str(DEFAULT_CONFIG_PATH.relative_to(ROOT_DIR)))

    run_cmd = subparsers.add_parser("run", help="Run one harvest cycle")
    run_cmd.add_argument("--config", default=str(DEFAULT_CONFIG_PATH.relative_to(ROOT_DIR)))

    watch_cmd = subparsers.add_parser("watch", help="Run harvest in a loop")
    watch_cmd.add_argument("--config", default=str(DEFAULT_CONFIG_PATH.relative_to(ROOT_DIR)))
    watch_cmd.add_argument("--interval-minutes", type=int, default=60)

    list_cmd = subparsers.add_parser("list", help="List filtered jobs")
    list_cmd.add_argument("--config", default=str(DEFAULT_CONFIG_PATH.relative_to(ROOT_DIR)))
    list_cmd.add_argument("--sort-by", choices=sorted(SORT_COLUMN_MAP.keys()), default="publishedAt")
    list_cmd.add_argument("--descending", action="store_true")
    list_cmd.add_argument("--title-contains")
    list_cmd.add_argument("--city-contains")
    list_cmd.add_argument("--min-salary", type=int, default=0)
    list_cmd.add_argument("--top", type=int, default=30)

    export_cmd = subparsers.add_parser("export", help="Export jobs to CSV or JSON")
    export_cmd.add_argument("--config", default=str(DEFAULT_CONFIG_PATH.relative_to(ROOT_DIR)))
    export_cmd.add_argument("--format", choices=["csv", "json"], default="csv")
    export_cmd.add_argument("--output")
    export_cmd.add_argument("--sort-by", choices=sorted(SORT_COLUMN_MAP.keys()), default="publishedAt")
    export_cmd.add_argument("--descending", action="store_true")
    export_cmd.add_argument("--title-contains")
    export_cmd.add_argument("--city-contains")
    export_cmd.add_argument("--min-salary", type=int, default=0)

    return parser


def main() -> int:
    configure_console_encoding()
    parser = build_parser()
    args = parser.parse_args()
    command = args.command or "run"

    handlers = {
        "init": command_init,
        "run": command_run,
        "watch": command_watch,
        "list": command_list,
        "export": command_export,
    }

    try:
        return handlers[command](args)
    except KeyboardInterrupt:
        print("Stopped by user.")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
