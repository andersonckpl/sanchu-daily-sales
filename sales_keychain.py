"""Local macOS Keychain access. Secrets never enter shell arguments or files."""
import ctypes as c
import getpass
import json
import os
import sys

SERVICE=b'com.sanchu.daily-sales.gofrugal'
ACCOUNT=b'browser-login'


class KeychainError(Exception):pass


def api(interactive=False):
    if sys.platform!='darwin':raise KeychainError('This credential store requires macOS.')
    sec=c.CDLL('/System/Library/Frameworks/Security.framework/Security')
    cf=c.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    ptr=c.c_void_p;u32=c.c_uint32
    for name,args in {
        'SecKeychainSetUserInteractionAllowed':[c.c_ubyte],
        'SecKeychainFindGenericPassword':[ptr,u32,ptr,u32,ptr,c.POINTER(u32),c.POINTER(ptr),c.POINTER(ptr)],
        'SecKeychainAddGenericPassword':[ptr,u32,ptr,u32,ptr,u32,ptr,c.POINTER(ptr)],
        'SecKeychainItemModifyAttributesAndData':[ptr,ptr,u32,ptr],
        'SecKeychainItemFreeContent':[ptr,ptr],
    }.items():
        fn=getattr(sec,name);fn.argtypes=args;fn.restype=c.c_int32
    cf.CFRelease.argtypes=[ptr];cf.CFRelease.restype=None
    sec.SecKeychainSetUserInteractionAllowed(bool(interactive))
    return sec,cf


def check(status):
    if status:raise KeychainError('Keychain access failed (status '+str(status)+'). Run bash setup_gofrugal_credentials.sh while logged into your Mac; unlock the login Keychain if needed.')


def credentials(interactive=False):
    if os.environ.get('SANCHU_CLOUD_DOWNLOAD_TEST') == '1':
        from cloud_credentials import credentials as cloud_credentials
        return cloud_credentials('GOFRUGAL')
    sec,cf=api(interactive);length=c.c_uint32();data=c.c_void_p()
    status=sec.SecKeychainFindGenericPassword(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT,c.byref(length),c.byref(data),None)
    check(status)
    try:result=json.loads(c.string_at(data,length.value).decode('utf-8'))
    finally:sec.SecKeychainItemFreeContent(None,data)
    if not result.get('username') or not result.get('password'):raise KeychainError('Stored login is incomplete. Run credential setup again.')
    return result


def store(username,password):
    sec,cf=api(True);item=c.c_void_p()
    payload=json.dumps({'username':username,'password':password}).encode('utf-8')
    status=sec.SecKeychainFindGenericPassword(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT,None,None,c.byref(item))
    if status==-25300:
        check(sec.SecKeychainAddGenericPassword(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT,len(payload),payload,None))
    else:
        check(status)
        try:check(sec.SecKeychainItemModifyAttributesAndData(item,None,len(payload),payload))
        finally:cf.CFRelease(item)


def main():
    if not sys.stdin.isatty():raise KeychainError('Run credential setup directly in Terminal, not through a pipe.')
    print('Store GoFrugal login in your Mac login Keychain. Nothing is sent to ChatGPT.')
    username=input('GoFrugal username: ').strip()
    password=getpass.getpass('GoFrugal password (hidden): ')
    confirm=getpass.getpass('Confirm password (hidden): ')
    if not username or not password or password!=confirm:raise KeychainError('Empty username/password or passwords differ. Nothing saved.')
    store(username,password)
    # Authorise the same Python executable that the downloader uses.
    credentials(interactive=True)
    credentials(interactive=False)
    print('SAVED: GoFrugal credentials in Mac Keychain; non-interactive access verified.')
    print('Next: test with --test-relogin --refresh, without --login.')


if __name__=='__main__':
    try:main()
    except (KeyboardInterrupt,EOFError):print('Stopped.');sys.exit(130)
    except KeychainError as exc:print('STOP: '+str(exc),file=sys.stderr);sys.exit(1)
