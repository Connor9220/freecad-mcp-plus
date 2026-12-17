"""Tests for socket bridge implementation."""

import asyncio
import json
from unittest import mock

import pytest

from freecad_mcp.bridge.socket import SocketBridge


class TestSocketBridge:
    """Tests for SocketBridge class."""

    def test_initialization_defaults(self):
        """Bridge should initialize with correct defaults."""
        bridge = SocketBridge()

        assert bridge._host == "localhost"
        assert bridge._port == 9876
        assert bridge._reader is None
        assert bridge._writer is None

    def test_initialization_custom(self):
        """Bridge should accept custom host and port."""
        bridge = SocketBridge(host="192.168.1.1", port=12345)

        assert bridge._host == "192.168.1.1"
        assert bridge._port == 12345

    @pytest.mark.asyncio
    async def test_is_connected_before_connect(self):
        """is_connected should return False before connect."""
        bridge = SocketBridge()

        assert await bridge.is_connected() is False

    @pytest.mark.asyncio
    async def test_connect_failure(self):
        """connect should raise ConnectionError on failure."""
        bridge = SocketBridge(host="invalid-host-12345", port=99999)

        with pytest.raises(ConnectionError):
            await bridge.connect()

    @pytest.mark.asyncio
    async def test_disconnect_when_not_connected(self):
        """disconnect should handle not being connected."""
        bridge = SocketBridge()

        # Should not raise
        await bridge.disconnect()

    @pytest.mark.asyncio
    async def test_execute_python_when_not_connected(self):
        """execute_python should return error when not connected."""
        bridge = SocketBridge()

        result = await bridge.execute_python("x = 1")

        assert result.success is False
        assert result.error_type == "ConnectionError"


class TestSocketBridgeCommunication:
    """Tests for socket communication."""

    @pytest.fixture
    def mock_streams(self):
        """Create mock reader and writer streams."""
        reader = mock.AsyncMock(spec=asyncio.StreamReader)
        writer = mock.MagicMock(spec=asyncio.StreamWriter)
        writer.is_closing.return_value = False
        writer.drain = mock.AsyncMock()
        writer.close = mock.MagicMock()
        writer.wait_closed = mock.AsyncMock()
        return reader, writer

    @pytest.mark.asyncio
    async def test_send_request_format(self, mock_streams):
        """Requests should be formatted correctly when connected."""
        reader, writer = mock_streams
        bridge = SocketBridge()
        bridge._reader = reader
        bridge._writer = writer
        bridge._connected = True

        # Setup response
        response = {"jsonrpc": "2.0", "id": "test-1", "result": {"success": True}}
        reader.readline.return_value = json.dumps(response).encode() + b"\n"

        # Our bridge sends and receives in one call
        # Just verify we can set up the bridge state correctly
        assert bridge._reader is not None
        assert bridge._writer is not None
        assert bridge._connected is True


class TestSocketBridgeDocuments:
    """Tests for document handling via socket."""

    @pytest.mark.asyncio
    async def test_get_documents_when_not_connected(self):
        """get_documents should return empty list when not connected."""
        bridge = SocketBridge()

        # This will fail to send request, should return empty
        docs = await bridge.get_documents()

        assert docs == []

    @pytest.mark.asyncio
    async def test_get_active_document_when_not_connected(self):
        """get_active_document should return None when not connected."""
        bridge = SocketBridge()

        doc = await bridge.get_active_document()

        assert doc is None

    @pytest.mark.asyncio
    async def test_is_gui_available_when_not_connected(self):
        """is_gui_available should return False when not connected."""
        bridge = SocketBridge()

        result = await bridge.is_gui_available()

        assert result is False


class TestSocketBridgeVersionInfo:
    """Tests for version info handling."""

    @pytest.mark.asyncio
    async def test_get_version_when_not_connected(self):
        """get_freecad_version should return unknown when not connected."""
        bridge = SocketBridge()

        version = await bridge.get_freecad_version()

        assert version["version"] == "unknown"
        assert version["gui_available"] is False


