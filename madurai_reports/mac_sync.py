#!/usr/bin/env python3
"""Mac login agent for the encrypted Madurai workbooks."""
import argparse
from datetime import datetime, time, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

REPO = "andersonckpl/sanchu-daily-sales"
WORKFLOW = "madurai-sales-workbooks.yml"
ARTIFACT = "madurai-sales-workbooks"
VARIABLE = "MADURAI_REPORTS_AGE_RECIPIENT"
FILES = ("MTD Analysis.xlsx", "Last Month Analysis.xlsx")
IST = ZoneInfo("Asia/Kolkata")
LABEL = "com.sanchu.madurai.workbooks"
SUPPORT = Path.home() / "Library/Application Support/SanchuMaduraiWorkbooks"
KEY = SUPPORT / "recipient.txt"
STATE = SUPPORT / "last-run.json"
SALES = Path.home() / "Documents/Automations/Sales"
OUTPUT = SALES / "Output"
MAX_BYTES = 40 * 1024 * 1024


def gh_json(endpoint):
    result = subprocess.run(["gh", "api", endpoint], capture_output=True, check=True, timeout=45)
    return json.loads(result.stdout)


def find_artifact(today, completed_id):
    endpoint = f"repos/{REPO}/actions/workflows/{WORKFLOW}/runs"
    day_start = datetime.combine(today, time.min, IST).astimezone(timezone.utc)
    filters = urlencode({"branch": "main", "status": "success", "per_page": 20,
                         "created": f">={day_start:%Y-%m-%dT%H:%M:%SZ}"})
    for run in gh_json(f"{endpoint}?{filters}")["workflow_runs"]:
        created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        if created.astimezone(IST).date() != today or run["id"] <= completed_id:
            continue
        if run["event"] not in ("schedule", "workflow_dispatch"):
            continue
        artifacts = gh_json(f"repos/{REPO}/actions/runs/{run['id']}/artifacts")["artifacts"]
        ready = [item for item in artifacts if item["name"] == ARTIFACT and not item["expired"]]
        if len(ready) == 1 and 0 < ready[0]["size_in_bytes"] <= MAX_BYTES:
            return run["id"]
    return None


def unpack(archive_path, destination, today):
    if archive_path.stat().st_size > MAX_BYTES:
        raise ValueError("Encrypted workbooks exceed the delivery size limit.")
    with ZipFile(archive_path) as archive:
        entries = archive.infolist()
        if (len(entries) != 3 or {entry.filename for entry in entries} != {*FILES, "manifest.json"}
                or sum(entry.file_size for entry in entries) > MAX_BYTES):
            raise ValueError("Unexpected files in the decrypted delivery.")
        metadata = json.loads(archive.read("manifest.json"))
        if metadata["build_date"] != today.isoformat() or set(metadata["files"]) != set(FILES):
            raise ValueError("The delivery dates or filenames differ from the expected reports.")
        for name in FILES:
            content = archive.read(name)
            if hashlib.sha256(content).hexdigest() != metadata["files"][name]:
                raise ValueError("A downloaded workbook hash does not match.")
            target = destination / name
            target.write_bytes(content)
            with ZipFile(target) as workbook:
                if "[Content_Types].xml" not in workbook.namelist() or "xl/workbook.xml" not in workbook.namelist():
                    raise ValueError("Downloaded file is not an Excel workbook.")


def publish(staged, output):
    originals = {}
    replaced = []
    for name in FILES:
        target = output / name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"Expected a regular output file named {name}.")
        if target.exists():
            backup = staged / (name + ".previous")
            os.link(target, backup)
            originals[name] = backup
    try:
        for name in FILES:
            os.replace(staged / name, output / name)
            replaced.append(name)
    except OSError:
        for name in reversed(replaced):
            if name in originals:
                os.replace(originals[name], output / name)
            else:
                (output / name).unlink()
        raise


