"""Read today's validated scorecard from the private GitHub Actions artifact."""
from datetime import datetime, timedelta
import hashlib
import io
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from PIL import Image

REPO = 'andersonckpl/sanchu-daily-sales'
API = 'https://api.github.com/repos/' + REPO
WORKFLOW = 'cloud-image-test.yml'
WORKFLOW_ID = 418194383
IST = ZoneInfo('Asia/Kolkata')
MAX_BYTES = 12 * 1024 * 1024
SALES_ARTIFACT = 'cloud-sales-scorecard'
REVIEW_ARTIFACT = 'cloud-daily-review-scorecard'


def image_filename(report_day, *, review=False):
    prefix = 'Madurai Daily Review Scorecard' if review else 'Daily Sales Madurai'
    return f'{prefix} {report_day}.png'


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        host = target.hostname or ''
        if target.scheme != 'https' or not (host == 'api.github.com' or host.endswith('.blob.core.windows.net') or host.endswith('.githubusercontent.com')):
            raise ValueError('Unexpected GitHub artifact redirect.')
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if host != 'api.github.com':
            redirected.remove_header('Authorization')
        return redirected


def request(path, token, binary=False):
    if not path.startswith('/') or path.startswith('//'):
        raise ValueError('Expected a GitHub repository API path.')
    req = Request(API + path, headers={'Authorization': 'Bearer ' + token,
                  'Accept': 'application/vnd.github+json', 'User-Agent': 'SanchuDailySales',
                  'X-GitHub-Api-Version': '2022-11-28'})
    with build_opener(SafeRedirect()).open(req, timeout=30) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError('GitHub response exceeds its download allowance.')
    return body if binary else json.loads(body)


def token_from_keychain():
    from github_artifact_keychain import read
    return read()


def latest_run(runs, today):
    matches = []
    for run in runs:
        if (run.get('conclusion') != 'success' or run.get('head_branch') not in ('main', 'refs/heads/main')
                or run.get('event') not in ('schedule', 'workflow_dispatch')
                or (run.get('path') or '').split('@', 1)[0] != '.github/workflows/' + WORKFLOW):
            continue
        created = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
        if created.astimezone(IST).date() == today:
            matches.append(run)
    return max(matches, key=lambda r: r['id']) if matches else None


def validate_bundle(payload, report_day, *, review=False):
    image_name = image_filename(report_day, review=review)
    with ZipFile(io.BytesIO(payload)) as archive:
        entries = archive.infolist()
        if len(entries) != 2 or {e.filename for e in entries} != {image_name, 'cloud-prepare-result.json'}:
            raise ValueError('Unexpected or duplicate artifact files.')
        if sum(e.file_size for e in entries) > MAX_BYTES or any(e.flag_bits & 1 for e in entries):
            raise ValueError('Artifact is oversized or unexpectedly encrypted.')
        data = json.loads(archive.read('cloud-prepare-result.json'))
        image = archive.read(image_name)
    if (data.get('report_date') != str(report_day) or data.get('status') != 'passed'
            or data.get('ready_for_delivery') is not True or data.get('issue_count') != 0
            or data.get('message_sent') is not False):
        raise ValueError('Cloud report date or delivery validation did not pass.')
    if review and (data.get('mode') != 'daily_review' or data.get('mtd_start') != str(report_day.replace(day=1))):
        raise ValueError('Daily Review artifact or MTD period differs.')
    digest = hashlib.sha256(image).hexdigest()
    if data.get('image_sha256') != digest or data.get('image_bytes') != len(image):
        raise ValueError('Cloud image checksum or byte size differs.')
    if not 0 < len(image) <= 10_000_000:
        raise ValueError('Cloud image exceeds the output allowance.')
    with Image.open(io.BytesIO(image)) as png:
        if png.format != 'PNG' or list(png.size) != data.get('image_size'):
            raise ValueError('Cloud image type or dimensions differ.')
        png.verify()
    return image, data


def download(today, token, *, review=False):
    source = os.environ.get('SCORECARD_SOURCE_RUN', '').strip()
    if source:
        if not source.isascii() or not source.isdecimal():
            raise ValueError('Expected a numeric scorecard preparation run ID.')
        candidate = request('/actions/runs/' + source, token)
        if candidate.get('workflow_id') != WORKFLOW_ID:
            raise ValueError('The selected run is not a scorecard preparation workflow.')
        run = latest_run([candidate], today)
    else:
        runs = request('/actions/workflows/' + WORKFLOW + '/runs?status=success&per_page=50', token)['workflow_runs']
        run = latest_run(runs, today)
    if run is None:
        return None
    artifacts = request('/actions/runs/' + str(run['id']) + '/artifacts', token)['artifacts']
    artifact_name = REVIEW_ARTIFACT if review else SALES_ARTIFACT
    artifacts = [a for a in artifacts if a.get('name') == artifact_name and not a.get('expired')]
    if not artifacts:
        return None
    # A re-run can leave the previous attempt's diagnostic artifact alongside the
    # new scorecard. Use the newest artifact from this successful run and still
    # require the exact report date, manifest and image checksum below.
    artifact = max(artifacts, key=lambda a: (a['created_at'], a['id']))
    if artifact['size_in_bytes'] > MAX_BYTES:
        raise ValueError('Cloud artifact is too large.')
    payload = request('/actions/artifacts/' + str(artifact['id']) + '/zip', token, binary=True)
    image, data = validate_bundle(payload, today - timedelta(days=1), review=review)
    return image, data, {'github_run_id': run['id'], 'github_artifact_id': artifact['id']}
