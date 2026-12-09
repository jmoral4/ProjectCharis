import asyncio
import os
import threading
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(os.name == "nt", "Windows notification area")
class TrayTests(unittest.IsolatedAsyncioTestCase):
    async def test_tray_stop_cancels_only_its_service_and_releases_icon(self):
        from charis import windows_tray as tray
        from charis.relay import supervised

        ready = threading.Event()
        popup_seen = threading.Event()
        allow_quit = threading.Event()
        stopped = asyncio.Event()
        calls = []
        windows = []

        def notify(operation, data):
            windows.append(data._obj.window)
            calls.append(operation)
            ready.set()
            return True

        class FakeRelay:
            async def serve(self):
                try:
                    await asyncio.Future()
                finally:
                    stopped.set()

        def select_quit(owner, hwnd):
            popup_seen.set()
            if allow_quit.wait(3):
                owner.quit_relay()

        with patch.object(tray, "_notify", side_effect=notify), patch.object(
                tray.RelayTray, "_popup", autospec=True, side_effect=select_quit) as popup:
            service = asyncio.create_task(supervised(FakeRelay(), False))
            try:
                self.assertTrue(await asyncio.to_thread(ready.wait, 3))
                self.assertEqual(calls, [tray.NIM_ADD])
                hwnd = tray.w.HWND(windows[0])
                post = tray.user.PostMessageW
                self.assertTrue(post(hwnd, 0x111, tray.QUIT, 0))  # forged WM_COMMAND
                self.assertTrue(post(hwnd, tray.CALLBACK, 2, tray.WM_RBUTTONUP))
                self.assertTrue(post(hwnd, tray.CALLBACK, 1, tray.WM_RBUTTONUP))
                self.assertTrue(await asyncio.to_thread(popup_seen.wait, 3))
                self.assertFalse(stopped.is_set())
                allow_quit.set()
                await asyncio.wait_for(service, 3)
                popup.assert_called_once()
                self.assertTrue(stopped.is_set())
                self.assertEqual(calls, [tray.NIM_ADD, tray.NIM_DELETE])
                self.assertFalse(tray.user.IsWindow(hwnd))
            finally:
                allow_quit.set()
                service.cancel()
                await asyncio.gather(service, return_exceptions=True)

    def test_only_explicit_quit_selection_stops_relay(self):
        from charis import windows_tray as tray
        stop = Mock()
        icon = tray.RelayTray(stop)
        with patch.object(tray, "user") as user, patch.object(tray, "_track", side_effect=[0, 99, tray.QUIT]):
            icon._popup(None)
            icon._popup(None)
            stop.assert_not_called()
            icon._popup(None)
            stop.assert_called_once_with()
            self.assertEqual(user.DestroyMenu.call_count, 3)
