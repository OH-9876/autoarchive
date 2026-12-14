#!/usr/bin/env python3
"""Archive public Scratch projects, comments, thumbnails, and SB3 files."""

from __future__ import annotations

import html
import json
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen


API_ROOT = "https://api.scratch.mit.edu"
PROJECT_ROOT = "https://projects.scratch.mit.edu"
ASSET_ROOT = "https://assets.scratch.mit.edu"
PAGE_SIZE = 40
USER_AGENT = "autoarchive/1.0 (public Scratch project archive)"


def fetch_bytes(url: str, retries: int = 4) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries):
        try:
            with urlopen(request, timeout=60) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code == 404:
                raise
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise
            retry_after = exc.headers.get("Retry-After")
            delay = int(retry_after) if retry_after and retry_after.isdigit() else 2**attempt
            time.sleep(min(delay, 30))
    raise RuntimeError(f"Unable to fetch {url}")


def fetch_json(url: str):
    return json.loads(fetch_bytes(url).decode("utf-8"))


def fetch_pages(url: str) -> list:
    results = []
    offset = 0
    while True:
        separator = "&" if "?" in url else "?"
        page = fetch_json(f"{url}{separator}limit={PAGE_SIZE}&offset={offset}")
        if not isinstance(page, list):
            raise ValueError(f"Expected a list response from {url}")
        results.extend(page)
        if len(page) < PAGE_SIZE:
            return results
        offset += PAGE_SIZE


def fetch_comments(project_id: str) -> list[dict]:
    comments = fetch_pages(f"{API_ROOT}/projects/{project_id}/comments")
    for comment in comments:
        if comment.get("parent_id") is not None:
            continue
        replies_url = (
            f"{API_ROOT}/projects/{project_id}/comments/"
            f"{quote(str(comment['id']), safe='')}/replies"
        )
        try:
            comment["replies"] = fetch_pages(replies_url)
        except HTTPError as exc:
            if exc.code != 404:
                raise
            comment["replies"] = []
    return comments


def project_asset_names(project: dict) -> list[str]:
    names = set()
    for target in project.get("targets", []):
        for collection in ("costumes", "sounds"):
            for asset in target.get(collection, []):
                name = asset.get("md5ext")
                if not name and asset.get("assetId") and asset.get("dataFormat"):
                    name = f"{asset['assetId']}.{asset['dataFormat']}"
                if not name:
                    continue
                if not re.fullmatch(r"[A-Fa-f0-9]{32}\.[A-Za-z0-9]+", name):
                    raise ValueError(f"Unexpected Scratch asset name: {name}")
                names.add(name)
    return sorted(names)


