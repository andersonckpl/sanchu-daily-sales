"""Install the daily Mac trigger without starting or sending a report."""
import os
import plistlib
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from automation_policy import START, END, HOUR, MINUTE

ROOT = Path(__file__).resolve().parent
LABEL = 'com.sanchu.dailysales.run'


def job_spec(python, runtime, logs):
    return {
        'Label': LABEL,
        'ProgramArguments': [str(python), str(runtime / 'daily_delivery.py'), 'run'],
        'WorkingDirectory': str(runtime), 'RunAtLoad': False, 'KeepAlive': False,
        'ProcessType': 'Interactive', 'LimitLoadToSessionType': 'Aqua',
        'EnvironmentVariables': {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'PYTHONUNBUFFERED': '1'},
        'StandardOutPath': str(logs / 'DailySalesWhatsApp.run.log'),
        'StandardErrorPath': str(logs / 'DailySalesWhatsApp.run.error.log'),
        'StartCalendarInterval': [
            {'Month': day.month, 'Day': day.day, 'Hour': HOUR, 'Minute': MINUTE}
            for day in (START + timedelta(days=i) for i in range((END - START).days + 1))
        ],
    }


def install(runtime=ROOT):
    if sys.platform != 'darwin':
        raise RuntimeError('Install the schedule on your Mac.')
    if datetime.now().astimezone().utcoffset() != timedelta(hours=5, minutes=30):
        raise RuntimeError('Mac system timezone must be India time.')
    agents = Path.home() / 'Library/LaunchAgents'
    logs = Path.home() / 'Library/Logs'
    agents.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    target = agents / (LABEL + '.plist')
    previous = target.read_bytes() if target.exists() else None
    if previous is not None:
        backup = target.with_name(target.name + '.before-github-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        backup.write_bytes(previous)
    temporary = target.with_suffix('.plist.tmp')
    temporary.write_bytes(plistlib.dumps(job_spec(runtime / '.venv-vetbuddy/bin/python', runtime, logs)))
    os.chmod(temporary, 0o600)
    os.replace(temporary, target)
    domain = 'gui/' + str(os.getuid())
    subprocess.run(['/bin/launchctl', 'bootout', domain + '/' + LABEL],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(target)], check=True)
    except Exception:
        if previous is not None:
            target.write_bytes(previous)
            subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(target)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            target.unlink(missing_ok=True)
        raise
    print('SCHEDULE UPDATED: 10:10 AM IST through 20 November 2026 inclusive. No report started.', flush=True)


if __name__ == '__main__':
    install()
