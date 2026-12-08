"""Windows Desktop configuration commands, only on the inherited owner channel."""
import asyncio
import ipaddress
import os
from pathlib import Path
import re
import shutil

from .certificates import initialize
from .errors import StoreError
from .local_provider import LocalProvider
from .provider import ProviderError
from .providers import ProviderRegistry
from .relay_files import save_json


def mesh_status(mesh):
    address = mesh.server.sockets[0].getsockname() if mesh.server else ("127.0.0.1", 7443)
    return {"initialized": mesh.identity is not None, "active": mesh.server is not None,
            "host": address[0], "port": address[1],
            "fingerprint": mesh.identity["fingerprint"] if mesh.identity else None}


async def start_mesh(mesh, host, port):
    if (mesh.server or type(host) is not str or type(port) is not int or not 0 <= port <= 65535):
        raise StoreError("Stop the active listener first and choose a valid address and port.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise StoreError("Enter a local IP address.") from None
    if address.is_multicast or address.is_unspecified:
        raise StoreError("Choose one local interface, not a wildcard or multicast address.")
    if not shutil.which("openssl"):
        git_bin = Path(os.environ["ProgramFiles"]) / "Git" / "usr" / "bin"
        if (git_bin / "openssl.exe").is_file():
            os.environ["PATH"] += os.pathsep + str(git_bin)
    try:
        if mesh.identity is None:
            mesh.identity = await asyncio.to_thread(initialize, mesh.core.store.path, mesh.vault)
        await mesh.start(str(address), port)
    except OSError:
        raise StoreError("Unable to start Relay TLS. Check the IP, port and certificate.") from None
    return mesh_status(mesh)


async def local_models(endpoint):
    if type(endpoint) is not str:
        raise StoreError("Enter a loopback /v1 endpoint.")
    try:
        models = await asyncio.to_thread(LocalProvider(endpoint).inventory)
    except (ValueError, OSError, ProviderError):
        raise StoreError("Cannot read local models. Check the running server and loopback /v1 URL.") from None
    return sorted(m for m in models if re.fullmatch(r"[^\x00-\x1f\x7f]{1,256}", m))


async def control(service, command, args):
    mesh = service.mesh
    if command == "desktop_status" and not args:
        return {"working": bool(service.jobs), "listening": mesh.server is not None}
    if command == "mesh_status" and not args:
        return mesh_status(mesh)
    if command == "mesh_start" and set(args) == {"host", "port"}:
        return await start_mesh(mesh, **args)
    if command == "mesh_stop" and not args:
        await mesh.close()
        return mesh_status(mesh)
    if command == "export_invite" and set(args) == {"path"} and type(args["path"]) is str:
        if not mesh.server:
            raise StoreError("Start the Relay listener before exporting an invitation.")
        from .windows_store import export_invite
        return export_invite(args["path"], mesh)
    if command == "local_models" and set(args) == {"endpoint"}:
        return await local_models(args["endpoint"])
    if command == "local_setup" and set(args) == {"endpoint", "model"}:
        state = service.core.store.path
        if args["model"] not in await local_models(args["endpoint"]):
            raise StoreError("Choose a model from the current local inventory.")
        async with service.inventory_lock:
            try:
                save_json(state / "providers.json", args)
            except FileExistsError:
                raise StoreError("A provider is already configured. Edit providers.json and restart Core.") from None
            except OSError:
                raise StoreError("Cannot save the local provider in this state folder.") from None
            configured = ProviderRegistry(state)
            service.registry.local = configured.local
            service.registry.entries["local-openai"] = configured.entries["local-openai"]
        await service.refresh_inventory()
        return {"configured": True}
    raise StoreError("Command unavailable in Windows Desktop.")