def sync_once():
    now = datetime.now(IST)
    if (now.hour, now.minute) < (8, 32):
        return
    today = now.date()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    run_id = find_artifact(today, state.get("run_id", 0))
    if run_id is None:
        return
    OUTPUT.mkdir(parents=True, exist_ok=True)
    # Stage on the destination filesystem so that each replacement is atomic.
    with TemporaryDirectory(prefix=".madurai-download-", dir=OUTPUT) as temporary:
        staged = Path(temporary)
        command = ["gh", "run", "download", str(run_id), "--repo", REPO,
                   "--name", ARTIFACT, "--dir", temporary]
        subprocess.run(command, check=True, capture_output=True, timeout=90)
        encrypted = staged / "madurai-sales.age"
        if encrypted.stat().st_size > MAX_BYTES:
            raise ValueError("GitHub artifact exceeds the delivery size limit.")
        archive = staged / "workbooks.zip"
        subprocess.run(["age", "--decrypt", "--identity", str(KEY), "--output",
                        str(archive), str(encrypted)], check=True, capture_output=True, timeout=30)
        unpack(archive, staged, today)
        if datetime.now(IST).date() != today:
            return
        publish(staged, OUTPUT)
    temporary_state = STATE.with_suffix(".tmp")
    temporary_state.write_text(json.dumps({"run_id": run_id, "build_date": today.isoformat()}))
    temporary_state.replace(STATE)
    print(f"{now:%Y-%m-%d %H:%M} IST | Published both Madurai workbooks.", flush=True)


def install():
    if sys.platform != "darwin":
        raise RuntimeError("Run the installer in Terminal on the destination Mac.")
    helpers = ("gh", "age", "age-keygen")
    locations = {}
    for name in helpers:
        locations[name] = shutil.which(name)
        if not locations[name]:
            raise RuntimeError("Install GitHub CLI and age first with: brew install gh age")
    if subprocess.run(["gh", "auth", "status", "--hostname", "github.com"],
                      capture_output=True).returncode:
        raise RuntimeError("Sign in to GitHub on this Mac first with: gh auth login --hostname github.com")
    SUPPORT.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not KEY.exists():
        subprocess.run(["age-keygen", "-o", str(KEY)], check=True, capture_output=True)
    recipient = subprocess.check_output(["age-keygen", "-y", str(KEY)], text=True).strip()
    reference = SALES / "Masters/pbi_reference.csv"
    if reference.is_file():
        with reference.open("rb") as source:
            subprocess.run(["gh", "secret", "set", "MADURAI_REPORTS_PBI_REFERENCE",
                            "--repo", REPO], stdin=source, check=True)
    subprocess.run(["gh", "variable", "set", VARIABLE, "--repo", REPO,
                    "--body", recipient], check=True)
    script = SUPPORT / "mac_sync.py"
    if Path(__file__).resolve() != script:
        shutil.copyfile(__file__, script)
    agents = Path.home() / "Library/LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    plist = agents / f"{LABEL}.plist"
    logs = Path.home() / "Library/Logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = os.pathsep.join(dict.fromkeys([str(Path(locations[name]).parent) for name in helpers]
                                         + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    config = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, str(script)],
        "RunAtLoad": True,
        "StartInterval": 300,
        "EnvironmentVariables": {"PATH": path},
        "StandardOutPath": str(logs / "SanchuMaduraiWorkbooks.log"),
        "StandardErrorPath": str(logs / "SanchuMaduraiWorkbooks.log"),
    }
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
    with plist.open("wb") as handle:
        plistlib.dump(config, handle)
    subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
    print(f"Installed. Your reports will appear in {OUTPUT}")


def main():
    os.umask(0o077)
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--install", action="store_true")
    options = args.parse_args()
    if options.install:
        try:
            install()
        except (RuntimeError, subprocess.CalledProcessError) as exc:
            raise SystemExit(str(exc)) from None
        return
    if not KEY.is_file():
        raise SystemExit("Run this script with --install first.")
    with (SUPPORT / "sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            sync_once()
        except (OSError, ValueError, KeyError, BadZipFile, subprocess.SubprocessError) as exc:
            print(f"Madurai workbook download will retry ({type(exc).__name__}).",
                  file=sys.stderr, flush=True)
            sys.exit(1)


if __name__ == "__main__":
    main()
