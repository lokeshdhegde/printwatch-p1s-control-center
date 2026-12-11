"""Read macOS camera authorization without changing Privacy settings."""
import sys


def camera_permission():
    if sys.platform!="darwin":return "not_applicable"
    try:
        import ctypes
        ctypes.CDLL("/System/Library/Frameworks/AVFoundation.framework/AVFoundation")
        cf=ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        objc=ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        cf.CFStringCreateWithCString.restype=ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes=[ctypes.c_void_p,ctypes.c_char_p,ctypes.c_uint32]
        cf.CFRelease.argtypes=[ctypes.c_void_p]
        objc.objc_getClass.restype=ctypes.c_void_p;objc.objc_getClass.argtypes=[ctypes.c_char_p]
        objc.sel_registerName.restype=ctypes.c_void_p;objc.sel_registerName.argtypes=[ctypes.c_char_p]
        send=ctypes.CFUNCTYPE(ctypes.c_long,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p)(("objc_msgSend",objc))
        media=cf.CFStringCreateWithCString(None,b"vide",0x08000100)
        try:status=send(objc.objc_getClass(b"AVCaptureDevice"),objc.sel_registerName(b"authorizationStatusForMediaType:"),media)
        finally:cf.CFRelease(media)
        return {0:"not_determined",1:"restricted",2:"denied",3:"authorized"}.get(status,"unknown")
    except Exception:return "unknown"
