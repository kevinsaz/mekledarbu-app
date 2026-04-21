from __future__ import annotations

import base64
import csv
import json
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
import unicodedata
import zipfile
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from html import unescape
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import ProxyHandler, Request, build_opener, getproxies, urlopen
from xml.sax.saxutils import escape as xml_escape

from flask import Flask, flash, has_request_context, redirect, render_template, request, send_file, session, url_for

from main import ROOT_DIR, build_context, ensure_database, query_jobs, resolve_path, run_harvest


CONFIG_PATH = "config/appsettings.json"
JOBS_PER_PAGE = 130
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
FACEBOOK_AUTH_URL = "https://www.facebook.com/v20.0/dialog/oauth"
FACEBOOK_TOKEN_URL = "https://graph.facebook.com/v20.0/oauth/access_token"
FACEBOOK_USERINFO_URL = "https://graph.facebook.com/me"
JOB_DETAILS_CACHE_TTL = 1800
JOB_DETAILS_CACHE: dict[str, dict] = {}


def normalize_for_match(value: str | None) -> str:
    text = value or ""
    normalized = unicodedata.normalize("NFKD", text)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = normalized.lower().strip()
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


CATEGORY_OPTIONS = [
    "Administrācija un birojs",
    "Klientu apkalpošana",
    "Pārdošana un iepirkumi",
    "Mazumtirdzniecība",
    "IT un programmēšana",
    "Datu analītika un BI",
    "Finanses un grāmatvedība",
    "Bankas un apdrošināšana",
    "Mārketings un komunikācija",
    "Loģistika un transports",
    "Auto serviss un remonts",
    "Ražošana un inženierija",
    "Būvniecība un nekustamais īpašums",
    "Enerģētika un elektrotehnika",
    "Medicīna un farmācija",
    "Sociālā aprūpe",
    "Izglītība un apmācības",
    "Ēdināšana un viesmīlība",
    "Drošība un uzraudzība",
    "Jurisprudence un atbilstība",
    "Personālvadība un HR",
    "Valsts un pašvaldību darbi",
    "Lauksaimniecība un mežsaimniecība",
    "Skaistumkopšana un sports",
    "Radošās profesijas un dizains",
    "Tulkošana un valodas",
    "Uzkopšana un uzturēšana",
    "Vadība un projektu vadība",
    "Attālināts darbs",
]

CATEGORY_KEYWORDS = {
    "Administrācija un birojs": [
        "administrators",
        "administratore",
        "asistents",
        "asistente",
        "sekretars",
        "sekretare",
        "office",
        "biroja",
        "lietvedis",
        "dokumentu",
        "koordina",
        "reception",
    ],
    "Klientu apkalpošana": [
        "klientu",
        "operators",
        "operator",
        "customer support",
        "call cent",
        "service desk",
        "apkalpo",
        "customer service",
        "help desk",
        "support specialist",
    ],
    "Pārdošana un iepirkumi": [
        "pardev",
        "sales",
        "iepirk",
        "account manager",
        "biznesa attist",
        "komerc",
        "tirdzniec",
        "iepirkumu",
        "business development",
        "sales manager",
    ],
    "Mazumtirdzniecība": [
        "kasiere",
        "kasieris",
        "veikala",
        "veikals",
        "retail",
        "store",
        "shop assistant",
        "plauktu",
        "merchandiser",
    ],
    "IT un programmēšana": [
        "developer",
        "programmet",
        "software",
        "it specialist",
        "frontend",
        "backend",
        "full stack",
        "devops",
        "qa",
        "testet",
        "datu analit",
        "system administrator",
        "sistemu administrators",
        "it support",
        "programmat",
    ],
    "Datu analītika un BI": [
        "data analyst",
        "analytics",
        "business intelligence",
        "power bi",
        "reporting",
        "sql",
        "datu analit",
        "bi specialist",
        "analyst",
    ],
    "Finanses un grāmatvedība": [
        "gramatved",
        "finans",
        "accountant",
        "auditors",
        "budzet",
        "kontrolier",
        "ekonomist",
        "finance specialist",
    ],
    "Bankas un apdrošināšana": [
        "bank",
        "apdrosinasan",
        "insurance",
        "kreditu",
        "credit",
        "loan",
        "broker",
        "brokeris",
        "aml",
    ],
    "Mārketings un komunikācija": [
        "marketing",
        "market",
        "seo",
        "satura",
        "social media",
        "komunikac",
        "zimola",
        "brand",
        "copywriter",
        "pr specialist",
        "digital marketing",
    ],
    "Loģistika un transports": [
        "autovadit",
        "kurjer",
        "noliktav",
        "logistik",
        "kravej",
        "driver",
        "warehouse",
        "transport",
        "ekspeditor",
        "piegad",
    ],
    "Auto serviss un remonts": [
        "automehanik",
        "autoserv",
        "servisa konsult",
        "diagnost",
        "riepu",
        "auto remont",
        "mehanikis",
        "virpot",
    ],
    "Ražošana un inženierija": [
        "razosan",
        "operator",
        "tehnik",
        "inzenier",
        "elektrik",
        "mehanik",
        "metinat",
        "montier",
        "iekartu",
        "ceha",
    ],
    "Būvniecība un nekustamais īpašums": [
        "buv",
        "celtniec",
        "namdaris",
        "nekustam",
        "projektetaj",
        "tametaj",
        "apdares",
        "buvuzraugs",
    ],
    "Enerģētika un elektrotehnika": [
        "energetik",
        "elektrotehnik",
        "elektromontier",
        "elektroinzenier",
        "automatika",
        "siltum",
        "gazes",
        "saules",
    ],
    "Medicīna un farmācija": [
        "arst",
        "medmasa",
        "aprup",
        "farmace",
        "veselib",
        "nurse",
        "arsta",
        "klinika",
    ],
    "Sociālā aprūpe": [
        "sociala aprupe",
        "socialais darbinieks",
        "aprupet",
        "caregiver",
        "aprupe",
        "socialais",
        "sociala",
    ],
    "Izglītība un apmācības": [
        "skolot",
        "pasniedz",
        "pedagog",
        "izglit",
        "apmacib",
        "lektors",
    ],
    "Ēdināšana un viesmīlība": [
        "pavar",
        "viesmil",
        "bartender",
        "barista",
        "restoran",
        "kafejn",
        "edinasan",
        "hotel",
        "chef",
        "waiter",
        "housekeeping",
    ],
    "Drošība un uzraudzība": [
        "apsardz",
        "drosib",
        "security",
        "uzraugs",
        "inspektor",
        "videonoverosana",
        "apsargs",
    ],
    "Jurisprudence un atbilstība": [
        "jurists",
        "juriste",
        "legal",
        "atbilstib",
        "compliance",
        "privacy",
        "datu aizsardziba",
        "iekšejais auditors",
    ],
    "Personālvadība un HR": [
        "personala",
        "hr",
        "recruit",
        "atlase",
        "talent acquisition",
        "darbinieku atlase",
        "personala specialists",
        "personala vadit",
    ],
    "Valsts un pašvaldību darbi": [
        "pasvald",
        "valsts",
        "ministr",
        "aģentur",
        "agentur",
        "inspekc",
        "dome",
        "novada",
    ],
    "Lauksaimniecība un mežsaimniecība": [
        "lauksaimniec",
        "agronom",
        "ferma",
        "traktor",
        "lopkop",
        "mezsaimniec",
        "meza",
        "agro",
    ],
    "Skaistumkopšana un sports": [
        "frizier",
        "kosmetolog",
        "masier",
        "manikir",
        "pedikir",
        "nagu",
        "trener",
        "fitnes",
        "skaistum",
    ],
    "Radošās profesijas un dizains": [
        "dizainer",
        "designer",
        "ux",
        "ui",
        "grafiskais",
        "video",
        "fotograf",
        "satura veidot",
        "montaza",
    ],
    "Tulkošana un valodas": [
        "tulkot",
        "translator",
        "interprete",
        "localization",
        "language specialist",
        "valodu",
    ],
    "Uzkopšana un uzturēšana": [
        "apkopej",
        "uzkopsan",
        "cleaner",
        "janitor",
        "maintenance",
        "tehniskais darbinieks",
        "apsaimniek",
    ],
    "Vadība un projektu vadība": [
        "vaditajs",
        "vaditaja",
        "manager",
        "head of",
        "direktors",
        "direktore",
        "project manager",
        "projekta vadit",
        "team lead",
        "nodaļas vadit",
    ],
    "Attālināts darbs": [
        "attalinat",
        "darbs no majam",
        "remote",
        "work from home",
        "home office",
        "hybrid",
    ],
}

EMPLOYMENT_TYPE_OPTIONS = [
    "Iekļaut visu",
    "Darba līgums",
    "Prakse",
    "Sezonas darbs",
    "Projekta darbs",
]

EMPLOYMENT_TYPE_MARKERS = {
    "Prakse": ["prakse", "intern", "stazier", "stagier"],
    "Sezonas darbs": ["sezon", "seasonal"],
    "Projekta darbs": [
        "uz noteiktu laiku",
        "projekta darbs",
        "project based",
        "temporary",
        "terminets",
    ],
}

WORK_TIME_OPTIONS = ["Iekļaut visu", "Pilna slodze", "Nepilna slodze"]
WORK_TIME_MARKERS = {
    "Pilna slodze": ["pilna slodze", "full time", "full-time"],
    "Nepilna slodze": ["nepilna slodze", "part time", "part-time", "pusslodze", "0 5 slodze"],
}

LANGUAGE_OPTIONS = ["Iekļaut visu", "Latviešu", "Angļu", "Krievu"]
LANGUAGE_MARKERS = {
    "Latviešu": ["latviesu", "latvian"],
    "Angļu": ["anglu", "english"],
    "Krievu": ["krievu", "russian"],
}

