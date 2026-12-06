"""Test-side guard: any socket connection attempt inside the block is counted and refused. Lives under tests/ because the project forbids
importing `socket` in src/ (tests/test_api_paper_safety.py)."""


class NoNetwork:
    """Context manager: any attempt to open a socket during the simulation is counted and refused."""
    def __init__(self):
        self.attempts = 0

    def __enter__(self):
        import socket
        self._connect, self._create = socket.socket.connect, socket.create_connection
        def blocked(*a, **k):
            self.attempts += 1
            raise OSError('network is disabled inside the offline simulation')
        socket.socket.connect = blocked
        socket.create_connection = blocked
        return self

    def __exit__(self, *exc):
        import socket
        socket.socket.connect, socket.create_connection = self._connect, self._create
