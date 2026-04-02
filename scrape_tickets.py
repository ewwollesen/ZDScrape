#!/usr/bin/env python3
"""Scrape Zendesk tickets for a specific organization and export to JSON."""

import argparse
import json
import re
import sys
import time
from base64 import b64encode
from datetime import datetime

import requests
from dotenv import load_dotenv
import os


def make_auth_header(email, token):
    credentials = f"{email}/token:{token}"
    encoded = b64encode(credentials.encode()).decode()
    return {"Authorization": f"Basic {encoded}"}


def api_request(base_url, endpoint, headers, params=None):
    """Make a Zendesk API request with rate limit handling."""
    url = f"{base_url}{endpoint}"
    while True:
        resp = requests.get(url, headers=headers, params=params)
        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", 60))
            print(f"  Rate limited, waiting {retry_after}s...", file=sys.stderr)
            time.sleep(retry_after)
            continue
        resp.raise_for_status()
        return resp.json()


def paginated_search(base_url, headers, query):
    """Search Zendesk with cursor-based pagination, yielding all results."""
    params = {"query": query, "sort_by": "created_at", "sort_order": "asc"}
    endpoint = "/api/v2/search.json"

    while True:
        data = api_request(base_url, endpoint, headers, params)
        yield from data.get("results", [])

        next_page = data.get("next_page")
        if not next_page:
            break
        # next_page is a full URL; switch to using it directly
        endpoint = ""
        params = None
        base_url_backup = base_url
        base_url = next_page
        time.sleep(0.5)

    # Restore base_url isn't needed since we return, but keep function clean


def paginated_list(base_url, endpoint, headers, key):
    """Paginate a list endpoint, yielding all items under the given key."""
    params = None
    while True:
        data = api_request(base_url, endpoint, headers, params)
        yield from data.get(key, [])

        next_page = data.get("next_page")
        if not next_page:
            break
        endpoint = ""
        base_url = next_page
        params = None
        time.sleep(0.25)


def resolve_org_id(base_url, headers, org_name):
    """Resolve an organization name to its ID."""
    query = f'type:organization "{org_name}"'
    data = api_request(base_url, "/api/v2/search.json", headers, {"query": query})
    results = data.get("results", [])
    if not results:
        print(f"Error: Organization '{org_name}' not found.", file=sys.stderr)
        sys.exit(1)
    org = results[0]
    print(f"Found organization: {org['name']} (ID: {org['id']})", file=sys.stderr)
    return org["id"]


def get_user(base_url, headers, user_id, user_cache):
    """Get user info, with caching."""
    if user_id in user_cache:
        return user_cache[user_id]
    try:
        data = api_request(base_url, f"/api/v2/users/{user_id}.json", headers)
        user = data.get("user", {})
        info = {"name": user.get("name", ""), "email": user.get("email", "")}
    except requests.HTTPError:
        info = {"name": "Unknown", "email": ""}
    user_cache[user_id] = info
    return info


def get_ticket_metrics(base_url, headers, ticket_id):
    """Get metrics for a single ticket."""
    try:
        data = api_request(base_url, f"/api/v2/tickets/{ticket_id}/metrics.json", headers)
        m = data.get("ticket_metric", {})
        return {
            "first_reply_time_minutes": (m.get("reply_time_in_minutes") or {}).get("calendar"),
            "full_resolution_time_minutes": (m.get("full_resolution_time_in_minutes") or {}).get("calendar"),
            "agent_wait_time_minutes": (m.get("agent_wait_time_in_minutes") or {}).get("calendar"),
            "requester_wait_time_minutes": (m.get("requester_wait_time_in_minutes") or {}).get("calendar"),
        }
    except requests.HTTPError:
        return {}


def get_ticket_comments(base_url, headers, ticket_id, user_cache):
    """Get all comments for a ticket."""
    comments = []
    for c in paginated_list(base_url, f"/api/v2/tickets/{ticket_id}/comments.json", headers, "comments"):
        author = get_user(base_url, headers, c.get("author_id"), user_cache)
        comments.append({
            "author": author,
            "created_at": c.get("created_at"),
            "body": c.get("body", ""),
            "public": c.get("public", True),
        })
    return comments


def main():
    load_dotenv()

    parser = argparse.ArgumentParser(description="Scrape Zendesk tickets for an organization.")
    parser.add_argument("--org", required=True, help="Organization name or ID")
    parser.add_argument("--since", default="2025-01-01", help="Start date (YYYY-MM-DD, default: 2025-01-01)")
    parser.add_argument("--output", default=None, help="Output JSON file (default: auto-generated from org name + timestamp)")
    args = parser.parse_args()

    subdomain = os.getenv("ZENDESK_SUBDOMAIN")
    email = os.getenv("ZENDESK_EMAIL")
    token = os.getenv("ZENDESK_API_TOKEN")

    if not all([subdomain, email, token]):
        print("Error: Set ZENDESK_SUBDOMAIN, ZENDESK_EMAIL, and ZENDESK_API_TOKEN in .env", file=sys.stderr)
        sys.exit(1)

    base_url = f"https://{subdomain}.zendesk.com"
    headers = make_auth_header(email, token)

    # Resolve org
    try:
        org_id = int(args.org)
        # Look up the org name for the output filename
        try:
            org_data = api_request(base_url, f"/api/v2/organizations/{org_id}.json", headers)
            org_name = org_data.get("organization", {}).get("name", str(org_id))
        except requests.HTTPError:
            org_name = str(org_id)
        print(f"Using organization: {org_name} (ID: {org_id})", file=sys.stderr)
    except ValueError:
        org_name = args.org
        org_id = resolve_org_id(base_url, headers, args.org)

    # Generate default output filename if not specified
    if args.output is None:
        safe_name = re.sub(r'[^\w\-]', '_', org_name).strip('_').lower()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        args.output = f"tickets_{safe_name}_{timestamp}.json"
        print(f"Output file: {args.output}", file=sys.stderr)

    # Search tickets
    query = f"type:ticket organization_id:{org_id} created>={args.since}"
    print(f"Searching tickets: {query}", file=sys.stderr)

    ticket_results = list(paginated_search(base_url, headers, query))
    print(f"Found {len(ticket_results)} tickets", file=sys.stderr)

    user_cache = {}
    tickets = []

    for i, t in enumerate(ticket_results, 1):
        tid = t["id"]
        print(f"  [{i}/{len(ticket_results)}] Ticket #{tid}: {t.get('subject', '(no subject)')}", file=sys.stderr)

        requester = get_user(base_url, headers, t.get("requester_id"), user_cache)
        metrics = get_ticket_metrics(base_url, headers, tid)
        comments = get_ticket_comments(base_url, headers, tid, user_cache)

        tickets.append({
            "ticket_id": tid,
            "subject": t.get("subject", ""),
            "status": t.get("status", ""),
            "priority": t.get("priority"),
            "requester": requester,
            "tags": t.get("tags", []),
            "created_at": t.get("created_at"),
            "updated_at": t.get("updated_at"),
            "closed_at": t.get("closed_at"),
            "metrics": metrics,
            "comments": comments,
        })

        time.sleep(0.25)  # gentle pacing

    with open(args.output, "w") as f:
        json.dump(tickets, f, indent=2, ensure_ascii=False)

    print(f"\nDone! Wrote {len(tickets)} tickets to {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
