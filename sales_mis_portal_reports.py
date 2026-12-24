"""Collect dated report outputs from private Actions artifacts for offline viewing."""
from base64 import b64encode
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from zipfile import BadZipFile, ZipFile

from github_scorecard import IST, REPO, WORKFLOW_ID, image_filename, request, validate_bundle

ROOT = f"https://github.com/{REPO}/actions"
REPORTS = (
    ("madurai-sales", "Madurai Daily Sales", "cloud-image-test.yml", "cloud-sales-scorecard"),
    ("madurai-review", "Madurai Doctors’ ABV and Daily Review", "cloud-image-test.yml", "cloud-daily-review-scorecard"),
    ("coimbatore-sales", "Coimbatore Daily Sales", "coimbatore-daily-reports.yml", "coimbatore-daily-images-{delivery}"),
    ("coimbatore-review", "Coimbatore Doctors’ ABV and Daily Review", "coimbatore-daily-reports.yml", "coimbatore-daily-images-{delivery}"),
    ("madurai-runo", "Madurai Runo", "runo-cloud-build.yml", "runo-daily-output"),
    ("coimbatore-runo", "Coimbatore Runo", "runo-coimbatore-whatsapp.yml", "whatsapp-prepared-coimbatore-runo-{day}"),
    ("madurai-no-show", "Madurai No Show", "appointment-noshow-whatsapp.yml", "whatsapp-prepared-no-show-{day}"),
    ("coimbatore-no-show", "Coimbatore No Show", "appointment-noshow-whatsapp.yml", "whatsapp-prepared-no-show-{day}"),
    ("madurai-groomers", "Madurai Groomers Dashboard", "madurai-groomers-whatsapp.yml", "madurai-groomers-{day}"),
)
MAX_FILE = 10 * 1024 * 1024
MAX_CELLS = 180_000


def candidates(workflow, day, token):
    # A recovered build can publish one verified output even when its send or
    # second report fails. The payload's exact name, dates and format are checked.
    runs = request(f"/actions/workflows/{workflow}/runs?status=completed&per_page=40", token)["workflow_runs"]
    for run in runs:
        created = datetime.fromisoformat(run["created_at"]).astimezone(IST).date()
        if (run.get("head_branch") in ("main", "refs/heads/main")
                and run.get("event") in ("schedule", "workflow_dispatch")
                and (run.get("path") or "").split("@", 1)[0] == f".github/workflows/{workflow}"
                and created == day + timedelta(days=1)):
            yield run


def madurai_artifacts(name, token):
    # Repository artifacts include outputs uploaded by retried runs even when
    # the workflow runs listing does not surface the successful attempt.
    path = f"/actions/artifacts?name={name}&per_page=30"
    for artifact in request(path, token)["artifacts"]:
        run = artifact.get("workflow_run") or {}
        if artifact["name"] == name and not artifact.get("expired") and run.get("id"):
            yield artifact, run["id"]


def zip_file(payload, name):
    with ZipFile(BytesIO(payload)) as archive:
        match = [entry for entry in archive.infolist() if entry.filename == name]
        if len(match) != 1 or not 0 < match[0].file_size <= MAX_FILE:
            raise ValueError("The dated report file is missing or invalid.")
        return archive.read(match[0])


def report_file(kind, payload, day):
    if kind in ("madurai-sales", "madurai-review"):
        review = kind == "madurai-review"
        body, _ = validate_bundle(payload, day, review=review)
        return image_filename(day, review=review), body
    if kind.startswith("coimbatore-") and kind.endswith(("-sales", "-review")):
        prefix = "Coimbatore Daily Sales" if kind.endswith("-sales") else "Coimbatore Daily Review Scorecard"
        name = f"{prefix} {day}.png"
        from cryptography.fernet import InvalidToken
        from coimbatore_daily_reports import open_image

        with ZipFile(BytesIO(payload)) as archive:
            try:
                body = open_image(archive, kind.removeprefix("coimbatore-"), day)
            except InvalidToken:
                raise ValueError("The dated report file could not be opened.") from None
        if body is None:
            raise ValueError("The dated report file is missing or invalid.")
        return name, body
    if kind == "madurai-runo":
        from runo_daily.mac_download import validate

        files, _ = validate(payload, day)
        name = next(name for name in files if name.endswith(".xlsx"))
        return name, files[name]
    if kind == "madurai-groomers":
        name = f"Madurai_Groomers_Dashboard_{day}.xlsx"
        return name, zip_file(payload, name)

    from prepared_whatsapp import file_names, restore

    key = "coimbatore-runo" if kind == "coimbatore-runo" else "no-show"
    names = file_names(key, day)
    name = names[1] if kind == "coimbatore-no-show" else names[0]
    with TemporaryDirectory(prefix="mis-portal-report-") as temporary:
        folder = Path(temporary)
        restore(key, day, payload, folder)
        return name, (folder / name).read_bytes()


