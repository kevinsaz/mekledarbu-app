# Job Harvester (Python + VS Code)

This project collects job ads from configured websites/APIs, filters only useful offers, stores them in SQLite, and exports results to CSV/JSON.

## Features

- Configurable data sources (`json_api`, `html_regex`, `cvmarket_html`)
- Automatic filtering by:
  - keywords (job title/description/company)
  - city
  - minimum salary
- Duplicate control by `id` or `url` (with hash fallback)
- Structured storage in SQLite (`data/jobs.db`)
- Web UI dashboard (run scraper, filter jobs, export CSV) at `http://127.0.0.1:5000`
- Commands for:
  - one-time run
  - watch mode (periodic run)
  - list/search/sort
  - export to CSV/JSON
- Error logging (`logs/errors.log`)

## Project Files

- `main.py` - main CLI application
- `webapp.py` - Flask web UI application
- `config/appsettings.json` - active config
- `config/appsettings.sample.json` - sample CVMarket.lv config
- `config/appsettings.html-regex.sample.json` - sample HTML regex config
- `templates/index.html` - web page template
- `static/app.css` - web styling
- `.vscode/launch.json` - debug profiles
- `.vscode/tasks.json` - runnable tasks

## Quick Start (VS Code)

1. Open the folder in VS Code.
2. Install recommended extensions (Python + Pylance).
3. Create/select Python interpreter:

```powershell
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install -r requirements.txt
```

4. Initialize workspace:

```powershell
python main.py init
```

5. Edit source config:

- `config/appsettings.json`

6. Run harvesting:

```powershell
python main.py run
```

7. Show results:

```powershell
python main.py list --top 20
```

8. Export results:

```powershell
python main.py export --format csv
python main.py export --format json --output exports/jobs.json
```

9. Run web app:

```powershell
python webapp.py
```

Then open `http://127.0.0.1:5000`.

## Commands

```text
python main.py init
python main.py run
python main.py watch --interval-minutes 60
python main.py list --top 30 --sort-by publishedAt --descending
python main.py export --format csv
python webapp.py
```

## List/Export Filters

- `--title-contains "junior"`
- `--city-contains "riga"`
- `--min-salary 1200`
- `--sort-by publishedAt|title|city|salaryMin|salaryMax|company|createdAt`
- `--descending`

## Config Format

```json
{
  "storage": {
    "database": "data/jobs.db",
    "errorLogFile": "logs/errors.log"
  },
  "filters": {
    "keywordsAny": ["junior", "intern"],
    "citiesAny": ["Riga", "Remote"],
    "salaryMin": 0
  },
  "sources": [
    {
      "name": "CVMarket.lv",
      "type": "cvmarket_html",
      "url": "https://www.cvmarket.lv/darba-piedavajumi",
      "maxPages": 500,
      "headers": {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
      }
    }
  ]
}
```

## Notes

- Respect website ToS and robots rules before scraping.
- `cvmarket_html` is a specialized parser for CVMarket listing pages.
- `maxPages` controls pagination depth for CVMarket crawling.

## Vacancy Alert Email (SMTP)

To enable real email sending from `Vakanču Paziņojumi`, edit `config/appsettings.json`:

```json
"notifications": {
  "smtp": {
    "enabled": true,
    "host": "smtp.example.com",
    "port": 587,
    "username": "your_user",
    "password": "your_password_or_app_password",
    "fromEmail": "no-reply@example.com",
    "fromName": "Vakanču Paziņojumi",
    "useTls": true,
    "useSsl": false
  }
}
```

Tips:
- For Gmail/Outlook usually use app password.
- Use `useTls=true` with port `587` in most cases.
- If SMTP is not configured, alerts are saved in DB but email send is skipped with warning.

## Google / Facebook Login (OAuth)

Fill OAuth settings in `config/appsettings.json`:

```json
"notifications": {
  "auth": {
    "google": {
      "enabled": true,
      "clientId": "GOOGLE_CLIENT_ID",
      "clientSecret": "GOOGLE_CLIENT_SECRET",
      "redirectUri": "http://127.0.0.1:5000/auth/google/callback"
    },
    "facebook": {
      "enabled": true,
      "clientId": "FACEBOOK_APP_ID",
      "clientSecret": "FACEBOOK_APP_SECRET",
      "redirectUri": "http://127.0.0.1:5000/auth/facebook/callback"
    }
  }
}
```

Notes:
- Configure the same callback URLs in Google Cloud Console and Meta for Developers.
- If provider is not enabled/configured, clicking the button will show a warning.