def write_sb3(project: dict, output: Path) -> None:
    project_data = json.dumps(
        project, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project.json", project_data)
        for name in project_asset_names(project):
            asset_data = fetch_bytes(f"{ASSET_ROOT}/{quote(name, safe='.')}")
            archive.writestr(name, asset_data)


def comment_html(comment: dict) -> str:
    author = html.escape(str(comment.get("author", {}).get("username", "unknown")))
    content = html.escape(str(comment.get("content", ""))).replace("\n", "<br>")
    created = html.escape(str(comment.get("datetime_created", "")))
    replies = "".join(comment_html(reply) for reply in comment.get("replies", []))
    return (
        '<article class="comment">'
        f"<p><strong>{author}</strong> <time>{created}</time></p>"
        f"<p>{content}</p>{replies}</article>"
    )


def archive_project(username: str, item: dict, output: Path) -> dict:
    project_id = str(item.get("id", ""))
    if not project_id.isdigit():
        raise ValueError(f"Invalid project id: {project_id!r}")

    details = fetch_json(f"{API_ROOT}/projects/{project_id}")
    if not isinstance(details, dict):
        raise ValueError(f"Expected project details for {project_id}")
    # The account listing has the canonical display fields; detail data may be fresher.
    project_info = {**item, **details}
    project = fetch_json(f"{PROJECT_ROOT}/{project_id}")
    if not isinstance(project, dict) or not isinstance(project.get("targets"), list):
        raise ValueError(f"Invalid project data for {project_id}")

    comments = fetch_comments(project_id)
    project_dir = output / username / project_id
    project_dir.mkdir(parents=True, exist_ok=True)

    image_url = project_info.get("image")
    thumbnail_name = "thumbnail.png"
    if image_url:
        parsed = urlparse(image_url)
        if parsed.scheme != "https" or parsed.hostname not in (
            "uploads.scratch.mit.edu",
            "cdn2.scratch.mit.edu",
        ):
            raise ValueError(f"Unexpected Scratch thumbnail URL: {image_url}")
        suffix = Path(parsed.path).suffix.lower()
        if suffix not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            suffix = ".png"
        thumbnail_name = f"thumbnail{suffix}"
        (project_dir / thumbnail_name).write_bytes(fetch_bytes(image_url))

    sb3_name = f"{project_id}.sb3"
    write_sb3(project, project_dir / sb3_name)
    (project_dir / "comments.json").write_text(
        json.dumps(comments, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    metadata = {
        "id": project_id,
        "username": username,
        "title": project_info.get("title", ""),
        "description": project_info.get("description", ""),
        "instructions": project_info.get("instructions", ""),
        "source": f"https://scratch.mit.edu/projects/{project_id}/",
        "archived_at": datetime.now(timezone.utc).isoformat(),
        "comment_count": sum(1 + len(comment.get("replies", [])) for comment in comments),
        "thumbnail": thumbnail_name if image_url else None,
        "project_file": sb3_name,
    }
    (project_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    title = html.escape(str(metadata["title"] or f"Project {project_id}"))
    description = html.escape(str(metadata["description"] or ""))
    thumbnail = (
        f'<img src="{html.escape(thumbnail_name)}" alt="">'
        if image_url
        else ""
    )
    comment_markup = "".join(comment_html(comment) for comment in comments)
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    body {{ max-width: 900px; margin: 2rem auto; padding: 0 1rem; font: 16px/1.5 Arial, sans-serif; color: #222; }}
    img {{ max-width: 100%; border-radius: 8px; }}
    .comment {{ margin: 1rem 0; padding: .75rem 1rem; background: #f3f5f7; border-radius: 8px; }}
    .comment .comment {{ margin-left: 1.5rem; }}
    time {{ color: #666; font-size: .85em; }}
  </style>
</head>
<body>
  <p><a href="../">Back to {html.escape(username)} projects</a></p>
  <h1>{title}</h1>
  {thumbnail}
  <p>{description.replace(chr(10), "<br>")}</p>
  <h2>Instructions</h2>
  <p>{html.escape(str(metadata["instructions"] or "")).replace(chr(10), "<br>")}</p>
  <p><a href="{html.escape(sb3_name)}" download>Download project (.sb3)</a>
     · <a href="comments.json">Download comments (JSON)</a>
     · <a href="{html.escape(metadata['source'])}">Original Scratch project</a></p>
  <h2>Comments ({metadata["comment_count"]})</h2>
  {comment_markup or "<p>No public comments.</p>"}
</body>
</html>
"""
    (project_dir / "index.html").write_text(page, encoding="utf-8")
    return metadata


def archive_account(username: str, output: Path) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", username):
        raise ValueError(f"Invalid Scratch username: {username!r}")
    items = fetch_pages(f"{API_ROOT}/users/{quote(username, safe='')}/projects")
    account_dir = output / username
    account_dir.mkdir(parents=True, exist_ok=True)
    archived = []
    failures = []
    for item in items:
        try:
            archived.append(archive_project(username, item, account_dir))
            print(f"Archived {username}/{item['id']}")
        except Exception as exc:
            failures.append((item.get("id", "unknown"), str(exc)))
            print(f"FAILED {username}/{item.get('id', 'unknown')}: {exc}", file=sys.stderr)

    cards = []
    for project in archived:
        project_id = html.escape(project["id"])
        title = html.escape(str(project["title"] or f"Project {project_id}"))
        description = html.escape(str(project["description"] or "")).replace("\n", "<br>")
        thumbnail = (
            f'<img src="{project_id}/{html.escape(project["thumbnail"])}" alt="">'
            if project["thumbnail"]
            else ""
        )
        cards.append(
            f'<article class="card">{thumbnail}<h2><a href="{project_id}/">'
            f"{title}</a></h2><p>{description}</p>"
            f'<a href="{project_id}/{project_id}.sb3" download>Download .sb3</a>'
            "</article>"
        )

    failed_html = "".join(
        f"<li>Project {html.escape(str(project_id))}: {html.escape(message)}</li>"
        for project_id, message in failures
    )
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(username)} project archive</title>
  <style>
    body {{ max-width: 1100px; margin: 2rem auto; padding: 0 1rem; font: 16px/1.5 Arial, sans-serif; color: #222; }}
    .projects {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 1rem; }}
    .card {{ padding: 1rem; background: #f3f5f7; border-radius: 10px; overflow-wrap: anywhere; }}
    .card img {{ width: 100%; border-radius: 6px; }}
  </style>
</head>
<body>
  <p><a href="../../{html.escape(username)}/">Back to profile archive</a></p>
  <h1>{html.escape(username)} projects</h1>
  <p>{len(archived)} projects archived.</p>
  <main class="projects">{"".join(cards)}</main>
  {"<h2>Archive errors</h2><ul>" + failed_html + "</ul>" if failures else ""}
</body>
</html>
"""
    (account_dir / "index.html").write_text(page, encoding="utf-8")
    if failures:
        raise RuntimeError(
            f"{username}: {len(failures)} of {len(items)} projects could not be archived"
        )


def main() -> None:
    usernames = sys.argv[1:] or [
        "VikaILoveDota2",
        "leshrack",
        "VikaILoveDota2ALT",
    ]
    output = Path("_site/projects")
    output.mkdir(parents=True, exist_ok=True)

    failures = []
    for username in usernames:
        try:
            archive_account(username, output)
        except Exception as exc:
            failures.append((username, str(exc)))

    links = "".join(
        f'<li><a href="{html.escape(username)}/">{html.escape(username)}</a></li>'
        for username in usernames
    )
    (output / "index.html").write_text(
        "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Scratch project archives</title><h1>Scratch project archives</h1>"
        f"<ul>{links}</ul></html>\n",
        encoding="utf-8",
    )
    if failures:
        raise RuntimeError(
            "; ".join(f"{username}: {message}" for username, message in failures)
        )


if __name__ == "__main__":
    main()