ALERT_RATE_OPTIONS = ["Mēnesī", "Stundā"]
ALERT_WORK_TYPE_OPTIONS = [
    "Darbs pēc mācībām",
    "Prakse",
    "Nepilna slodze",
    "Pilnas slodzes maiņu darbs",
    "Pilna slodze",
    "Noteikts termiņš",
]
ALERT_LANGUAGE_OPTIONS = ["Latviešu", "Angļu", "Krievu", "Franču", "Spāņu"]

ALERT_WORK_TYPE_MARKERS = {
    "Darbs pēc mācībām": ["pec macibam", "students", "studentiem", "vakara maina", "elastigs grafiks"],
    "Pilnas slodzes maiņu darbs": ["mainu darbs", "mainas", "nakts maina", "12h", "24h", "shift"],
    "Noteikts termiņš": ["uz noteiktu laiku", "terminets", "temporary", "fixed term", "projekta darbs"],
}
ALERT_LANGUAGE_MARKERS = {
    "Latviešu": ["latviesu", "latvian"],
    "Angļu": ["anglu", "english"],
    "Krievu": ["krievu", "russian"],
    "Franču": ["francu", "french"],
    "Spāņu": ["spanu", "spanish"],
}

NORMALIZED_CATEGORY_KEYWORDS = {
    category: [normalize_for_match(keyword) for keyword in keywords]
    for category, keywords in CATEGORY_KEYWORDS.items()
}
NORMALIZED_EMPLOYMENT_TYPE_MARKERS = {
    option: [normalize_for_match(marker) for marker in markers]
    for option, markers in EMPLOYMENT_TYPE_MARKERS.items()
}
NORMALIZED_WORK_TIME_MARKERS = {
    option: [normalize_for_match(marker) for marker in markers]
    for option, markers in WORK_TIME_MARKERS.items()
}
NORMALIZED_LANGUAGE_MARKERS = {
    option: [normalize_for_match(marker) for marker in markers]
    for option, markers in LANGUAGE_MARKERS.items()
}
NORMALIZED_CATEGORY_OPTIONS = {normalize_for_match(option): option for option in CATEGORY_OPTIONS}
NORMALIZED_ALERT_WORK_TYPE_MARKERS = {
    option: [normalize_for_match(marker) for marker in markers]
    for option, markers in ALERT_WORK_TYPE_MARKERS.items()
}
NORMALIZED_ALERT_LANGUAGE_MARKERS = {
    option: [normalize_for_match(marker) for marker in markers]
    for option, markers in ALERT_LANGUAGE_MARKERS.items()
}

CITY_LABELS = {
    "adazi": "Ādaži",
    "aizkraukle": "Aizkraukle",
    "aluksne": "Alūksne",
    "baldone": "Baldone",
    "balvi": "Balvi",
    "bauska": "Bauska",
    "cesis": "Cēsis",
    "daugavpils": "Daugavpils",
    "dobele": "Dobele",
    "grobina": "Grobiņa",
    "gulbene": "Gulbene",
    "iecava": "Iecava",
    "jelgava": "Jelgava",
    "jekabpils": "Jēkabpils",
    "jurmala": "Jūrmala",
    "kekava": "Ķekava",
    "kraslava": "Krāslava",
    "kuldiga": "Kuldīga",
    "liepaja": "Liepāja",
    "limbazi": "Limbaži",
    "livani": "Līvāni",
    "ludza": "Ludza",
    "madona": "Madona",
    "marupe": "Mārupe",
    "ogre": "Ogre",
    "olaine": "Olaine",
    "preili": "Preiļi",
    "rezekne": "Rēzekne",
    "riga": "Rīga",
    "salaspils": "Salaspils",
    "saldus": "Saldus",
    "saulkrasti": "Saulkrasti",
    "sigulda": "Sigulda",
    "smiltene": "Smiltene",
    "talsi": "Talsi",
    "tukums": "Tukums",
    "valka": "Valka",
    "valmiera": "Valmiera",
    "ventspils": "Ventspils",
}

NOVADS_TO_CITY = {
    "adazu novads": "adazi",
    "bauskas novads": "bauska",
    "cesu novads": "cesis",
    "dobeles novads": "dobele",
    "jelgavas novads": "jelgava",
    "jekabpils novads": "jekabpils",
    "kekavas novads": "kekava",
    "limbazu novads": "limbazi",
    "ludzas novads": "ludza",
    "livanu novads": "livani",
    "marupes novads": "marupe",
    "ogres novads": "ogre",
    "olaines novads": "olaine",
    "preilu novads": "preili",
    "rezeknes novads": "rezekne",
    "salaspils novads": "salaspils",
    "saulkrastu novads": "saulkrasti",
    "siguldas novads": "sigulda",
    "smiltenes novads": "smiltene",
    "tukuma novads": "tukums",
    "valmieras novads": "valmiera",
}


app = Flask(__name__)
app.config["SECRET_KEY"] = "job-harvester-web-ui"


def parse_int(value: str | None, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def normalize_location_key(value: str) -> str:
    return normalize_for_match(value)


def extract_latvian_city(raw_location: str) -> str | None:
    location = raw_location.strip()
    if not location:
        return None

    location = location.split(",", 1)[0].strip()
    location = location.split(" - ", 1)[0].strip()

    key = normalize_location_key(location)
    key = NOVADS_TO_CITY.get(key, key)
    if key in CITY_LABELS:
        return CITY_LABELS[key]
    return None


def ensure_alerts_table(database_path) -> None:
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vacancy_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL,
                location TEXT,
                categories_json TEXT NOT NULL,
                keywords TEXT,
                min_salary INTEGER NOT NULL,
                salary_rate TEXT NOT NULL,
                work_types_json TEXT NOT NULL,
                languages_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def ensure_favorites_table(database_path) -> None:
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_favorite_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_key TEXT NOT NULL,
                dedupe_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(user_key, dedupe_key)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS ix_user_favorite_jobs_user_key
            ON user_favorite_jobs(user_key)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS ix_user_favorite_jobs_dedupe_key
            ON user_favorite_jobs(dedupe_key)
            """
        )
        conn.commit()


def get_context() -> dict:
    ctx = build_context(CONFIG_PATH, require_sources=False)
    ensure_database(ctx["databasePath"])
    ensure_alerts_table(ctx["databasePath"])
    ensure_favorites_table(ctx["databasePath"])
    return ctx


def build_job_search_text(job: dict) -> str:
    raw_parts = [
        job.get("title"),
        job.get("company"),
        job.get("description"),
        job.get("city"),
        job.get("salary_text"),
    ]
    joined = " ".join(part for part in raw_parts if isinstance(part, str))
    return normalize_for_match(joined)


def detect_employment_type(job_text: str) -> str:
    for employment_type in ["Prakse", "Sezonas darbs", "Projekta darbs"]:
        markers = NORMALIZED_EMPLOYMENT_TYPE_MARKERS.get(employment_type, [])
        if any(marker in job_text for marker in markers):
            return employment_type
    return "Darba līgums"


def detect_work_time(job_text: str) -> str | None:
    if any(marker in job_text for marker in NORMALIZED_WORK_TIME_MARKERS["Nepilna slodze"]):
        return "Nepilna slodze"
    if any(marker in job_text for marker in NORMALIZED_WORK_TIME_MARKERS["Pilna slodze"]):
        return "Pilna slodze"
    return None


def detect_languages(job_text: str) -> set[str]:
    found: set[str] = set()
    for language, markers in NORMALIZED_LANGUAGE_MARKERS.items():
        if any(marker in job_text for marker in markers):
            found.add(language)
    return found


def matches_category_filter(job_text: str, selected_category: str) -> bool:
    category_value = normalize_for_match(selected_category)
    if not category_value:
        return True

    known_category = NORMALIZED_CATEGORY_OPTIONS.get(category_value)
    if known_category:
        keywords = NORMALIZED_CATEGORY_KEYWORDS.get(known_category, [])
        return any(keyword in job_text for keyword in keywords)

    return category_value in job_text


def matches_keyword_filter(job_text: str, keyword: str) -> bool:
    keyword_value = normalize_for_match(keyword)
    if not keyword_value:
        return True
    return keyword_value in job_text


def matches_employment_type_filter(job_text: str, selected: str) -> bool:
    if selected == "Iekļaut visu":
        return True
    return detect_employment_type(job_text) == selected


def matches_work_time_filter(job_text: str, selected: str) -> bool:
    if selected == "Iekļaut visu":
        return True

    detected = detect_work_time(job_text)
    if selected == "Nepilna slodze":
        return detected == "Nepilna slodze"

    if selected == "Pilna slodze":
        return detected in {"Pilna slodze", None}

    return True


def matches_language_filter(job_text: str, selected: str) -> bool:
    if selected == "Iekļaut visu":
        return True

    detected = detect_languages(job_text)
    if not detected:
        # CVMarket saraksta lapā valodas prasība bieži nav atsevišķi pieejama.
        return True
    return selected in detected


def matches_extended_filters(job: dict, filters: dict) -> bool:
    job_text = build_job_search_text(job)
    return all(
        [
            matches_category_filter(job_text, filters["job_category"]),
            matches_keyword_filter(job_text, filters["keyword"]),
            matches_employment_type_filter(job_text, filters["employment_type"]),
            matches_work_time_filter(job_text, filters["work_time"]),
            matches_language_filter(job_text, filters["language"]),
        ]
    )


def get_jobs(filters: dict) -> list[dict]:
    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        base_jobs = query_jobs(
            conn=conn,
            title_contains="",
            city_contains=filters["city_contains"],
            min_salary=filters["min_salary"],
            sort_by="createdAt",
            descending=True,
            top=0,
        )
    return [job for job in base_jobs if matches_extended_filters(job, filters)]


def get_job_by_dedupe_key(dedupe_key: str) -> dict | None:
    key = dedupe_key.strip()
    if not key:
        return None

    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT
                dedupe_key, id, source, title, company, city,
                salary_text, salary_min, salary_max, url, published_at, description, created_at, last_seen_at
            FROM jobs
            WHERE dedupe_key = ?
            LIMIT 1
            """,
            (key,),
        ).fetchone()
    if row is None:
        return None
    return dict(row)


