import socket
from queue import Empty, Queue
from threading import BoundedSemaphore, Event, Thread
from time import monotonic


REQUEST_SECONDS = 15
_DNS_SLOTS = BoundedSemaphore(4)


class RequestBudget:
    def __init__(self, cancelled: Event, expires: float) -> None:
        self.cancelled = cancelled
        self.expires = expires

    def remaining(self) -> float:
        if self.cancelled.is_set():
            raise InterruptedError("Request cancelled")
        remaining = self.expires - monotonic()
        if remaining <= 0:
            raise TimeoutError("Request exceeded its time limit")
        return remaining

    def resolve(self, host: str, port: int) -> list:
        self.remaining()
        if not _DNS_SLOTS.acquire(blocking=False):
            raise OSError("DNS resolver is busy")
        result = Queue(maxsize=1)

        def lookup() -> None:
            try:
                result.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
            except Exception as error:
                result.put(error)
            finally:
                _DNS_SLOTS.release()

        Thread(target=lookup, daemon=True).start()
        while True:
            try:
                addresses = result.get(timeout=min(0.1, self.remaining()))
            except Empty:
                continue
            self.remaining()
            if isinstance(addresses, Exception):
                raise addresses
            return addresses

    def __enter__(self):
        self.finished = Event()
        self.watcher = None
        return self

    def __exit__(self, *_exc) -> None:
        self.finished.set()
        if self.watcher is not None:
            self.watcher.join()

    def connect(self, target, timeout, source_address, *, address: str | None = None):
        host, port = target
        addresses = (socket.getaddrinfo(address, port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)
                     if address is not None else self.resolve(host, port))
        error = OSError("Host has no addresses")
        for family, kind, protocol, _, endpoint in addresses:
            sock = socket.socket(family, kind, protocol)
            try:
                sock.settimeout(min(timeout, self.remaining()))
                if source_address:
                    sock.bind(source_address)
                sock.connect(endpoint)
                # Keep a socket handle through TLS wrapping and HTTP response ownership changes.
                interrupt = sock.dup()
            except OSError as failure:
                sock.close()
                error = failure
                continue
            self.watcher = Thread(target=self.watch_socket, args=(interrupt,), daemon=True)
            self.watcher.start()
            return sock
        self.remaining()
        raise error

    def watch_socket(self, sock: socket.socket) -> None:
        with sock:
            try:
                while not self.finished.is_set():
                    if self.finished.wait(min(0.1, self.remaining())):
                        return
            except (InterruptedError, TimeoutError):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def read(self, response, limit: int) -> bytes:
        data = bytearray()
        while True:
            self.remaining()
            chunk = response.read1(65536)
            self.remaining()
            if not chunk:
                return bytes(data)
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError("Response exceeded its size limit")