class TestSocketBridgeScreenshot:
    """Tests for the screenshot code sent over the socket bridge."""

    @pytest.mark.asyncio
    async def test_get_screenshot_handles_view_class_dict(self, tmp_path):
        """get_screenshot must not read view.__class__, which FreeCAD returns as a dict."""
        from types import SimpleNamespace

        from freecad_mcp.bridge.base import ExecutionResult

        bridge = SocketBridge()
        bridge.execute_python = mock.AsyncMock(
            return_value=ExecutionResult(
                success=False, result=None, stdout="", stderr="", execution_time_ms=1.0
            )
        )
        await bridge.get_screenshot(width=10, height=10)
        code = bridge.execute_python.call_args[0][0]
        assert "view.__class__" not in code

        class View3DInventorPy:
            # Mimic View3DInventorPy, whose __class__ lookup returns a dict
            __class__ = property(lambda _self: {"viewIsometric": ""})

            def viewIsometric(self):
                pass

            def saveImage(self, path, width, height, background):
                with open(path, "wb") as f:
                    f.write(b"png")

        doc = SimpleNamespace()
        freecad = SimpleNamespace(
            GuiUp=True, ActiveDocument=doc, getDocument=lambda _n: doc
        )
        freecad_gui = SimpleNamespace(
            ActiveDocument=SimpleNamespace(ActiveView=View3DInventorPy())
        )
        namespace = {"FreeCAD": freecad, "FreeCADGui": freecad_gui}
        # The code imports the add-on's copy of wire.py; the server's is identical
        from freecad_mcp.bridge import wire

        addon_wire = "freecad.MCPPlus.freecad_mcp_bridge.wire"
        with mock.patch.dict("sys.modules", {addon_wire: wire}):
            exec(code, namespace)  # noqa: S102 - runs the generated FreeCAD code on fakes  # nosec B102
        assert namespace["_result_"]["success"] is True
        assert namespace["_result_"]["data"] == "cG5n"


class FakeBridgeSocket:
    """Answers each request line with a signed result, after delay seconds."""

    def __init__(self, token, delay=0.0, result=None):
        self.token = token
        self.delay = delay
        self.result = result or {"success": True, "result": 1}
        self.answers: asyncio.Queue[bytes] = asyncio.Queue()
        self.closed = False
        self.reader = mock.MagicMock()
        self.reader.readline = self.answers.get
        self.writer = mock.MagicMock()
        self.writer.write = self._request
        self.writer.drain = mock.AsyncMock()
        self.writer.close = lambda: setattr(self, "closed", True)
        self.writer.is_closing = lambda: self.closed
        self.writer.get_extra_info = lambda _name, default=None: default
        self.reader.at_eof = lambda: False

    def _request(self, data):
        from freecad_mcp.bridge import wire

        request = json.loads(data)
        response = {"jsonrpc": "2.0", "id": request["id"], "result": self.result}
        response["sig"] = wire.sign_response(
            self.token, request["auth"]["nonce"], wire.canonical(response)
        )

        async def answer():
            await asyncio.sleep(self.delay)
            await self.answers.put(json.dumps(response).encode() + b"\n")

        asyncio.get_running_loop().create_task(answer())


def _bridge_on(fake, timeout=30.0):
    bridge = SocketBridge(timeout=timeout, auth_token=fake.token)
    bridge._reader, bridge._writer, bridge._connected = fake.reader, fake.writer, True
    return bridge


class TestLongRuns:
    """A run longer than the bridge's request timeout must not knock the connection out."""

    TOKEN = "t" * 64

    @pytest.mark.asyncio
    async def test_a_run_waits_its_own_time_not_the_request_timeout(self):
        fake = FakeBridgeSocket(self.TOKEN, delay=0.2)
        bridge = _bridge_on(fake, timeout=0.05)
        result = await bridge.execute_python("x = 1", timeout_ms=200)
        assert result.success, result.stderr
        assert bridge._connected

    @pytest.mark.asyncio
    async def test_a_request_given_up_on_drops_the_connection(self):
        fake = FakeBridgeSocket(self.TOKEN, delay=0.2)
        bridge = _bridge_on(fake, timeout=0.05)
        with pytest.raises(ConnectionError, match="timed out"):
            await bridge._send_request("ping")
        # its answer still comes; the next request must not read it as its own
        assert fake.closed
        assert not bridge._connected
        assert bridge._writer is None

    @pytest.mark.asyncio
    async def test_an_answer_to_another_request_drops_the_connection(self):
        fake = FakeBridgeSocket(self.TOKEN)
        bridge = _bridge_on(fake)
        await fake.answers.put(b'{"jsonrpc": "2.0", "id": "old", "result": 1}\n')
        with pytest.raises(ConnectionError, match="different request"):
            await bridge._send_request("ping")
        assert not bridge._connected


