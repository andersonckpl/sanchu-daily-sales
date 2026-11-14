"""A separate Mac Keychain item for the read-only private GitHub artifact token."""
import ctypes as c
from sales_keychain import api

SERVICE = b'com.sanchu.daily-sales.github-artifacts'
ACCOUNT = b'andersonckpl'


def checked(status):
    if status:
        raise RuntimeError('GitHub token Keychain access failed (status %d). Run enable_hybrid.sh in Terminal.' % status)


def read(interactive=False):
    sec, _ = api(interactive)
    length, data = c.c_uint32(), c.c_void_p()
    checked(sec.SecKeychainFindGenericPassword(None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT,
                                              c.byref(length), c.byref(data), None))
    try:
        token = c.string_at(data, length.value).decode('utf-8')
    finally:
        sec.SecKeychainItemFreeContent(None, data)
    if not token.strip():
        raise RuntimeError('Stored GitHub token is empty.')
    return token.strip()


def store(token):
    sec, cf = api(True)
    item = c.c_void_p()
    payload = token.strip().encode('utf-8')
    status = sec.SecKeychainFindGenericPassword(None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT,
                                              None, None, c.byref(item))
    if status == -25300:
        checked(sec.SecKeychainAddGenericPassword(None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT,
                                                 len(payload), payload, None))
    else:
        checked(status)
        try:
            checked(sec.SecKeychainItemModifyAttributesAndData(item, None, len(payload), payload))
        finally:
            cf.CFRelease(item)
