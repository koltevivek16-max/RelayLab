"""Only operator-approved HTTPS routes. Connect to the validated address once."""
import http.client
import time
import threading
import math
from email.utils import parsedate_to_datetime
import ipaddress
import re
import socket
import ssl
from urllib.parse import urlsplit


def validate(url):
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?:/[!-~]*)?", url) or any(c in url for c in '#\\'):
        raise ValueError
    host = urlsplit(url).hostname
    if not host or len(host)>253 or '.' not in host or not host.split('.')[-1].isalpha():
        raise ValueError
    if any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.')):
        raise ValueError
    return host


class DirectHTTPS(http.client.HTTPSConnection):
    def connect(self):
        ips = [ipaddress.ip_address(row[4][0]) for row in
               socket.getaddrinfo(self.host, 443, socket.AF_INET, socket.SOCK_STREAM)]
        if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved or
                          ip in ipaddress.ip_network('168.63.129.16/32') for ip in ips):
            raise ValueError
        with socket.create_connection((str(ips[0]),443), timeout=5) as raw:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def retry_delay(value):
    """Parse seconds or an HTTP date and bound untrusted delays to one day."""
    if not value or len(value)>100:
        return 0
    try:
        seconds = int(value) if value.isascii() and value.isdecimal() else math.ceil(
            parsedate_to_datetime(value).timestamp()-time.time())
        return max(0,min(seconds,86400))
    except (TypeError,ValueError,OverflowError,OSError):
        return 0


def send(url, body, headers):
    host = validate(url)
    conn = DirectHTTPS(host, context=ssl.create_default_context(), timeout=5)
    try:
        conn.request('POST', url[len('https://'+host):] or '/', body, headers)
        # Per-read timeouts alone allow slow headers to monopolize the worker.
        sock = conn.sock
        def end_read():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        deadline = threading.Timer(10,end_read)
        deadline.daemon = True
        deadline.start()
        try:
            with conn.getresponse() as response:
                return response.status, retry_delay(response.getheader("Retry-After"))
        finally:
            deadline.cancel()
    finally:
        conn.close()