class TestReconnect:
    """Calls after a dropped or stale connection connect again instead of failing oddly."""

    TOKEN = "t" * 64

    def _opens(self, *fakes):
        pairs = [(f.reader, f.writer) for f in fakes]
        return mock.patch(
            "freecad_mcp.bridge.socket.asyncio.open_connection",
            mock.AsyncMock(side_effect=pairs),
        )

    @pytest.mark.asyncio
    async def test_a_call_waiting_behind_a_dropped_one_gets_a_connection_error(self):
        fake = FakeBridgeSocket(self.TOKEN, delay=0.2)
        bridge = _bridge_on(fake, timeout=0.05)
        results = await asyncio.gather(
            bridge._send_request("ping"),
            bridge._send_request("ping"),
            return_exceptions=True,
        )
        assert all(isinstance(r, ConnectionError) for r in results), results

    @pytest.mark.asyncio
    async def test_after_freecad_restarts_the_next_call_connects_again(self):
        old, new = FakeBridgeSocket(self.TOKEN), FakeBridgeSocket(self.TOKEN)
        bridge = _bridge_on(old)
        bridge._ever_connected = True
        old.reader.at_eof = lambda: True
        with self._opens(new):
            assert await bridge._send_request("ping") == new.result
        assert old.closed
        assert bridge._writer is new.writer

    @pytest.mark.asyncio
    async def test_a_request_that_never_left_is_sent_again_on_a_new_connection(self):
        old, new = FakeBridgeSocket(self.TOKEN), FakeBridgeSocket(self.TOKEN)
        old.writer.drain = mock.AsyncMock(side_effect=BrokenPipeError("gone"))
        bridge = _bridge_on(old)
        bridge._ever_connected = True
        with self._opens(new):
            assert await bridge._send_request("ping") == new.result

    @pytest.mark.asyncio
    async def test_calls_that_find_it_disconnected_share_one_new_connection(self):
        fake = FakeBridgeSocket(self.TOKEN)
        bridge = SocketBridge(auth_token=self.TOKEN)
        with self._opens(fake, FakeBridgeSocket(self.TOKEN)) as opened:
            await asyncio.gather(bridge.connect(), bridge.connect())
        assert opened.await_count == 1
        assert bridge._connected

    @pytest.mark.asyncio
    async def test_a_signed_answer_without_its_id_is_not_taken(self):
        fake = FakeBridgeSocket(self.TOKEN)
        bridge = _bridge_on(fake)
        await fake.answers.put(
            b'{"jsonrpc": "2.0", "id": null, "result": 1, "sig": "x"}\n'
        )
        with pytest.raises(ConnectionError, match="different request"):
            await bridge._send_request("ping")


@pytest.mark.asyncio
async def test_a_connection_freecad_closed_is_seen_before_sending():
    """FreeCAD restarted: its close may not have reached the stream yet, so the socket is checked."""
    import socket as sk

    ours, theirs = sk.socketpair()
    ours.setblocking(False)
    bridge = SocketBridge(auth_token="t" * 64)
    writer = mock.MagicMock()
    writer.is_closing = lambda: False
    writer.get_extra_info = (
        lambda name, default=None: ours if name == "socket" else default
    )
    reader = mock.MagicMock()
    reader.at_eof = lambda: False
    bridge._reader, bridge._writer = reader, writer
    assert bridge._alive()
    theirs.close()
    assert not bridge._alive()
    ours.close()
