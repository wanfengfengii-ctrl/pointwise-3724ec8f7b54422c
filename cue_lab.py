from contextlib import contextmanager
from http.client import HTTPException, RemoteDisconnected
from threading import Lock, Thread

from proof.desk import ProofDesk
from screening_runtime import ApiError, JsonHandler, JsonServer, request_json, running_server
from tests import LivePair, film, issue, script


class ReplyCut:
    def __init__(self, target):
        self.target = target
        self._lock = Lock()
        self._armed = None

    def arm(self, path, phase):
        if not path.startswith("/") or phase not in ("before", "after"):
            raise ValueError("expected a POST path and before/after")
        with self._lock:
            if self._armed is not None:
                raise RuntimeError("a cut is already armed")
            self._armed = (path, phase)

    def take(self, path):
        with self._lock:
            if self._armed is None or self._armed[0] != path:
                return None
            _, phase = self._armed
            self._armed = None
            return phase


class RelayHandler(JsonHandler):
    def do_POST(self):
        relay = self.server.application
        try:
            body = self.read_body()
        except ApiError as error:
            self.reply(error.status, {"error": error.code, "message": str(error)})
            return

        phase = relay.take(self.path)
        if phase == "before":
            self.close_connection = True
            return
        try:
            status, result = request_json(relay.target(), self.path, body)
        except (OSError, HTTPException) as error:
            status, result = 503, {"error": "relay_unavailable", "message": str(error)}
        if phase == "after":
            self.close_connection = True
            return
        self.reply(status, result)


@contextmanager
def running_relay(relay):
    with JsonServer(relay, 0) as server:
        server.RequestHandlerClass = RelayHandler
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            worker.join()


class RelayedPair(LivePair):
    def __init__(self):
        super().__init__(seed=False)
        self.relay = ReplyCut(lambda: self.seat_url)

    def start_desk(self):
        self.desk_app = ProofDesk(self.desk_path, self.relay_url)
        context = running_server(self.desk_app, self.desk_port)
        self.desk_url = context.__enter__()
        self.desk_context = context
        self.desk_port = int(self.desk_url.rsplit(":", 1)[1])


@contextmanager
def relayed_pair():
    pair = RelayedPair()
    with running_relay(pair.relay) as pair.relay_url, pair:
        yield pair


def require_ok(response):
    status, result = response
    if status != 200:
        raise RuntimeError(f"HTTP {status}: {result}")
    return result


def verify_transport():
    with relayed_pair() as pair:
        require_ok(pair.desk("put_film", film(total_beats=30, dialogue=[[0, 8], [26, 30]])))
        require_ok(pair.desk("put_script", script()))
        proof = require_ok(pair.desk("issue_proof", issue("P", candidates=[{"a": 1, "b": 0}, {"a": 1, "b": 4}])))
        path = "/accept_proof"
        for phase, expected in (("before", 0), ("after", 1)):
            pair.relay.arm(path, phase)
            try:
                request_json(pair.relay_url, path, {"proof": proof})
            except RemoteDisconnected:
                pass
            else:
                raise RuntimeError(f"expected a lost response for {phase}")
            snapshot = require_ok(pair.snapshot())
            if snapshot["accepted_count"] != expected or snapshot["receipt_count"] != 0:
                raise RuntimeError(f"unexpected intake or play after {phase}: {snapshot}")

        pair.restart_seat()
        played = require_ok(pair.play("P", 8))
        receipt = played.get("receipt", {})
        if played["status"] != "played" or receipt.get("local_beat") != 8 or receipt.get("film_span", []) is not None:
            raise RuntimeError(f"expected the original V1 playback after restart: {played}")
        book = require_ok(pair.close_book("relay-control"))
        if book["played"] != [{"receipt": receipt, "origin": proof}]:
            raise RuntimeError(f"unexpected V1 handover: {book}")
        print("relay control: before=0 accepted, after=1 accepted, V1 playback and handover agree")


if __name__ == "__main__":
    verify_transport()
