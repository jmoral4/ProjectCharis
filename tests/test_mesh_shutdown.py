"""Exercise Core shutdown while real TLS clients are still connected."""
import asyncio
import unittest

from charis.certificates import context
from tests import test_mesh as mesh_helpers


class MeshShutdownTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = mesh_helpers.MeshTests.asyncSetUp
    asyncTearDown = mesh_helpers.MeshTests.asyncTearDown
    paired = mesh_helpers.MeshTests.paired
    start_relay = mesh_helpers.MeshTests.start_relay

    async def test_close_finishes_with_connected_relay(self):
        directory, _, _ = await self.paired()
        _, connection, _ = await self.start_relay(directory)
        self.assertFalse(connection.done())

        await asyncio.wait_for(self.service.mesh.close(), timeout=2)
        await asyncio.wait_for(asyncio.gather(connection, return_exceptions=True), timeout=2)

        self.assertIsNone(self.service.mesh.server)
        self.assertFalse(self.service.mesh.clients)
        self.assertFalse(self.service.mesh.peers)

    async def test_close_finishes_with_tls_client_waiting_to_identify(self):
        port = self.service.mesh.server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", port, ssl=context({}, bootstrap=True),
            server_hostname="charis-core",
        )
        try:
            await mesh_helpers.until(lambda: self.service.mesh.clients)
            # No hello or join was sent: shutdown must also close clients that
            # have not yet become registered Relay peers.
            self.assertFalse(self.service.mesh.peers)
            await asyncio.wait_for(self.service.mesh.close(), timeout=2)
            self.assertEqual(await asyncio.wait_for(reader.read(), timeout=2), b"")
            self.assertFalse(self.service.mesh.clients)
        finally:
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), timeout=2)