def sanitize_dedupe_keys(raw_values: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        value = clean_line(raw)
        if not value or value in seen:
            continue
        seen.add(value)
        cleaned.append(value)
        if len(cleaned) >= 500:
            break
    return cleaned


def get_favorite_keys_for_user(user_key: str, dedupe_keys: list[str] | None = None) -> set[str]:
    normalized_user_key = clean_line(user_key)
    if not normalized_user_key:
        return set()

    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        if dedupe_keys:
            keys = sanitize_dedupe_keys(dedupe_keys)
            if not keys:
                return set()
            placeholders = ",".join("?" for _ in keys)
            rows = conn.execute(
                f"""
                SELECT dedupe_key
                FROM user_favorite_jobs
                WHERE user_key = ?
                  AND dedupe_key IN ({placeholders})
                """,
                (normalized_user_key, *keys),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT dedupe_key
                FROM user_favorite_jobs
                WHERE user_key = ?
                """,
                (normalized_user_key,),
            ).fetchall()
    return {row[0] for row in rows}


def count_favorites_for_user(user_key: str) -> int:
    normalized_user_key = clean_line(user_key)
    if not normalized_user_key:
        return 0
    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*)
            FROM user_favorite_jobs
            WHERE user_key = ?
            """,
            (normalized_user_key,),
        ).fetchone()
    return int(row[0] if row else 0)


def add_favorite_for_user(user_key: str, dedupe_key: str) -> None:
    normalized_user_key = clean_line(user_key)
    normalized_key = clean_line(dedupe_key)
    if not normalized_user_key or not normalized_key:
        return
    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO user_favorite_jobs (user_key, dedupe_key, created_at)
            VALUES (?, ?, ?)
            """,
            (normalized_user_key, normalized_key, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()


def remove_favorite_for_user(user_key: str, dedupe_key: str) -> None:
    normalized_user_key = clean_line(user_key)
    normalized_key = clean_line(dedupe_key)
    if not normalized_user_key or not normalized_key:
        return
    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        conn.execute(
            """
            DELETE FROM user_favorite_jobs
            WHERE user_key = ? AND dedupe_key = ?
            """,
            (normalized_user_key, normalized_key),
        )
        conn.commit()


def get_favorite_jobs_for_user(user_key: str) -> list[dict]:
    normalized_user_key = clean_line(user_key)
    if not normalized_user_key:
        return []

    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
                j.dedupe_key, j.id, j.source, j.title, j.company, j.city,
                j.salary_text, j.salary_min, j.salary_max, j.url, j.published_at, j.description, j.created_at, j.last_seen_at
            FROM jobs j
            INNER JOIN user_favorite_jobs f ON f.dedupe_key = j.dedupe_key
            WHERE f.user_key = ?
            ORDER BY f.created_at DESC, j.created_at DESC
            """,
            (normalized_user_key,),
        ).fetchall()
    return [dict(row) for row in rows]


def clean_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def dedupe_preserve_order(values: list[str], *, max_items: int = 20, strip_query: bool = False) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = value.strip()
        if not item:
            continue
        key = item
        if strip_query:
            key = key.split("#", 1)[0].split("?", 1)[0]
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= max_items:
            break
    return result


def maybe_fix_mojibake(text: str) -> str:
    markers = ("Ã", "Â", "Ä", "Å", "Ð", "Ñ", "â‚¬")
    if not any(marker in text for marker in markers):
        return text
    try:
        repaired = text.encode("latin1", errors="ignore").decode("utf-8", errors="ignore")
    except UnicodeError:
        return text
    marker_count = sum(text.count(marker) for marker in markers)
    repaired_marker_count = sum(repaired.count(marker) for marker in markers)
    if repaired_marker_count < marker_count:
        return repaired
    return text


def decode_html_payload(payload: bytes, declared_charset: str | None) -> str:
    charsets: list[str] = ["utf-8"]
    if declared_charset:
        charsets.append(str(declared_charset).strip().lower())
    charsets.extend(["cp1257", "windows-1252", "iso-8859-1"])

    last_error: Exception | None = None
    for charset in dedupe_preserve_order(charsets):
        try:
            decoded = payload.decode(charset)
            return maybe_fix_mojibake(decoded)
        except (LookupError, UnicodeDecodeError) as exc:
            last_error = exc
            continue

    if last_error is not None:
        decoded = payload.decode("utf-8", errors="replace")
        return maybe_fix_mojibake(decoded)
    return maybe_fix_mojibake(payload.decode("utf-8", errors="replace"))


def has_local_proxy_target() -> bool:
    proxies = getproxies()
    for key in ("all", "https", "http"):
        proxy = str(proxies.get(key) or "").strip().lower()
        if not proxy:
            continue
        if "127.0.0.1" in proxy or "localhost" in proxy:
            return True
    return False


def is_connection_refused_error(exc: URLError) -> bool:
    reason_text = str(getattr(exc, "reason", exc)).lower()
    markers = (
        "10061",
        "connection refused",
        "actively refused",
        "failed to establish a new connection",
    )
    return any(marker in reason_text for marker in markers)


def read_url_with_proxy_fallback(req: Request, *, timeout: int) -> tuple[bytes, object]:
    try:
        with urlopen(req, timeout=timeout) as response:
            return response.read(), response.headers
    except URLError as exc:
        if not (has_local_proxy_target() and is_connection_refused_error(exc)):
            raise
        # Fallback for broken local proxy (for example 127.0.0.1:port not listening).
        opener = build_opener(ProxyHandler({}))
        with opener.open(req, timeout=timeout) as response:
            return response.read(), response.headers


def fetch_remote_html(url: str) -> str:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "lv-LV,lv;q=0.9,en-US;q=0.7,en;q=0.6",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    req = Request(url=url, method="GET", headers=headers)
    payload, response_headers = read_url_with_proxy_fallback(req, timeout=35)
    declared_charset = response_headers.get_content_charset() if response_headers else None
    return decode_html_payload(payload, declared_charset)


