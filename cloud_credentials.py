"""Read credentials only in the explicitly enabled GitHub download test."""
import os
import sys


def browser_options():
    if os.environ.get('SANCHU_CLOUD_DOWNLOAD_TEST') == '1':
        return {'viewport': {'width': 1600, 'height': 1000},
                'screen': {'width': 1600, 'height': 1000},
                'args': ['--window-size=1600,1000']}
    return {'no_viewport': True}


def credentials(service):
    if (os.environ.get('GITHUB_ACTIONS') != 'true' or sys.platform != 'linux'
            or os.environ.get('SANCHU_CLOUD_DOWNLOAD_TEST') != '1'):
        raise RuntimeError('Cloud credential loading requires the GitHub Linux test.')
    username = os.environ.get(service + '_USERNAME', '')
    password = os.environ.get(service + '_PASSWORD', '')
    if not username or not password:
        raise RuntimeError('Required GitHub login secrets are missing.')
    return {'username': username, 'password': password}
