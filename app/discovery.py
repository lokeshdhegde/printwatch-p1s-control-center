"""Find only the configured printer via Bambu's local SSDP advertisements."""
import ipaddress
import re
import select
import socket
import time


def matching_host(raw, address, serial):
    if not serial or len(raw)>8192:
        return None
    text=raw.decode("utf-8","ignore")
    headers={}
    for line in text.splitlines()[1:]:
        key,sep,value=line.partition(":")
        if sep:headers[key.strip().lower()]=value.strip()
    if "bambulab" not in (headers.get("st","")+headers.get("nt","")).lower():return None
    if not re.search(r"(?:^|[:/\s])"+re.escape(serial)+r"(?:$|[:/\s])",headers.get("usn","")):return None
    try:
        ip=ipaddress.ip_address(address)
        if ip.is_private and not (ip.is_loopback or ip.is_unspecified or ip.is_multicast):return str(ip)
    except ValueError:pass
    return None


def discover_printer(serial, timeout=6):
    if not serial:return None
    request=('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: urn:bambulab-com:device:3dprinter:1\r\n\r\n').encode()
    sockets=[]
    try:
        for port in (0,1900,2021):
            stream=socket.socket(socket.AF_INET,socket.SOCK_DGRAM,socket.IPPROTO_UDP)
            try:
                stream.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                stream.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_TTL,1)
                stream.bind(("",port))
                if port:stream.setsockopt(socket.IPPROTO_IP,socket.IP_ADD_MEMBERSHIP,socket.inet_aton("239.255.255.250")+socket.inet_aton("0.0.0.0"))
                stream.setblocking(False);sockets.append(stream)
            except OSError:stream.close()
        if not sockets:return None
        for port in (1900,2021):
            try:sockets[0].sendto(request,("239.255.255.250",port))
            except OSError:pass
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            for stream in select.select(sockets,[],[],max(0,deadline-time.monotonic()))[0]:
                raw,address=stream.recvfrom(8192)
                host=matching_host(raw,address[0],serial)
                if host:return host
    finally:
        for stream in sockets:stream.close()
    return None
