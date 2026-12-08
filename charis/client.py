"""Unix-socket owner client. Never opens SQLite or starts a replacement Core."""

import socket
import time

from .ipc import (IO_TIMEOUT, MAX_COMMAND_BYTES, MAX_RESPONSE_BYTES, PROTOCOL_VERSION,
                  ProtocolError, check_socket, encode, frame, receive, require_owner, require_owner_transport, socket_path)
from .store import StoreError


def call(state_dir, command, args):
    require_owner_transport()
    path = socket_path(state_dir)
    raw = encode({"v": PROTOCOL_VERSION, "command": command, "args": args}, MAX_COMMAND_BYTES)
    try:
        check_socket(path)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(IO_TIMEOUT)
            connection.connect(str(path))
            require_owner(connection)
            connection.sendall(frame(raw))
            response = receive(connection, MAX_RESPONSE_BYTES)
    except (FileNotFoundError, ConnectionRefusedError):
        raise StoreError("Core is not running. Start charis --state-dir DIR serve in another terminal.") from None
    except (TimeoutError, ConnectionError):
        raise StoreError("Core connection interrupted; inspect status before retrying a command.") from None
    if type(response) is dict and type(response.get("v")) is int and response["v"] != PROTOCOL_VERSION:
        raise ProtocolError("Incompatible Core protocol; restart Core and update clients before retrying.")
    if (type(response) is not dict or type(response.get("v")) is not int
            or response["v"] != PROTOCOL_VERSION or type(response.get("ok")) is not bool):
        raise ProtocolError("Invalid Core response.")
    if not response["ok"]:
        if set(response) != {"v", "ok", "error"} or not isinstance(response["error"], str):
            raise ProtocolError("Invalid Core error response.")
        raise StoreError(response["error"])
    if set(response) != {"v", "ok", "result"}:
        raise ProtocolError("Invalid Core response fields.")
    return response["result"]


def wait_for_request(state_dir, request_id):
    """Attach to an attempt without owning it; interruption never sends cancel."""
    while True:
        result = call(state_dir, "request_status", {"request_id": request_id})
        if result["request"]["status"] != "in_flight":
            request = result["request"]
            return {**result["task"], "observed_request": {
                "id": request["id"], "status": request["status"], "outcome": request["outcome"],
            }}
        time.sleep(0.05)


def wait_for_queue(state_dir, queue_id):
    while True:
        result = call(state_dir, "queue_status", {"queue_id": queue_id})
        row = result["queue"]
        if row["state"] == "dispatched":
            return wait_for_request(state_dir, row["request_id"])
        if row["state"] != "pending":
            if row["state"] == "failed":
                raise StoreError("Queued work could not be admitted. Inspect chat status before retrying.")
            return result["task"]
        time.sleep(0.05)