def html_fragment_to_text(fragment: str) -> str:
    text = fragment
    text = re.sub(r"(?is)<script\b.*?</script>", " ", text)
    text = re.sub(r"(?is)<style\b.*?</style>", " ", text)
    text = re.sub(r"(?is)<svg\b.*?</svg>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(?:p|div|h[1-6]|li|ul|ol|tr|table|section|article)>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "- ", text)
    text = re.sub(r"(?i)<h[1-6][^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)

    lines: list[str] = []
    for raw_line in text.splitlines():
        cleaned = clean_line(raw_line)
        if not cleaned:
            continue
        if lines and lines[-1] == cleaned:
            continue
        lines.append(cleaned)

    return "\n".join(lines)


def extract_meta_content(html_content: str, key: str) -> str | None:
    patterns = [
        rf"(?is)<meta[^>]+property=['\"]{re.escape(key)}['\"][^>]+content=['\"]([^'\"]+)['\"]",
        rf"(?is)<meta[^>]+name=['\"]{re.escape(key)}['\"][^>]+content=['\"]([^'\"]+)['\"]",
    ]
    for pattern in patterns:
        match = re.search(pattern, html_content)
        if match:
            return clean_line(unescape(match.group(1)))
    return None


def extract_exact_job_url(html_content: str, page_url: str) -> str:
    canonical_match = re.search(
        r"(?is)<link[^>]+rel=['\"]canonical['\"][^>]*href=['\"]([^'\"]+)['\"]",
        html_content,
    )
    if canonical_match:
        return urljoin(page_url, clean_line(unescape(canonical_match.group(1))))

    og_url = extract_meta_content(html_content, "og:url")
    if og_url:
        return urljoin(page_url, og_url)

    return page_url


def extract_apply_url(html_content: str, page_url: str) -> str | None:
    match = re.search(r"(?is)href=['\"]([^'\"]*application-split[^'\"]*)['\"]", html_content)
    if not match:
        return None
    return urljoin(page_url, clean_line(unescape(match.group(1))))


def extract_job_offer_text(html_content: str) -> str | None:
    patterns = [
        r"(?is)<div[^>]*class=['\"][^'\"]*\bjob-offer\b[^'\"]*['\"][^>]*>(?P<body>.*?)(?:<div[^>]*id=['\"]gallery['\"]|</main>)",
        r"(?is)<div[^>]*class=['\"][^'\"]*\bjob-offer\b[^'\"]*['\"][^>]*>(?P<body>.*?)</div>\s*</div>",
    ]
    candidates: list[str] = []
    for pattern in patterns:
        for match in re.finditer(pattern, html_content):
            body = match.group("body")
            text = html_fragment_to_text(body)
            if len(text) >= 80:
                candidates.append(text)

    if candidates:
        return max(candidates, key=len)

    og_description = extract_meta_content(html_content, "og:description")
    if og_description:
        return og_description
    return None


def extract_job_info_items(html_content: str) -> list[tuple[str, str]]:
    start_match = re.search(r"(?is)<h2[^>]*>[^<]*Inform[^<]*darb[^<]*</h2>", html_content)
    if not start_match:
        return []

    section = html_content[start_match.end() :]
    end_candidates: list[int] = []
    for pattern in [
        r"(?is)<h2[^>]*>[^<]*Citi[^<]*apskat[^<]*</h2>",
        r"(?is)<div\s+class=['\"]mt-7\.5\s+text-center",
        r"(?is)</aside>",
    ]:
        found = re.search(pattern, section)
        if found:
            end_candidates.append(found.start())
    if end_candidates:
        section = section[: min(end_candidates)]

    chunks = re.split(
        r"(?is)<div[^>]*class=['\"][^'\"]*\bflex\b[^'\"]*\bgap-2\.5\b[^'\"]*['\"][^>]*>",
        section,
    )
    info_items: list[tuple[str, str]] = []
    for chunk in chunks[1:]:
        cleaned_chunk = re.sub(r"(?is)<svg\b.*?</svg>", " ", chunk)
        pair_match = re.search(
            r"(?is)<div>\s*<div[^>]*>(?P<label>.*?)</div>\s*<div[^>]*>(?P<value>.*?)</div>\s*</div>",
            cleaned_chunk,
        )
        if not pair_match:
            continue

        label = clean_line(html_fragment_to_text(pair_match.group("label")).replace("\n", " ")).rstrip(":")
        value = clean_line(html_fragment_to_text(pair_match.group("value")).replace("\n", " "))
        if not label or not value:
            continue
        info_items.append((label, value))

    deduped: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for label, value in info_items:
        key = (label.casefold(), value.casefold())
        if key in seen:
            continue
        seen.add(key)
        deduped.append((label, value))
    return deduped


def is_job_image_url(url: str) -> bool:
    normalized = url.lower()
    return (
        "/job_photos/" in normalized
        or "/gfx/tpl_jobs/" in normalized
        or "/job_logos/og_images/" in normalized
        or re.search(r"/job_logos/\d{4}/", normalized) is not None
    )


def extract_job_image_urls(html_content: str, page_url: str) -> list[str]:
    image_urls: list[str] = []
    for match in re.finditer(r"(?is)\b(?:src|href|content)\s*=\s*['\"]([^'\"]+)['\"]", html_content):
        raw_url = clean_line(unescape(match.group(1)))
        if not raw_url:
            continue
        absolute_url = urljoin(page_url, raw_url)
        if not is_job_image_url(absolute_url):
            continue
        image_urls.append(absolute_url)

    og_image = extract_meta_content(html_content, "og:image")
    if og_image:
        image_urls.insert(0, urljoin(page_url, og_image))

    return dedupe_preserve_order(image_urls, max_items=12, strip_query=True)


def parse_remote_job_details(html_content: str, page_url: str) -> dict:
    exact_url = extract_exact_job_url(html_content, page_url)
    return {
        "exact_url": exact_url,
        "description_text": extract_job_offer_text(html_content),
        "info_items": extract_job_info_items(html_content),
        "image_urls": extract_job_image_urls(html_content, exact_url),
        "apply_url": extract_apply_url(html_content, exact_url),
    }


def get_cached_job_details(cache_key: str) -> dict | None:
    cached = JOB_DETAILS_CACHE.get(cache_key)
    if not cached:
        return None
    fetched_at = float(cached.get("fetched_at", 0))
    if time.time() - fetched_at > JOB_DETAILS_CACHE_TTL:
        JOB_DETAILS_CACHE.pop(cache_key, None)
        return None
    payload = cached.get("payload")
    return payload if isinstance(payload, dict) else None


def store_cached_job_details(cache_key: str, payload: dict) -> None:
    JOB_DETAILS_CACHE[cache_key] = {"fetched_at": time.time(), "payload": payload}


def load_live_job_details(job: dict) -> dict:
    source_url = clean_line(str(job.get("url") or ""))
    default_payload = {
        "exact_url": source_url,
        "description_text": None,
        "info_items": [],
        "image_urls": [],
        "apply_url": None,
        "fetch_error": None,
    }
    if not source_url:
        return default_payload

    cache_key = clean_line(str(job.get("dedupe_key") or source_url))
    cached = get_cached_job_details(cache_key)
    if cached is not None:
        return cached

    payload = dict(default_payload)
    try:
        html_content = fetch_remote_html(source_url)
        parsed = parse_remote_job_details(html_content, source_url)
        payload.update(parsed)
    except Exception as exc:  # noqa: BLE001
        payload["fetch_error"] = str(exc)

    store_cached_job_details(cache_key, payload)
    return payload


def get_recent_runs(limit: int = 5) -> list[dict]:
    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
                timestamp,
                fetched,
                matched,
                added,
                updated,
                total_stored,
                errors
            FROM runs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_city_options() -> list[str]:
    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT TRIM(city) AS city
            FROM jobs
            WHERE city IS NOT NULL
              AND TRIM(city) <> ''
            ORDER BY city COLLATE NOCASE ASC
            """
        ).fetchall()
    city_set: set[str] = set()
    for row in rows:
        raw_city = row[0]
        if not raw_city:
            continue
        city = extract_latvian_city(raw_city)
        if city:
            city_set.add(city)
    return sorted(city_set, key=lambda item: item.casefold())


def default_alert_form() -> dict:
    return {
        "email": "",
        "location": "",
        "categories": [],
        "keywords": "",
        "min_salary": 0,
        "salary_rate": ALERT_RATE_OPTIONS[0],
        "work_types": [],
        "languages": [],
    }


def sanitize_multi_select(values: list[str], allowed: list[str]) -> list[str]:
    allowed_set = set(allowed)
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        cleaned = value.strip()
        if not cleaned or cleaned not in allowed_set or cleaned in seen:
            continue
        seen.add(cleaned)
        result.append(cleaned)
    return result


def read_alert_form_from_request() -> dict:
    salary_rate = request.form.get("alert_salary_rate", ALERT_RATE_OPTIONS[0]).strip()
    if salary_rate not in ALERT_RATE_OPTIONS:
        salary_rate = ALERT_RATE_OPTIONS[0]

    return {
        "email": request.form.get("alert_email", "").strip(),
        "location": request.form.get("alert_location", "").strip(),
        "categories": sanitize_multi_select(request.form.getlist("alert_categories"), CATEGORY_OPTIONS),
        "keywords": request.form.get("alert_keywords", "").strip(),
        "min_salary": parse_int(request.form.get("alert_min_salary"), 0),
        "salary_rate": salary_rate,
        "work_types": sanitize_multi_select(request.form.getlist("alert_work_types"), ALERT_WORK_TYPE_OPTIONS),
        "languages": sanitize_multi_select(request.form.getlist("alert_languages"), ALERT_LANGUAGE_OPTIONS),
    }


def validate_alert_form(form: dict) -> list[str]:
    errors: list[str] = []
    email = form.get("email", "")
    if not email:
        errors.append("Lūdzu ievadi e-pastu.")
    elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        errors.append("Lūdzu ievadi korektu e-pasta adresi.")
    return errors


def save_vacancy_alert(form: dict) -> None:
    ctx = get_context()
    now = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(ctx["databasePath"]) as conn:
        conn.execute(
            """
            INSERT INTO vacancy_alerts (
                email, location, categories_json, keywords, min_salary, salary_rate, work_types_json, languages_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                form["email"],
                form["location"] or None,
                json.dumps(form["categories"], ensure_ascii=False),
                form["keywords"] or None,
                max(0, int(form["min_salary"])),
                form["salary_rate"],
                json.dumps(form["work_types"], ensure_ascii=False),
                json.dumps(form["languages"], ensure_ascii=False),
                now,
            ),
        )
        conn.commit()


def parse_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def get_smtp_settings() -> dict:
    ctx = get_context()
    smtp_cfg = (((ctx["config"].get("notifications") or {}).get("smtp")) or {})

    host = str(smtp_cfg.get("host", "")).strip()
    port = parse_int(str(smtp_cfg.get("port", "587")), 587)
    username = str(smtp_cfg.get("username", "")).strip()
    password = str(smtp_cfg.get("password", ""))
    from_email = str(smtp_cfg.get("fromEmail", "")).strip()
    from_name = str(smtp_cfg.get("fromName", "Vakanču Paziņojumi")).strip() or "Vakanču Paziņojumi"
    use_tls = parse_bool(smtp_cfg.get("useTls"), True)
    use_ssl = parse_bool(smtp_cfg.get("useSsl"), False)
    enabled = parse_bool(smtp_cfg.get("enabled"), False)

    return {
        "enabled": enabled,
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "from_email": from_email,
        "from_name": from_name,
        "use_tls": use_tls,
        "use_ssl": use_ssl,
    }


def parse_next_target(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        return None
    if not parsed.path.startswith("/") or parsed.path.startswith("//"):
        return None
    return value


def get_auth_settings() -> dict:
    ctx = get_context()
    auth_cfg = (((ctx["config"].get("notifications") or {}).get("auth")) or {})

    def provider_settings(name: str) -> dict:
        provider_cfg = (auth_cfg.get(name) or {})
        return {
            "enabled": parse_bool(provider_cfg.get("enabled"), False),
            "client_id": str(provider_cfg.get("clientId", "")).strip(),
            "client_secret": str(provider_cfg.get("clientSecret", "")).strip(),
            "redirect_uri": str(provider_cfg.get("redirectUri", "")).strip(),
        }

    return {
        "google": provider_settings("google"),
        "facebook": provider_settings("facebook"),
    }


def http_json_request(
    *,
    url: str,
    method: str = "GET",
    headers: dict | None = None,
    form_data: dict | None = None,
) -> dict:
    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)

    payload = None
    if form_data is not None:
        payload = urlencode(form_data).encode("utf-8")
        request_headers["Content-Type"] = "application/x-www-form-urlencoded"

    req = Request(url=url, method=method, data=payload, headers=request_headers)
    try:
        response_payload, response_headers = read_url_with_proxy_fallback(req, timeout=30)
        charset = response_headers.get_content_charset() if response_headers else "utf-8"
        raw = response_payload.decode(charset or "utf-8", errors="replace")
    except HTTPError as exc:
        charset = exc.headers.get_content_charset() if exc.headers else "utf-8"
        body = exc.read().decode(charset or "utf-8", errors="replace")
        raise RuntimeError(f"{exc.code}: {body[:250]}") from exc
    except URLError as exc:
        raise RuntimeError(f"Network error: {exc}") from exc

    text = raw.strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        parsed = parse_qs(text, keep_blank_values=True)
        return {key: values[0] if values else "" for key, values in parsed.items()}


def load_current_auth_user() -> dict | None:
    if not has_request_context():
        return None
    auth_user = session.get("auth_user")
    if isinstance(auth_user, dict):
        return auth_user
    return None


def resolve_auth_user_key(auth_user: dict | None) -> str | None:
    if not isinstance(auth_user, dict):
        return None

    provider = clean_line(str(auth_user.get("provider") or "auth")).lower()
    user_id = clean_line(str(auth_user.get("id") or ""))
    email = clean_line(str(auth_user.get("email") or "")).lower()

    if user_id:
        return f"{provider}:{user_id}"
    if email:
        return f"email:{email}"
    return None


def get_current_user_key() -> str | None:
    return resolve_auth_user_key(load_current_auth_user())


def store_auth_user(*, provider: str, profile: dict, oauth_meta: dict | None = None) -> None:
    user_id = str(profile.get("sub") or profile.get("id") or "").strip()
    email = str(profile.get("email") or "").strip()
    name = str(profile.get("name") or "").strip() or email or "Lietotājs"
    picture = str(profile.get("picture") or "").strip() or None

    auth_user = {
        "provider": provider,
        "id": user_id,
        "email": email,
        "name": name,
        "picture": picture,
        "loginAt": datetime.now().isoformat(timespec="seconds"),
    }
    if provider == "google" and isinstance(oauth_meta, dict):
        google_access_token = str(oauth_meta.get("access_token") or "").strip()
        google_scope = str(oauth_meta.get("scope") or "").strip()
        if google_access_token:
            auth_user["google_access_token"] = google_access_token
        if google_scope:
            auth_user["google_scope"] = google_scope
    session["auth_user"] = auth_user


def google_exchange_code_for_profile(code: str, redirect_uri: str, provider_cfg: dict) -> dict:
    token_payload = http_json_request(
        url=GOOGLE_TOKEN_URL,
        method="POST",
        form_data={
            "code": code,
            "client_id": provider_cfg["client_id"],
            "client_secret": provider_cfg["client_secret"],
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
    )
    access_token = str(token_payload.get("access_token") or "").strip()
    if not access_token:
        raise RuntimeError("Google token exchange failed.")

    profile = http_json_request(
        url=GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    if not profile:
        raise RuntimeError("Google user profile was empty.")
    return {
        "profile": profile,
        "access_token": access_token,
        "scope": str(token_payload.get("scope") or "").strip(),
    }


def facebook_exchange_code_for_profile(code: str, redirect_uri: str, provider_cfg: dict) -> dict:
    # Facebook token endpoint expects query params in URL.
    token_url = (
        f"{FACEBOOK_TOKEN_URL}?"
        + urlencode(
            {
                "client_id": provider_cfg["client_id"],
                "client_secret": provider_cfg["client_secret"],
                "redirect_uri": redirect_uri,
                "code": code,
            }
        )
    )
    token_payload = http_json_request(url=token_url)
    access_token = str(token_payload.get("access_token") or "").strip()
    if not access_token:
        raise RuntimeError("Facebook token exchange failed.")

    profile_url = (
        f"{FACEBOOK_USERINFO_URL}?"
        + urlencode(
            {
                "fields": "id,name,email,picture.type(large)",
                "access_token": access_token,
            }
        )
    )
    profile = http_json_request(url=profile_url)
    picture_data = (((profile.get("picture") or {}).get("data")) or {})
    picture_url = picture_data.get("url")
    if picture_url and not profile.get("picture"):
        profile["picture"] = picture_url
    elif picture_url:
        profile["picture"] = picture_url
    if not profile:
        raise RuntimeError("Facebook user profile was empty.")
    return profile


def matches_alert_categories(job_text: str, categories: list[str]) -> bool:
    if not categories:
        return True
    return any(matches_category_filter(job_text, category) for category in categories)


def parse_keywords_to_terms(raw_keywords: str) -> list[str]:
    if not raw_keywords.strip():
        return []
    values = []
    for part in raw_keywords.split(","):
        item = normalize_for_match(part)
        if item:
            values.append(item)
    return values


def matches_alert_keywords(job_text: str, terms: list[str]) -> bool:
    if not terms:
        return True
    return any(term in job_text for term in terms)


def matches_alert_salary_rate(job: dict, salary_rate: str) -> bool:
    if salary_rate not in ALERT_RATE_OPTIONS:
        return True

    salary_text = normalize_for_match(job.get("salary_text"))
    if not salary_text:
        return True

    if salary_rate == "Stundā":
        hourly_markers = ["st", "stunda", "hour", "hourly"]
        return any(marker in salary_text.split() for marker in hourly_markers) or " hour " in f" {salary_text} "

    monthly_markers = ["men", "menesi", "month", "monthly"]
    return any(marker in salary_text for marker in monthly_markers)


def matches_alert_work_types(job_text: str, selected_work_types: list[str]) -> bool:
    if not selected_work_types:
        return True

    detected_employment = detect_employment_type(job_text)
    detected_work_time = detect_work_time(job_text)

    for work_type in selected_work_types:
        if work_type == "Prakse" and detected_employment == "Prakse":
            return True
        if work_type == "Nepilna slodze" and detected_work_time == "Nepilna slodze":
            return True
        if work_type == "Pilna slodze" and detected_work_time in {"Pilna slodze", None}:
            return True
        if work_type == "Noteikts termiņš" and (
            detected_employment == "Projekta darbs"
            or any(marker in job_text for marker in NORMALIZED_ALERT_WORK_TYPE_MARKERS["Noteikts termiņš"])
        ):
            return True
        if work_type in {"Darbs pēc mācībām", "Pilnas slodzes maiņu darbs"} and any(
            marker in job_text for marker in NORMALIZED_ALERT_WORK_TYPE_MARKERS[work_type]
        ):
            return True

    return False


def detect_alert_languages(job_text: str) -> set[str]:
    found: set[str] = set()
    for language, markers in NORMALIZED_ALERT_LANGUAGE_MARKERS.items():
        if any(marker in job_text for marker in markers):
            found.add(language)
    return found


def matches_alert_languages(job_text: str, selected_languages: list[str]) -> bool:
    if not selected_languages:
        return True
    detected = detect_alert_languages(job_text)
    if not detected:
        # Saraksta skatā valodas prasības bieži nav pilnībā pieejamas.
        return True
    return any(language in detected for language in selected_languages)


def get_alert_matching_jobs(alert_form: dict, limit: int = 12) -> list[dict]:
    ctx = get_context()
    with sqlite3.connect(ctx["databasePath"]) as conn:
        base_jobs = query_jobs(
            conn=conn,
            title_contains="",
            city_contains=alert_form["location"],
            min_salary=max(0, int(alert_form["min_salary"])),
            sort_by="createdAt",
            descending=True,
            top=0,
        )

    keyword_terms = parse_keywords_to_terms(alert_form["keywords"])
    matched: list[dict] = []
    for job in base_jobs:
        job_text = build_job_search_text(job)
        if not matches_alert_categories(job_text, alert_form["categories"]):
            continue
        if not matches_alert_keywords(job_text, keyword_terms):
            continue
        if not matches_alert_salary_rate(job, alert_form["salary_rate"]):
            continue
        if not matches_alert_work_types(job_text, alert_form["work_types"]):
            continue
        if not matches_alert_languages(job_text, alert_form["languages"]):
            continue

        matched.append(job)
        if len(matched) >= limit:
            break

    return matched


def build_alert_summary_lines(alert_form: dict) -> list[str]:
    return [
        f"Atrašanās vieta: {alert_form['location'] or 'Nav norādīta'}",
        f"Kategorijas: {', '.join(alert_form['categories']) if alert_form['categories'] else 'Visas'}",
        f"Atslēgvārdi: {alert_form['keywords'] or 'Nav norādīti'}",
        f"Alga, sākot no: {max(0, int(alert_form['min_salary']))} ({alert_form['salary_rate']})",
        f"Darba veids: {', '.join(alert_form['work_types']) if alert_form['work_types'] else 'Visi'}",
        f"Valodas: {', '.join(alert_form['languages']) if alert_form['languages'] else 'Visas'}",
    ]


def build_alert_email_body(alert_form: dict, jobs: list[dict]) -> str:
    lines = [
        "Jauns paziņojums par vakancēm ir saglabāts.",
        "",
        "Tavi izvēlētie filtri:",
        *build_alert_summary_lines(alert_form),
        "",
        f"Atrastas vakances: {len(jobs)} (rādām līdz 12)",
        "",
    ]

    if jobs:
        for index, job in enumerate(jobs, start=1):
            lines.extend(
                [
                    f"{index}. {job.get('title') or '-'}",
                    f"   Uzņēmums: {job.get('company') or '-'}",
                    f"   Pilsēta: {job.get('city') or '-'}",
                    f"   Alga: {job.get('salary_text') or '-'}",
                    f"   Saite: {job.get('url') or '-'}",
                    "",
                ]
            )
    else:
        lines.append("Pašlaik pēc filtra vakances netika atrastas.")

    lines.extend(
        [
            "",
            "Paziņojums izveidots Job Harvester sistēmā.",
        ]
    )
    return "\n".join(lines)


def send_email_message(*, to_email: str, subject: str, body: str, smtp: dict) -> tuple[bool, str | None]:
    if not smtp["enabled"]:
        return False, "SMTP ir izslēgts (`notifications.smtp.enabled=false`)."

    if not smtp["host"] or not smtp["from_email"]:
        return False, "SMTP nav nokonfigurēts (host/fromEmail)."

    if smtp["username"] and not smtp["password"]:
        return False, "SMTP nav parole (`notifications.smtp.password`)."

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((smtp["from_name"], smtp["from_email"]))
    message["To"] = to_email
    message.set_content(body)

    try:
        if smtp["use_ssl"]:
            with smtplib.SMTP_SSL(
                host=smtp["host"],
                port=smtp["port"],
                timeout=30,
                context=ssl.create_default_context(),
            ) as server:
                if smtp["username"]:
                    server.login(smtp["username"], smtp["password"])
                server.send_message(message)
        else:
            with smtplib.SMTP(host=smtp["host"], port=smtp["port"], timeout=30) as server:
                if smtp["use_tls"]:
                    server.starttls(context=ssl.create_default_context())
                if smtp["username"]:
                    server.login(smtp["username"], smtp["password"])
                server.send_message(message)
    except Exception as exc:  # noqa: BLE001
        error_text = str(exc)
        normalized = error_text.lower()
        if "application-specific password required" in normalized or "invalidsecondfactor" in normalized:
            return (
                False,
                "Google SMTP pieprasa App Password. Izveido 16 simbolu App Password savā Google kontā un ieliec to `notifications.smtp.password`.",
            )
        return False, error_text

    return True, None


def has_google_gmail_send_scope(scope_text: str) -> bool:
    scopes = {item.strip() for item in str(scope_text or "").split() if item.strip()}
    return "https://www.googleapis.com/auth/gmail.send" in scopes


def send_email_via_google_api(
    *,
    access_token: str,
    from_email: str,
    from_name: str,
    to_email: str,
    subject: str,
    body: str,
) -> tuple[bool, str | None]:
    if not access_token:
        return False, "Google piekļuves tokens nav pieejams."
    if not from_email:
        return False, "Google kontam nav e-pasta adreses."

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((from_name, from_email))
    message["To"] = to_email
    message.set_content(body)

    encoded_message = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    payload = json.dumps({"raw": encoded_message}).encode("utf-8")
    req = Request(
        url="https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        method="POST",
        data=payload,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        read_url_with_proxy_fallback(req, timeout=30)
    except HTTPError as exc:
        charset = exc.headers.get_content_charset() if exc.headers else "utf-8"
        body_text = exc.read().decode(charset or "utf-8", errors="replace")
        return False, f"Gmail API kļūda {exc.code}: {body_text[:200]}"
    except URLError as exc:
        return False, f"Gmail API tīkla kļūda: {exc}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)

    return True, None


def send_email_via_google_session(*, to_email: str, subject: str, body: str) -> tuple[bool, str | None]:
    auth_user = load_current_auth_user()
    if not isinstance(auth_user, dict):
        return False, "Ielogojies ar Google, lai sūtītu paziņojumus bez SMTP paroles."
    if str(auth_user.get("provider") or "").strip().lower() != "google":
        return False, "Aktīvajā kontā nav Google ielogošanās."

    access_token = str(auth_user.get("google_access_token") or "").strip()
    scope_text = str(auth_user.get("google_scope") or "").strip()
    if not has_google_gmail_send_scope(scope_text):
        return False, "Google kontam nav Gmail sūtīšanas tiesību. Izlogojies un ielogojies ar Google vēlreiz."

    from_email = str(auth_user.get("email") or "").strip()
    from_name = str(auth_user.get("name") or from_email or "Vakanču Paziņojumi").strip()
    return send_email_via_google_api(
        access_token=access_token,
        from_email=from_email,
        from_name=from_name,
        to_email=to_email,
        subject=subject,
        body=body,
    )


def send_alert_email(alert_form: dict) -> tuple[bool, str | None]:
    jobs = get_alert_matching_jobs(alert_form, limit=12)
    smtp = get_smtp_settings()
    subject = "Jauns paziņojums par vakancēm"
    body = build_alert_email_body(alert_form, jobs)
    smtp_error: str | None = None
    google_error: str | None = None
    auth_user = load_current_auth_user()
    google_session_available = (
        isinstance(auth_user, dict)
        and str(auth_user.get("provider") or "").strip().lower() == "google"
    )

    # Try SMTP only when minimal required fields are present.
    smtp_can_send = bool(
        smtp.get("enabled")
        and smtp.get("host")
        and smtp.get("from_email")
        and ((not smtp.get("username")) or smtp.get("password"))
    )
    if smtp_can_send:
        smtp_sent, smtp_error = send_email_message(
            to_email=alert_form["email"],
            subject=subject,
            body=body,
            smtp=smtp,
        )
        if smtp_sent:
            return True, None
        if not google_session_available:
            return False, smtp_error or "SMTP sūtīšana neizdevās."
    else:
        smtp_error = "SMTP nav pilnībā nokonfigurēts."

    if google_session_available:
        google_sent, google_error = send_email_via_google_session(
            to_email=alert_form["email"],
            subject=subject,
            body=body,
        )
        if google_sent:
            return True, None

    if smtp_error and google_error:
        return False, f"SMTP: {smtp_error} | Google: {google_error}"
    if smtp_error:
        return False, smtp_error
    if google_error:
        return False, google_error
    return False, "Lai nosūtītu e-pastu, ielogojies ar Google vai aizpildi SMTP paroli konfigurācijā (`notifications.smtp.password`)."


def read_filters_from_request() -> dict:
    employment_type = request.values.get("employment_type", "Iekļaut visu").strip()
    if employment_type not in EMPLOYMENT_TYPE_OPTIONS:
        employment_type = "Iekļaut visu"

    work_time = request.values.get("work_time", "Iekļaut visu").strip()
    if work_time not in WORK_TIME_OPTIONS:
        work_time = "Iekļaut visu"

    language = request.values.get("language", "Iekļaut visu").strip()
    if language not in LANGUAGE_OPTIONS:
        language = "Iekļaut visu"

    return {
        "job_category": request.values.get("job_category", "").strip(),
        "city_contains": request.values.get("city_contains", "").strip(),
        "min_salary": parse_int(request.values.get("min_salary"), 0),
        "employment_type": employment_type,
        "work_time": work_time,
        "language": language,
        "keyword": request.values.get("keyword", "").strip(),
    }


def default_filters() -> dict:
    return {
        "job_category": "",
        "city_contains": "",
        "min_salary": 0,
        "employment_type": "Iekļaut visu",
        "work_time": "Iekļaut visu",
        "language": "Iekļaut visu",
        "keyword": "",
    }


def filters_to_query(filters: dict) -> str:
    query = {
        "job_category": filters["job_category"],
        "city_contains": filters["city_contains"],
        "min_salary": str(filters["min_salary"]),
        "employment_type": filters["employment_type"],
        "work_time": filters["work_time"],
        "language": filters["language"],
        "keyword": filters["keyword"],
    }
    return urlencode(query)


def build_page_numbers(total_pages: int, current_page: int, max_links: int = 9) -> list[int]:
    if total_pages <= 0:
        return [1]
    if total_pages <= max_links:
        return list(range(1, total_pages + 1))

    half = max_links // 2
    start = max(1, current_page - half)
    end = start + max_links - 1
    if end > total_pages:
        end = total_pages
        start = end - max_links + 1
    return list(range(start, end + 1))


@app.context_processor
def inject_auth_user() -> dict:
    auth_user = load_current_auth_user()
    user_key = resolve_auth_user_key(auth_user)
    favorite_count = count_favorites_for_user(user_key) if user_key else 0
    auth_settings = get_auth_settings()
    return {
        "auth_user": auth_user,
        "favorite_count": favorite_count,
        "auth_settings": auth_settings,
    }


@app.post("/auth/local/login")
def auth_local_login():
    return_to = parse_next_target(request.form.get("next")) or url_for("index")
    email = clean_line(request.form.get("email", ""))
    password = request.form.get("password", "")

    if not email or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        flash("Lūdzu ievadi korektu e-pasta adresi.", "warning")
        return redirect(return_to)
    if len(password.strip()) < 4:
        flash("Parolei jābūt vismaz 4 simboli.", "warning")
        return redirect(return_to)

    profile = {
        "id": email.lower(),
        "email": email,
        "name": email.split("@", 1)[0],
    }
    store_auth_user(provider="local", profile=profile)
    flash("Veiksmīgi ielogojies ar e-pastu.", "success")
    return redirect(return_to)


@app.post("/auth/local/register")
def auth_local_register():
    return_to = parse_next_target(request.form.get("next")) or url_for("index")
    email = clean_line(request.form.get("email", ""))
    password = request.form.get("password", "")
    role = clean_line(request.form.get("role", "jobseeker")).lower()
    if role not in {"jobseeker", "employer"}:
        role = "jobseeker"

    if not email or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        flash("Lūdzu ievadi korektu e-pasta adresi.", "warning")
        return redirect(return_to)
    if len(password.strip()) < 4:
        flash("Parolei jābūt vismaz 4 simboli.", "warning")
        return redirect(return_to)

    role_label = "Darba meklētājs" if role == "jobseeker" else "Darba devējs"
    profile = {
        "id": f"{role}:{email.lower()}",
        "email": email,
        "name": f"{email.split('@', 1)[0]} ({role_label})",
    }
    store_auth_user(provider="local", profile=profile)
    flash("Konts izveidots un ielogošanās veiksmīga.", "success")
    return redirect(return_to)


@app.get("/auth/google/start")
def auth_google_start():
    auth_cfg = get_auth_settings()["google"]
    if not auth_cfg["enabled"]:
        flash("Google ielogošanās vēl nav aktivizēta konfigurācijā.", "warning")
        return redirect(url_for("index"))
    if not auth_cfg["client_id"] or not auth_cfg["client_secret"]:
        flash("Google ielogošanās nav pilnībā nokonfigurēta.", "warning")
        return redirect(url_for("index"))

    redirect_uri = auth_cfg["redirect_uri"] or url_for("auth_google_callback", _external=True)
    state = secrets.token_urlsafe(24)
    session["oauth_google_state"] = state
    session["auth_return_to"] = parse_next_target(request.args.get("next")) or url_for("index")

    auth_url = (
        f"{GOOGLE_AUTH_URL}?"
        + urlencode(
            {
                "client_id": auth_cfg["client_id"],
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "access_type": "online",
                "prompt": "select_account",
            }
        )
    )
    return redirect(auth_url)


@app.get("/auth/google/callback")
def auth_google_callback():
    expected_state = session.pop("oauth_google_state", None)
    received_state = request.args.get("state")
    return_to = parse_next_target(session.pop("auth_return_to", None)) or url_for("index")

    if expected_state is None or received_state != expected_state:
        flash("Google ielogošanās neizdevās: nederīgs state.", "error")
        return redirect(return_to)

    if request.args.get("error"):
        flash(f"Google ielogošanās atcelta: {request.args.get('error')}", "warning")
        return redirect(return_to)

    code = request.args.get("code", "").strip()
    if not code:
        flash("Google ielogošanās neizdevās: nav autorizācijas koda.", "error")
        return redirect(return_to)

    auth_cfg = get_auth_settings()["google"]
    redirect_uri = auth_cfg["redirect_uri"] or url_for("auth_google_callback", _external=True)

    try:
        google_result = google_exchange_code_for_profile(code, redirect_uri, auth_cfg)
        store_auth_user(
            provider="google",
            profile=google_result["profile"],
            oauth_meta=google_result,
        )
        flash("Veiksmīgi ielogojies ar Google.", "success")
    except Exception as exc:  # noqa: BLE001
        flash(f"Google ielogošanās neizdevās: {exc}", "error")

    return redirect(return_to)


@app.get("/auth/facebook/start")
def auth_facebook_start():
    auth_cfg = get_auth_settings()["facebook"]
    if not auth_cfg["enabled"]:
        flash("Facebook ielogošanās vēl nav aktivizēta konfigurācijā.", "warning")
        return redirect(url_for("index"))
    if not auth_cfg["client_id"] or not auth_cfg["client_secret"]:
        flash("Facebook ielogošanās nav pilnībā nokonfigurēta.", "warning")
        return redirect(url_for("index"))

    redirect_uri = auth_cfg["redirect_uri"] or url_for("auth_facebook_callback", _external=True)
    state = secrets.token_urlsafe(24)
    session["oauth_facebook_state"] = state
    session["auth_return_to"] = parse_next_target(request.args.get("next")) or url_for("index")

    auth_url = (
        f"{FACEBOOK_AUTH_URL}?"
        + urlencode(
            {
                "client_id": auth_cfg["client_id"],
                "redirect_uri": redirect_uri,
                "state": state,
                "response_type": "code",
                "scope": "email,public_profile",
            }
        )
    )
    return redirect(auth_url)


@app.get("/auth/facebook/callback")
def auth_facebook_callback():
    expected_state = session.pop("oauth_facebook_state", None)
    received_state = request.args.get("state")
    return_to = parse_next_target(session.pop("auth_return_to", None)) or url_for("index")

    if expected_state is None or received_state != expected_state:
        flash("Facebook ielogošanās neizdevās: nederīgs state.", "error")
        return redirect(return_to)

    if request.args.get("error"):
        flash(f"Facebook ielogošanās atcelta: {request.args.get('error')}", "warning")
        return redirect(return_to)

    code = request.args.get("code", "").strip()
    if not code:
        flash("Facebook ielogošanās neizdevās: nav autorizācijas koda.", "error")
        return redirect(return_to)

    auth_cfg = get_auth_settings()["facebook"]
    redirect_uri = auth_cfg["redirect_uri"] or url_for("auth_facebook_callback", _external=True)
    try:
        profile = facebook_exchange_code_for_profile(code, redirect_uri, auth_cfg)
        store_auth_user(provider="facebook", profile=profile)
        flash("Veiksmīgi ielogojies ar Facebook.", "success")
    except Exception as exc:  # noqa: BLE001
        flash(f"Facebook ielogošanās neizdevās: {exc}", "error")

    return redirect(return_to)


@app.get("/auth/logout")
def auth_logout():
    session.pop("auth_user", None)
    session.pop("auth_return_to", None)
    session.pop("oauth_google_state", None)
    session.pop("oauth_facebook_state", None)
    flash("Tu esi izlogots.", "success")
    return redirect(url_for("index"))


@app.get("/")
def index():
    filters = read_filters_from_request()
    city_options = get_city_options()
    if filters["city_contains"] and filters["city_contains"] not in city_options:
        filters["city_contains"] = ""

    all_jobs = get_jobs(filters)
    jobs_total = len(all_jobs)
    runs = get_recent_runs()
    page = parse_int(request.args.get("page"), 1)
    if page < 1:
        page = 1

    total_pages = max(1, (jobs_total + JOBS_PER_PAGE - 1) // JOBS_PER_PAGE)
    if page > total_pages:
        page = total_pages

    start_index = (page - 1) * JOBS_PER_PAGE
    end_index = start_index + JOBS_PER_PAGE
    jobs = all_jobs[start_index:end_index]
    user_key = get_current_user_key()
    favorite_keys = set()
    if user_key:
        favorite_keys = get_favorite_keys_for_user(
            user_key,
            [str(job.get("dedupe_key") or "") for job in jobs],
        )
    page_numbers = build_page_numbers(total_pages, page)
    filters_query = filters_to_query(filters)
    pagination_prefix = url_for("index") + "?" + filters_query + "&page="
    return render_template(
        "index.html",
        page_mode="jobs",
        jobs=jobs,
        jobs_total=jobs_total,
        runs=runs,
        filters=filters,
        category_options=CATEGORY_OPTIONS,
        city_options=city_options,
        employment_type_options=EMPLOYMENT_TYPE_OPTIONS,
        work_time_options=WORK_TIME_OPTIONS,
        language_options=LANGUAGE_OPTIONS,
        jobs_per_page=JOBS_PER_PAGE,
        current_page=page,
        total_pages=total_pages,
        page_numbers=page_numbers,
        filters_query=filters_query,
        favorite_keys=favorite_keys,
        pagination_prefix=pagination_prefix,
    )


@app.get("/alerts")
def alerts_page():
    city_options = get_city_options()
    alert_form = session.pop("alert_form", None)
    if not isinstance(alert_form, dict):
        alert_form = default_alert_form()

    return render_template(
        "index.html",
        page_mode="alerts",
        alert_form=alert_form,
        category_options=CATEGORY_OPTIONS,
        city_options=city_options,
        alert_rate_options=ALERT_RATE_OPTIONS,
        alert_work_type_options=ALERT_WORK_TYPE_OPTIONS,
        alert_language_options=ALERT_LANGUAGE_OPTIONS,
    )


@app.get("/favorites")
def favorites_page():
    user_key = get_current_user_key()
    if not user_key:
        flash("Lai redzētu saglabātos darbus, ielogojies savā kontā.", "warning")
        return redirect(url_for("index"))

    all_jobs = get_favorite_jobs_for_user(user_key)
    jobs_total = len(all_jobs)
    page = parse_int(request.args.get("page"), 1)
    if page < 1:
        page = 1

    total_pages = max(1, (jobs_total + JOBS_PER_PAGE - 1) // JOBS_PER_PAGE)
    if page > total_pages:
        page = total_pages

    start_index = (page - 1) * JOBS_PER_PAGE
    end_index = start_index + JOBS_PER_PAGE
    jobs = all_jobs[start_index:end_index]
    favorite_keys = {str(job.get("dedupe_key") or "") for job in jobs}
    page_numbers = build_page_numbers(total_pages, page)
    pagination_prefix = url_for("favorites_page") + "?page="

    return render_template(
        "index.html",
        page_mode="favorites",
        jobs=jobs,
        jobs_total=jobs_total,
        runs=[],
        filters=default_filters(),
        category_options=CATEGORY_OPTIONS,
        city_options=get_city_options(),
        employment_type_options=EMPLOYMENT_TYPE_OPTIONS,
        work_time_options=WORK_TIME_OPTIONS,
        language_options=LANGUAGE_OPTIONS,
        jobs_per_page=JOBS_PER_PAGE,
        current_page=page,
        total_pages=total_pages,
        page_numbers=page_numbers,
        filters_query=filters_to_query(default_filters()),
        favorite_keys=favorite_keys,
        pagination_prefix=pagination_prefix,
    )


@app.get("/job")
def job_page():
    dedupe_key = request.args.get("key", "").strip()
    job = get_job_by_dedupe_key(dedupe_key)
    if job is None:
        flash("Vakance nav atrasta.", "warning")
        return redirect(url_for("index"))

    live_details = load_live_job_details(job)
    exact_url = live_details.get("exact_url") or job.get("url")
    description_text = live_details.get("description_text") or job.get("description") or ""
    info_items = live_details.get("info_items") or []
    image_urls = live_details.get("image_urls") or []
    apply_url = live_details.get("apply_url")

    back_url = parse_next_target(request.args.get("back")) or url_for("index")
    return render_template(
        "job.html",
        job=job,
        back_url=back_url,
        exact_url=exact_url,
        description_text=description_text,
        info_items=info_items,
        image_urls=image_urls,
        apply_url=apply_url,
        fetch_error=live_details.get("fetch_error"),
    )


@app.post("/favorites/toggle")
def toggle_favorite():
    next_url = parse_next_target(request.form.get("next")) or url_for("index")
    user_key = get_current_user_key()
    if not user_key:
        flash("Lai saglabātu favorītos, ielogojies savā kontā.", "warning")
        return redirect(next_url)

    dedupe_key = clean_line(request.form.get("dedupe_key", ""))
    if not dedupe_key:
        flash("Neizdevās noteikt vakanci.", "error")
        return redirect(next_url)

    if get_job_by_dedupe_key(dedupe_key) is None:
        flash("Vakance nav atrasta.", "warning")
        return redirect(next_url)

    already_saved = dedupe_key in get_favorite_keys_for_user(user_key, [dedupe_key])
    if already_saved:
        remove_favorite_for_user(user_key, dedupe_key)
        flash("Vakance noņemta no favorītiem.", "success")
    else:
        add_favorite_for_user(user_key, dedupe_key)
        flash("Vakance saglabāta favorītos.", "success")
    return redirect(next_url)


@app.post("/alerts/save")
def save_alert():
    alert_form = read_alert_form_from_request()
    errors = validate_alert_form(alert_form)
    if errors:
        session["alert_form"] = alert_form
        flash(errors[0], "error")
        return redirect(url_for("alerts_page"))

    save_vacancy_alert(alert_form)
    sent, send_error = send_alert_email(alert_form)
    if sent:
        flash("Paziņojums saglabāts un e-pasts nosūtīts.", "success")
    else:
        flash(
            f"Paziņojums saglabāts, bet e-pastu neizdevās nosūtīt: {send_error}",
            "warning",
        )
    return redirect(url_for("index"))


@app.post("/run")
def run_now():
    filters = read_filters_from_request()
    try:
        run_result = run_harvest(CONFIG_PATH)
        flash(
            (
                f"Harvest complete: fetched={run_result['fetched']}, matched={run_result['matched']}, "
                f"added={run_result['added']}, updated={run_result['updated']}, errors={run_result['errors']}"
            ),
            "success",
        )
    except Exception as exc:  # noqa: BLE001
        flash(f"Harvest failed: {exc}", "error")
    return redirect(url_for("index") + "?" + filters_to_query(filters))


EXPORT_FIELD_NAMES = [
    "Amata nosaukums",
    "Uzņēmums",
    "Alga",
    "Atrašanās vieta",
    "Saite",
    "Publicēts",
]


def clean_export_value(value) -> str:
    text = str(value or "")
    text = maybe_fix_mojibake(text)
    text = text.replace("\xa0", " ")
    text = text.replace("\r", " ").replace("\n", " ")
    return clean_line(text)


def format_export_datetime(value) -> str:
    text = clean_export_value(value)
    if not text:
        return ""

    iso_candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        return text

    return parsed.strftime("%d.%m.%Y %H:%M")


def get_export_published_value(job: dict) -> str:
    raw_value = job.get("published_at")
    return format_export_datetime(raw_value)


def build_export_rows(jobs: list[dict]) -> list[dict]:
    return [
        {
            "Amata nosaukums": clean_export_value(job.get("title")),
            "Uzņēmums": clean_export_value(job.get("company")),
            "Alga": clean_export_value(job.get("salary_text")),
            "Atrašanās vieta": clean_export_value(job.get("city")),
            "Saite": clean_export_value(job.get("url")),
            "Publicēts": get_export_published_value(job),
        }
        for job in jobs
    ]


def excel_column_name(index: int) -> str:
    result = ""
    current = max(1, index)
    while current > 0:
        current, remainder = divmod(current - 1, 26)
        result = chr(65 + remainder) + result
    return result


def sanitize_excel_text(value: str) -> str:
    cleaned = []
    for ch in value:
        code = ord(ch)
        if code in (9, 10, 13) or code >= 32:
            cleaned.append(ch)
    return "".join(cleaned)


def build_excel_inline_cell(cell_ref: str, value: str, style_id: int = 0) -> str:
    safe_value = sanitize_excel_text(value)
    escaped = xml_escape(safe_value)
    preserve_space = ' xml:space="preserve"' if safe_value[:1].isspace() or safe_value[-1:].isspace() else ""
    return (
        f'<c r="{cell_ref}" t="inlineStr" s="{style_id}">'
        f"<is><t{preserve_space}>{escaped}</t></is>"
        "</c>"
    )


def estimate_excel_column_widths(export_rows: list[dict]) -> list[int]:
    widths: list[int] = []
    for field_name in EXPORT_FIELD_NAMES:
        max_length = len(field_name)
        for row in export_rows:
            max_length = max(max_length, len(str(row.get(field_name) or "")))

        if field_name == "Saite":
            widths.append(60)
            continue

        widths.append(min(max(max_length + 2, 12), 40))
    return widths


def write_export_xlsx_file(output_path, export_rows: list[dict]) -> None:
    row_values = [EXPORT_FIELD_NAMES] + [
        [str(row.get(field_name) or "") for field_name in EXPORT_FIELD_NAMES]
        for row in export_rows
    ]
    total_rows = max(1, len(row_values))
    last_column = excel_column_name(len(EXPORT_FIELD_NAMES))
    auto_filter_ref = f"A1:{last_column}{total_rows}"

    column_widths = estimate_excel_column_widths(export_rows)
    cols_xml = "".join(
        f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
        for index, width in enumerate(column_widths, start=1)
    )

    row_xml_parts: list[str] = []
    for row_index, values in enumerate(row_values, start=1):
        style_id = 1 if row_index == 1 else 0
        cell_parts = []
        for col_index, value in enumerate(values, start=1):
            cell_ref = f"{excel_column_name(col_index)}{row_index}"
            cell_parts.append(build_excel_inline_cell(cell_ref, value, style_id))
        row_xml_parts.append(f'<row r="{row_index}">{"".join(cell_parts)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews>'
        '<sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '<selection pane="bottomLeft"/>'
        "</sheetView>"
        "</sheetViews>"
        '<sheetFormatPr defaultRowHeight="15"/>'
        f"<cols>{cols_xml}</cols>"
        f"<sheetData>{''.join(row_xml_parts)}</sheetData>"
        f'<autoFilter ref="{auto_filter_ref}"/>'
        "</worksheet>"
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        '<sheet name="Darba sludinajumi" sheetId="1" r:id="rId1"/>'
        "</sheets>"
        "</workbook>"
    )

    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )

    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" '
        'Target="docProps/app.xml"/>'
        "</Relationships>"
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
        "</fonts>"
        '<fills count="2">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '<Override PartName="/docProps/app.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        "</Types>"
    )

    created_at = datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<dc:title>Darba sludinajumi</dc:title>"
        "<dc:creator>Codex</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{created_at}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{created_at}</dcterms:modified>'
        "</cp:coreProperties>"
    )

    app_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        "<Application>Codex</Application>"
        "<HeadingPairs><vt:vector size=\"2\" baseType=\"variant\">"
        "<vt:variant><vt:lpstr>Worksheets</vt:lpstr></vt:variant>"
        "<vt:variant><vt:i4>1</vt:i4></vt:variant>"
        "</vt:vector></HeadingPairs>"
        "<TitlesOfParts><vt:vector size=\"1\" baseType=\"lpstr\">"
        "<vt:lpstr>Darba sludinajumi</vt:lpstr>"
        "</vt:vector></TitlesOfParts>"
        "</Properties>"
    )

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types_xml)
        archive.writestr("_rels/.rels", root_rels_xml)
        archive.writestr("docProps/app.xml", app_xml)
        archive.writestr("docProps/core.xml", core_xml)
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml)
        archive.writestr("xl/styles.xml", styles_xml)
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml)


