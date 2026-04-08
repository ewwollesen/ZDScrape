# ZDScrape

Scrape Zendesk tickets for a specific organization and export to JSON. Captures ticket details, response time metrics, and full conversation history.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your Zendesk credentials
```

### Credentials

- **ZENDESK_SUBDOMAIN** — the part before `.zendesk.com` in your URL
- **ZENDESK_OAUTH_TOKEN** — an OAuth access token (see [Creating and using OAuth tokens](https://developer.zendesk.com/documentation/api-basics/authentication/creating-and-using-oauth-tokens-with-the-api/))

## Usage

```bash
# By org ID (recommended)
python scrape_tickets.py --org 12345

# By org name
python scrape_tickets.py --org "Acme Corp"

# Custom date range and output file
python scrape_tickets.py --org 12345 --since 2025-06-01 --output acme_tickets.json
```

Output defaults to `tickets_<orgname>_<timestamp>.json`.

## Output

JSON array of tickets, each containing:
- Ticket ID, subject, status, priority
- Requester name and email
- Tags
- Timestamps (created, updated, closed)
- Metrics (first reply time, resolution time, agent/requester wait times)
- Full comment thread with author info and public/internal flag
