import os
from urllib.error import URLError

from flask import Flask

from clients import fetch_records, merge_clients

app = Flask(__name__)


@app.get("/")
def home():
    token = os.environ.get("OOOBS_API_TOKEN")
    if not token:
        return {"error": "Source API token is not configured"}, 503

    try:
        crm = fetch_records("crm", token)
        erp = fetch_records("erp", token)
    except (URLError, OSError, ValueError, KeyError) as error:
        app.logger.warning("Source API request failed: %s", error)
        return {"error": "Could not retrieve source records"}, 502

    return merge_clients(crm, erp)


@app.get("/health")
def health():
    return {"status": "ok"}
