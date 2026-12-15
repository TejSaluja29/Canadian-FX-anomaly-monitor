"""Optional read-only sync of the published GitHub Actions artifact for Streamlit."""
from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import duckdb
import requests
from filelock import FileLock

from src.workbench import load_snapshot

API = "https://api.github.com"
LIMIT = 150 * 1024 * 1024


def sync_warehouse(repository: str, token: str, destination: Path, marker: Path) -> str:
    """Download only a successful default-branch artifact. Keep the prior copy on failure."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or not token:
        raise ValueError("Invalid or incomplete GitHub sync configuration.")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}

    def get_json(endpoint, params=None):
        result = requests.get(API + endpoint, headers=headers, params=params, timeout=(8, 20))
        result.raise_for_status()
        return result.json()

    destination.parent.mkdir(parents=True, exist_ok=True)
    marker.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(destination) + ".pipeline.lock", timeout=10):
        branch = get_json(f"/repos/{repository}")["default_branch"]
        runs = get_json(f"/repos/{repository}/actions/workflows/fx-pipeline.yml/runs",
                        {"branch": branch, "status": "success", "exclude_pull_requests": "true", "per_page": 30})
        selected = None
        for run in runs["workflow_runs"]:
            if (run["head_branch"] != branch or run["status"] != "completed" or run["conclusion"] != "success"
                    or run["event"] not in {"push", "schedule", "workflow_dispatch"}):
                continue
            artifacts = get_json(f"/repos/{repository}/actions/runs/{int(run['id'])}/artifacts",
                                 {"name": "fx-warehouse", "per_page": 100})
            for artifact in artifacts["artifacts"]:
                if artifact["name"] == "fx-warehouse" and not artifact["expired"]:
                    selected = (int(run["id"]), int(artifact["id"]))
                    break
            if selected:
                break
        if selected is None:
            raise RuntimeError("No successful non-expired warehouse artifact is available.")
        run_id, artifact_id = selected
        expected = {"repository": repository, "branch": branch, "run_id": run_id, "artifact_id": artifact_id}
        if destination.is_file() and marker.is_file():
            try:
                if json.loads(marker.read_text(encoding="utf-8")) == expected:
                    load_snapshot(destination)
                    return f"GitHub run {run_id}"
            except (ValueError, OSError, duckdb.Error):
                pass
        # GitHub returns a short-lived signed redirect. Never forward the GitHub token to storage.
        with requests.get(API + f"/repos/{repository}/actions/artifacts/{artifact_id}/zip",
                          headers=headers, allow_redirects=False, timeout=(8, 20)) as response:
            if response.status_code != 302:
                raise RuntimeError("GitHub artifact download was not authorized.")
            location = response.headers.get("Location", "")
        if urlparse(location).scheme != "https":
            raise RuntimeError("Invalid artifact storage URL.")
        data = io.BytesIO()
        with requests.get(location, stream=True, timeout=(8, 40)) as response:
            response.raise_for_status()
            for chunk in response.iter_content(1024 * 1024):
                data.write(chunk)
                if data.tell() > LIMIT:
                    raise RuntimeError("Warehouse artifact exceeds the size limit.")
        with tempfile.TemporaryDirectory(prefix="fx-app-sync-", dir=destination.parent) as tmp:
            candidate = Path(tmp) / "canada_fx.duckdb"
            with zipfile.ZipFile(data) as archive:
                entries = [i for i in archive.infolist() if i.filename == "canada_fx.duckdb"]
                if len(entries) != 1 or not 0 < entries[0].file_size <= LIMIT:
                    raise RuntimeError("Warehouse artifact is missing or too large.")
                with archive.open(entries[0]) as source, candidate.open("wb") as target:
                    shutil.copyfileobj(source, target)
            snapshot = load_snapshot(candidate)
            with duckdb.connect(str(candidate), read_only=True) as connection:
                raw, market, risk = connection.execute("""
                  SELECT (SELECT count(*) FROM main.raw_observation),
                         (SELECT count(*) FROM main.fact_market_observation),
                         (SELECT count(*) FROM main.fact_currency_risk)
                """).fetchone()
                fx = connection.execute("SELECT count(*) FROM main.fact_market_observation WHERE category='fx'").fetchone()[0]
                if raw == 0 or raw != market or fx != risk:
                    raise RuntimeError("Artifact serving tables failed reconciliation.")
            if destination.exists():
                current = load_snapshot(destination)
                if any(snapshot.rates[c][-1].day < current.rates[c][-1].day for c in current.rates):
                    raise RuntimeError("Artifact is older than the current downloaded snapshot.")
                if any(snapshot.indicators[s].day < current.indicators[s].day for s in current.indicators):
                    raise RuntimeError("Artifact contains older economic indicators.")
            candidate.replace(destination)
        marker.write_text(json.dumps(expected), encoding="utf-8")
        return f"GitHub run {run_id}"