def workbook_sheets(body):
    from openpyxl import load_workbook

    with ZipFile(BytesIO(body)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > 72 * 1024 * 1024:
            raise ValueError("Workbook exceeds the preview limit.")
    book = load_workbook(BytesIO(body), read_only=True, data_only=True, keep_links=False)
    remaining = MAX_CELLS
    try:
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            rows, complete = [], True
            for row in sheet.iter_rows(values_only=True):
                values = list(row)
                while values and values[-1] is None:
                    values.pop()
                if len(values) > remaining:
                    complete = False
                    break
                remaining -= len(values)
                rows.append([value.isoformat() if isinstance(value, (date, datetime)) else
                             str(value) if value is not None else "" for value in values])
            yield {"name": sheet.title, "rows": rows, "complete": complete}
    finally:
        book.close()


def document(name, body):
    if name.endswith(".png"):
        from PIL import Image

        with Image.open(BytesIO(body)) as image:
            if image.format != "PNG":
                raise ValueError("Expected a PNG report.")
            image.verify()
        return {"filename": name, "image": b64encode(body).decode("ascii")}
    return {"filename": name, "workbook": b64encode(body).decode("ascii"),
            "sheets": list(workbook_sheets(body))}


def collect_reports(day, token):
    from functools import lru_cache

    @lru_cache(maxsize=12)
    def workflow_runs(workflow):
        return list(candidates(workflow, day, token))

    @lru_cache(maxsize=36)
    def artifacts(run_id):
        return request(f"/actions/runs/{run_id}/artifacts", token)["artifacts"]

    @lru_cache(maxsize=6)
    def archive(artifact_id):
        return request(f"/actions/artifacts/{artifact_id}/zip", token, binary=True)

    @lru_cache(maxsize=12)
    def is_madurai_preparation(run_id):
        run = request(f"/actions/runs/{run_id}", token)
        return (run.get("workflow_id") == WORKFLOW_ID and run.get("head_branch") in ("main", "refs/heads/main")
                and run.get("event") in ("schedule", "workflow_dispatch"))

    def embed(item, kind, options):
        for artifact, run_id in options:
            try:
                name, body = report_file(kind, archive(artifact["id"]), day)
                item.update(document(name, body), run=f"{ROOT}/runs/{run_id}#artifacts")
            except (HTTPError, ValueError, KeyError, OSError, BadZipFile):
                continue
            return True
        return False

    reports = []
    for kind, label, workflow, template in REPORTS:
        item = {"id": kind, "label": label, "date": str(day), "workflow": f"{ROOT}/workflows/{workflow}"}
        reports.append(item)
        artifact_name = template.format(day=day, delivery=day + timedelta(days=1))
        names = {artifact_name}
        if kind in ("coimbatore-sales", "coimbatore-review"):
            names.update((artifact_name + "-both", artifact_name + "-" + kind.split("-")[-1]))
        try:
            for run in workflow_runs(workflow):
                options = [a for a in artifacts(run["id"]) if not a.get("expired") and a["name"] in names]
                ordered = sorted(options, key=lambda a: (a["created_at"], a["id"]), reverse=True)
                if embed(item, kind, ((a, run["id"]) for a in ordered)):
                    break
        except (HTTPError, ValueError, KeyError, OSError, BadZipFile):
            pass
        if "filename" not in item and kind in ("madurai-sales", "madurai-review"):
            try:
                sources = sorted(madurai_artifacts(artifact_name, token),
                                 key=lambda source: (source[0]["created_at"], source[0]["id"]), reverse=True)
                valid = ((artifact, run_id) for artifact, run_id in sources
                         if is_madurai_preparation(run_id))
                embed(item, kind, valid)
            except (HTTPError, ValueError, KeyError, OSError, BadZipFile):
                pass
    return reports