def write_export_csv_file(output_path, export_rows: list[dict]) -> None:
    with output_path.open("w", newline="", encoding="utf-8-sig") as handle:
        # Excel delimiter hint to make columns split correctly in different locales.
        handle.write("sep=,\n")
        writer = csv.DictWriter(
            handle,
            fieldnames=EXPORT_FIELD_NAMES,
            delimiter=",",
            quotechar='"',
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writeheader()
        writer.writerows(export_rows)


@app.post("/export/preview")
def export_csv_preview():
    filters = read_filters_from_request()
    jobs = get_jobs(filters)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    csv_output_path = resolve_path(ROOT_DIR, f"exports/web-jobs-{stamp}.csv")
    xlsx_output_path = resolve_path(ROOT_DIR, f"exports/web-jobs-{stamp}.xlsx")
    csv_output_path.parent.mkdir(parents=True, exist_ok=True)

    export_rows = build_export_rows(jobs)
    write_export_csv_file(csv_output_path, export_rows)
    write_export_xlsx_file(xlsx_output_path, export_rows)

    back_url = url_for("index") + "?" + filters_to_query(filters)
    return render_template(
        "csv_preview.html",
        rows=export_rows,
        total_rows=len(export_rows),
        csv_file_name=csv_output_path.name,
        csv_file_path=str(csv_output_path),
        csv_download_url=url_for("download_export_file", name=csv_output_path.name),
        excel_file_name=xlsx_output_path.name,
        excel_file_path=str(xlsx_output_path),
        excel_download_url=url_for("download_export_file", name=xlsx_output_path.name),
        back_url=back_url,
    )


@app.get("/exports/download")
def download_export_file():
    raw_name = request.args.get("name", "").strip()
    if not raw_name:
        flash("Faila nosaukums nav norādīts.", "warning")
        return redirect(url_for("index"))

    safe_name = re.sub(r"[^A-Za-z0-9._-]", "", raw_name)
    lower_name = safe_name.lower()
    if safe_name != raw_name or not (lower_name.endswith(".csv") or lower_name.endswith(".xlsx")):
        flash("Nederīgs faila nosaukums.", "warning")
        return redirect(url_for("index"))

    output_path = resolve_path(ROOT_DIR, f"exports/{safe_name}")
    if not output_path.exists() or not output_path.is_file():
        flash("Fails nav atrasts.", "warning")
        return redirect(url_for("index"))

    mimetype = "text/csv; charset=utf-8"
    if lower_name.endswith(".xlsx"):
        mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    return send_file(
        output_path,
        mimetype=mimetype,
        as_attachment=True,
        download_name=safe_name,
        max_age=0,
    )


@app.post("/export")
def export_csv():
    filters = read_filters_from_request()
    jobs = get_jobs(filters)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_path = resolve_path(ROOT_DIR, f"exports/web-jobs-{stamp}.csv")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    export_rows = build_export_rows(jobs)
    write_export_csv_file(output_path, export_rows)

    if request.values.get("download", "0") == "1":
        return send_file(
            output_path,
            mimetype="text/csv; charset=utf-8",
            as_attachment=True,
            download_name=output_path.name,
            max_age=0,
        )

    return send_file(
        output_path,
        mimetype="text/csv; charset=utf-8",
        as_attachment=False,
        download_name=output_path.name,
        max_age=0,
    )


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
