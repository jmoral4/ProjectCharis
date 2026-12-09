import asyncio
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from charis import macos_menu, relay


class MenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_explicit_quit_stops_own_service(self):
        for reply in (b"", b"Q", b"R", b"RX", b"RQ"):
            with self.subTest(reply=reply):
                process = Mock(wait=AsyncMock(return_value=0))
                process.stdout = asyncio.StreamReader()
                process.stdout.feed_data(reply)
                process.stdout.feed_eof()
                stop = asyncio.Event()
                with patch.object(macos_menu, "_launch", AsyncMock(return_value=process)), \
                        contextlib.redirect_stderr(io.StringIO()) as warnings:
                    task = asyncio.create_task(macos_menu._watch("Core", stop))
                    if reply == b"RQ":
                        await asyncio.wait_for(stop.wait(), 1)
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                    else:
                        await asyncio.wait_for(task, 1)
                        self.assertIn("unavailable", warnings.getvalue())
                self.assertEqual(stop.is_set(), reply == b"RQ")
                process.stdin.close.assert_called_once()
                process.wait.assert_awaited_once()
                process.kill.assert_not_called()

    async def test_shutdown_during_launch_reaps_helper(self):
        started = asyncio.Event()
        ready = asyncio.Event()
        process = Mock(wait=AsyncMock(return_value=0))

        async def launch(role):
            started.set()
            await ready.wait()
            return process

        stop = asyncio.Event()
        with patch.object(macos_menu, "_launch", launch):
            task = asyncio.create_task(macos_menu._watch("Relay", stop))
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            ready.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
        process.stdin.close.assert_called_once()
        process.wait.assert_awaited_once()
        self.assertFalse(stop.is_set())

    async def test_invalid_role_and_non_mac_never_launch(self):
        with patch.object(macos_menu, "_launch") as launch, patch.object(sys, "platform", "linux"):
            async with macos_menu.status_item("Relay", asyncio.Event()):
                await asyncio.sleep(0)
            with self.assertRaises(ValueError):
                async with macos_menu.status_item("Other", asyncio.Event()):
                    self.fail()
            launch.assert_not_called()

    async def test_relay_quit_cancels_and_joins_only_selected_relay(self):
        events = []
        finished = []
        @contextlib.asynccontextmanager
        async def menu(role, stop):
            self.assertEqual(role, "Relay")
            events.append(stop)
            yield

        async def serve(index):
            try:
                await asyncio.Future()
            finally:
                finished.append(index)

        with patch.object(relay, "status_item", menu), patch.object(sys, "platform", "darwin"):
            tasks = [asyncio.create_task(relay.supervised(Mock(serve=lambda i=i: serve(i)), False))
                     for i in range(2)]
            await asyncio.sleep(0)
            events[0].set()
            await asyncio.wait_for(tasks[0], 1)
            self.assertEqual(finished, [0])
            self.assertFalse(tasks[1].done())
            events[1].set()
            await asyncio.wait_for(tasks[1], 1)
            self.assertEqual(finished, [0, 1])

    @unittest.skipUnless(sys.platform == "darwin" and os.getenv("CHARIS_TEST_MENU") == "1",
                         "requires a logged-in Mac and a disposable Core")
    async def test_native_quit_releases_core_socket(self):
        from charis.ipc import socket_path
        from charis.service import CoreService
        from charis.store import Store

        original = macos_menu.pkgutil.get_data("charis", "macos_menu.js")
        script = original.replace(b"    app.run", b"""    menu.performActionForItemAtIndex(menu.numberOfItems - 1)
    app.run""")
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            with Store(state) as store, patch.object(macos_menu.pkgutil, "get_data", return_value=script):
                service = CoreService(store)
                await asyncio.wait_for(service.run(), 6)
                self.assertTrue(service.stop.is_set())
                self.assertFalse(socket_path(state).exists())

    @unittest.skipUnless(sys.platform == "darwin" and os.getenv("CHARIS_TEST_MENU") == "1",
                         "requires an interactive Mac session and temporary menu items")
    async def test_native_menu_action_and_parent_eof(self):
        original = macos_menu.pkgutil.get_data("charis", "macos_menu.js")
        for role in ("Core", "Relay"):
            # Drive AppKit's actual target/action without Accessibility permission.
            script = original.replace(b"    app.run", b"""    if (!item.button.image.isNil() &&
                ObjC.unwrap(item.button.toolTip).includes(name) &&
                ObjC.unwrap(quit.title) === 'Quit ' + name)
                menu.performActionForItemAtIndex(menu.numberOfItems - 1)
    app.run""")
            with patch.object(macos_menu.pkgutil, "get_data", return_value=script):
                process = await macos_menu._launch(role)
            try:
                self.assertEqual(await asyncio.wait_for(process.stdout.readexactly(2), 5), b"RQ")
                process.stdin.close()
                self.assertEqual(await asyncio.wait_for(process.wait(), 3), 0)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
