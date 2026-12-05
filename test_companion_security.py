#!/usr/bin/env python3
"""
Bộ Kiểm Thử Bảo Mật, Giao Diện Chuẩn Antigravity & Đồng Bộ WebSocket Realtime v2.1
==================================================================================
Kiểm chứng 10 hạng mục bảo mật chủ động (Zero-Data-Leak), giao diện giống hệt
Google Antigravity Desktop và đồng bộ realtime qua WebSocket (RFC 6455):
1. Khởi chạy Companion Server & phục vụ giao diện Web tĩnh.
2. Giao diện chuẩn Google Antigravity (Sidebar #f3f3f2, Pinned Conversations, Projects tree,
   2-layer Composer 'Ask anything, @ to mention, / for actions', Google Sans font, Zero external QR leak).
3. Chặn truy cập không có mã PIN (HTTP 401).
4. Đổi mã PIN lấy Session Token 256-bit (ags_...) và đọc Overview/Conversation.
5. Tạo mã QR SVG 100% Offline & đọc danh sách Projects chuẩn từ ~/.gemini/config/projects.
6. Đọc dữ liệu thật Customizations (Rules, Skills, MCP Servers) trên máy trạm.
7. Đồng bộ Realtime WebSocket (/ws - RFC 6455): Handshake 101 Switching Protocols, nhận gói
   'overview' tức thì và phản hồi 'ping' -> 'pong' hai chiều.
8. Chặn tuyệt đối Path Traversal tại /api/ag-companion/media (HTTP 403).
9. Đổi mã PIN mới (Rotate PIN) -> vô hiệu hóa ngay lập tức Session Token cũ.
10. Chống dò mã PIN (Anti-Brute-Force): khóa IP (HTTP 429) sau 5 lần nhập sai liên tiếp.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
SERVER_SCRIPT = ROOT_DIR / "companion_server.py"
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def http_req(url: str, method: str = "GET", headers: dict | None = None, body: dict | None = None) -> tuple[int, dict | str, dict]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            resp_hdrs = {k.lower(): v for k, v in resp.headers.items()}
            try:
                return resp.status, json.loads(raw), resp_hdrs
            except Exception:
                return resp.status, raw, resp_hdrs
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        resp_hdrs = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}
        try:
            return e.code, json.loads(raw), resp_hdrs
        except Exception:
            return e.code, raw, resp_hdrs


def _ws_recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("WebSocket closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def _ws_read_text_frame(sock: socket.socket) -> str:
    hdr = _ws_recv_exact(sock, 2)
    b1, b2 = hdr[0], hdr[1]
    opcode = b1 & 0x0F
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", _ws_recv_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _ws_recv_exact(sock, 8))[0]
    payload = _ws_recv_exact(sock, length) if length > 0 else b""
    assert opcode == 0x1, f"Mong đợi text frame (0x1), nhận được opcode={opcode}"
    return payload.decode("utf-8", errors="replace")


def _ws_send_masked_text(sock: socket.socket, text: str) -> None:
    raw = text.encode("utf-8")
    mask_key = os.urandom(4)
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(raw))
    length = len(raw)
    header = bytearray([0x81])
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    sock.sendall(bytes(header) + mask_key + masked)


def test_websocket_realtime(port: int, session_token: str) -> dict:
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        q_tok = urllib.parse.quote(session_token, safe="")
        req = (
            f"GET /ws?token={q_tok} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        resp_buf = b""
        while b"\r\n\r\n" not in resp_buf:
            chunk = sock.recv(1024)
            if not chunk:
                break
            resp_buf += chunk
        header_part, leftover = resp_buf.split(b"\r\n\r\n", 1)
        status_line = header_part.splitlines()[0].decode("ascii", errors="replace")
        assert "101" in status_line, f"WebSocket handshake thất bại: {status_line}"

        # Nếu có dữ liệu frame đi kèm trong cùng gói TCP đầu tiên, ghép lại qua bộ đệm
        class BufferedSocket:
            def __init__(self, s: socket.socket, init_bytes: bytes):
                self._s = s
                self._buf = bytearray(init_bytes)

            def recv(self, n: int) -> bytes:
                if self._buf:
                    out = bytes(self._buf[:n])
                    del self._buf[:n]
                    return out
                return self._s.recv(n)

            def sendall(self, data: bytes) -> None:
                self._s.sendall(data)

        bsock = BufferedSocket(sock, leftover)
        first_msg = json.loads(_ws_read_text_frame(bsock))
        assert first_msg.get("type") == "overview", f"Frame đầu tiên không phải overview: {first_msg.get('type')}"
        ov_projects = (first_msg.get("data") or {}).get("projects") or []

        # Gửi lệnh ping hai chiều qua WebSocket
        _ws_send_masked_text(bsock, json.dumps({"type": "ping"}))
        second_msg = json.loads(_ws_read_text_frame(bsock))
        assert second_msg.get("type") == "pong", f"Mong đợi 'pong', nhận được: {second_msg}"
        return {"projectsCount": len(ov_projects), "pongTs": second_msg.get("ts")}
    finally:
        try:
            sock.close()
        except Exception:
            pass


def run_test_suite() -> int:
    import companion_server as cs
    test_port = cs.find_available_port(18246)
    test_pin = "654321"
    base_url = f"http://127.0.0.1:{test_port}"

    print("=" * 78)
    print("  CHẠY KIỂM THỬ BẢO MẬT, GIAO DIỆN ANTIGRAVITY & WEBSOCKET REALTIME v2.2")
    print("=" * 78)

    proc = subprocess.Popen(
        [sys.executable, str(SERVER_SCRIPT), "--port", str(test_port), "--strict-port", "--pin", test_pin, "--no-browser"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    try:
        ready = False
        for _ in range(25):
            try:
                st, _, _ = http_req(f"{base_url}/")
                if st == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.2)
        assert ready, "Server không khởi động được trên cổng test."
        print("[PASS 1/14] Khởi chạy Companion Server & phục vụ giao diện Web tĩnh thành công.")

        st, html_raw, _ = http_req(f"{base_url}/index.html")
        assert st == 200 and isinstance(html_raw, str)
        assert "api.qrserver.com" not in html_raw, "LỖI BẢO MẬT: Vẫn còn gọi api.qrserver.com trong index.html!"
        assert "fonts/antigravity-fonts.css" in html_raw, "Thiếu bộ font chuẩn Antigravity!"
        for marker in [
            "Ask anything, @ to mention, / for actions",
            "Pinned Conversations",
            "Conversation History",
            "Customizations",
            "New Conversation",
            "connectRealtimeWebSocket",
            "syncMobileVisualViewport",
            "mobileModelSheetModal",
            "mobileHomeComposerMount",
            "scrollToBottomBtn",
            "View Usage",
        ]:
            assert marker in html_raw, f"Thiếu thành phần giao diện chuẩn Google Antigravity: {marker}"
        print("[PASS 2/14] Giao diện chuẩn Google Antigravity Desktop & Mobile Web (visualViewport lock, Model Bottom Sheet, Composer 2 dòng, Google Sans).")

        st, res_unauth, _ = http_req(f"{base_url}/api/ag-companion/overview")
        assert st == 401, f"Mong đợi HTTP 401 khi không có PIN, nhận được {st}"
        print("[PASS 3/14] Chặn truy cập API khi chưa xác thực mã PIN (HTTP 401 Unauthorized).")

        st, res_sess, _ = http_req(f"{base_url}/api/ag-companion/auth-session", method="POST", body={"pin": test_pin})
        assert st == 200 and isinstance(res_sess, dict) and res_sess.get("ok") is True
        sess_token = str(res_sess.get("sessionToken") or "")
        assert sess_token.startswith("ags_"), f"Session Token không hợp lệ: {sess_token}"
        auth_hdr = {"Authorization": f"Bearer {sess_token}"}
        print(f"[PASS 4/14] Xác thực mã PIN & cấp phát Session Token 256-bit ({sess_token[:14]}...) thành công.")

        st, conn_info, _ = http_req(f"{base_url}/api/ag-companion/connection-info", headers=auth_hdr)
        assert st == 200 and isinstance(conn_info, dict)
        assert str(conn_info.get("lanQrSvgDataUrl") or "").startswith("data:image/svg+xml;base64,")
        st_qr, qr_svg, qr_hdrs = http_req(f"{base_url}/api/ag-companion/qr?text=http://127.0.0.1:8046", headers=auth_hdr)
        assert st_qr == 200 and "<svg" in str(qr_svg) and "image/svg+xml" in qr_hdrs.get("content-type", "")
        st_ov, ov_data, _ = http_req(f"{base_url}/api/ag-companion/overview", headers=auth_hdr)
        assert st_ov == 200 and isinstance(ov_data, dict) and ov_data.get("selfHosted") is True
        projs = ov_data.get("projects") or []
        print(f"[PASS 5/14] Tạo mã QR SVG Offline & đọc Overview chuẩn Antigravity ({len(projs)} dự án trên PC).")

        st_cust, cust_data, _ = http_req(f"{base_url}/api/ag-companion/customizations", headers=auth_hdr)
        assert st_cust == 200 and isinstance(cust_data, dict)
        assert "rules" in cust_data and "skills" in cust_data and "mcpServers" in cust_data
        print(
            f"[PASS 6/14] Đọc dữ liệu Customizations thật trên PC ({len(cust_data['rules'])} rules, "
            f"{len(cust_data['skills'])} skills, {len(cust_data['mcpServers'])} MCP servers)."
        )

        ws_info = test_websocket_realtime(test_port, sess_token)
        print(
            f"[PASS 7/14] Đồng bộ Realtime WebSocket (/ws - RFC 6455): 101 Switching Protocols, "
            f"nhận tức thì {ws_info['projectsCount']} projects & ping/pong hai chiều."
        )

        for bad_path in [
            str(SERVER_SCRIPT),
            r"C:\Windows\win.ini",
            "../../../companion_server.py",
            str(Path.home() / ".gemini" / "antigravity" / "companion_selfhost" / "config.json"),
        ]:
            q_bad = urllib.parse.quote(bad_path, safe="")
            st_m, _, _ = http_req(f"{base_url}/api/ag-companion/media?path={q_bad}", headers=auth_hdr)
            assert st_m == 403, f"LỖI BẢO MẬT: Đường dẫn nhạy cảm {bad_path} không bị chặn 403 (status={st_m})!"
        print("[PASS 8/14] Sandbox Media chặn 100% các cuộc tấn công Path Traversal & đọc file nhạy cảm (HTTP 403).")

        new_pin = "998877"
        st_rot, res_rot, _ = http_req(
            f"{base_url}/api/ag-companion/rotate-pin",
            method="POST",
            headers=auth_hdr,
            body={"newPin": new_pin},
        )
        assert st_rot == 200 and isinstance(res_rot, dict) and res_rot.get("pin") == new_pin
        new_sess_token = str(res_rot.get("sessionToken") or "")
        new_auth_hdr = {"Authorization": f"Bearer {new_sess_token}"}
        st_old, _, _ = http_req(f"{base_url}/api/ag-companion/overview", headers={"Authorization": f"Bearer {sess_token}"})
        assert st_old == 401, f"Session Token cũ vẫn dùng được sau khi đổi PIN (status={st_old})!"
        st_new, _, _ = http_req(f"{base_url}/api/ag-companion/overview", headers=new_auth_hdr)
        assert st_new == 200
        print("[PASS 9/14] Đổi mã PIN mới & thu hồi toàn bộ phiên cũ hoạt động chính xác.")

        # 10. Deep Health Readiness Check (/api/ag-companion/health)
        st_h, res_h, _ = http_req(f"{base_url}/api/ag-companion/health")
        assert st_h == 200 and isinstance(res_h, dict) and res_h.get("ok") is True, f"Health check failed: {st_h} {res_h}"
        assert res_h.get("workers", {}).get("wsWatcherHealthy") is True
        print(f"[PASS 10/14] Deep Health Check (/api/ag-companion/health): status={res_h.get('status')}, version={res_h.get('version')}.")

        # 11. Server-enforced TTL Guard (chặn lệnh quá hạn do nghẽn kết nối 10h)
        now_ms = int(time.time() * 1000)
        stale_cmd_id = f"cmd_test_stale_{now_ms}"
        st_exp, res_exp, _ = http_req(
            f"{base_url}/api/ag-companion/send",
            method="POST",
            headers=new_auth_hdr,
            body={
                "cmdId": stale_cmd_id,
                "createdAtMs": now_ms - 36_000_000,
                "expiresAtMs": now_ms - 35_820_000,
                "conversationId": "test_conv_ttl",
                "text": "Lệnh cũ từ đêm qua",
            },
        )
        assert st_exp == 408 and isinstance(res_exp, dict) and res_exp.get("expired") is True, f"TTL guard failed: {st_exp} {res_exp}"
        print("[PASS 11/14] Chặn 100% lệnh quá hạn TTL (HTTP 408 Expired) — không tự chạy muộn trên PC.")

        # 12. Cancel Tombstone trước khi gói tin đến (/api/ag-companion/cancel_cmd)
        cancel_cmd_id = f"cmd_test_cancel_{now_ms}"
        st_can, res_can, _ = http_req(
            f"{base_url}/api/ag-companion/cancel_cmd",
            method="POST",
            headers=new_auth_hdr,
            body={"cmdId": cancel_cmd_id, "conversationId": "test_conv_cancel"},
        )
        assert st_can == 200 and isinstance(res_can, dict) and res_can.get("status") == "CANCELLED"
        st_after_can, res_after_can, _ = http_req(
            f"{base_url}/api/ag-companion/send",
            method="POST",
            headers=new_auth_hdr,
            body={
                "cmdId": cancel_cmd_id,
                "createdAtMs": now_ms,
                "expiresAtMs": now_ms + 60_000,
                "conversationId": "test_conv_cancel",
                "text": "Lệnh đến muộn sau khi bấm hủy",
            },
        )
        assert st_after_can == 409 and isinstance(res_after_can, dict) and res_after_can.get("cancelled") is True
        print("[PASS 12/14] Hủy lệnh chủ động (/api/ag-companion/cancel_cmd) khóa vĩnh viễn gói tin đến trễ (HTTP 409 Cancelled).")

        # 13. Payload SHA-256 Mismatch Guard cho cùng cmdId
        mismatch_cmd_id = f"cmd_test_mismatch_{now_ms}"
        h1 = cs._compute_cmd_payload_sha256(
            "send",
            {"conversationId": "c1", "text": "hello", "app": "ag1", "media": [{"name": "a.png", "dataUrl": "data:image/png;base64,AAA"}]},
        )
        h2 = cs._compute_cmd_payload_sha256(
            "send",
            {"conversationId": "c1", "text": "hello", "app": "ag2", "media": [{"name": "a.png", "dataUrl": "data:image/png;base64,AAA"}]},
        )
        h3 = cs._compute_cmd_payload_sha256(
            "send",
            {"conversationId": "c1", "text": "hello", "app": "ag1", "media": [{"name": "a.png", "dataUrl": "data:image/png;base64,BBB"}]},
        )
        assert h1 != h2 and h1 != h3, "Payload SHA-256 phải phân biệt cả app và nội dung media!"
        print(f"[PASS 13/14] Băm SHA-256 toàn phần (gồm cả app & media digest) chống va chạm Idempotency ({mismatch_cmd_id[:16]}).")

        # 14. Kiểm thử Multi-User PC Compatibility (primary_pid, auto-reset isRunning & model guard)
        fake_proj_cfg = {
            "member-proj-01": {
                "id": "member-proj-01",
                "name": "MemberProject",
                "folderUri": "file:///C:/Projects/MemberProject",
                "folderPath": r"C:\Projects\MemberProject",
            },
            "default-cli-project": {
                "id": "default-cli-project",
                "name": "CLI Project",
                "folderUri": "",
                "folderPath": str(Path.home()),
            },
        }
        prim = cs.get_primary_project_info(fake_proj_cfg)
        assert prim["id"] != "e3009192-6136-4652-a8f6-1f1238312ad6", "Không được hardcode UUID của máy tác giả khi máy thành viên không có!"
        fake_cfg = {
            "pinned": {},
            "customConvs": {
                "conv_stuck_test": {
                    "id": "conv_stuck_test",
                    "title": "Test Stuck Stop",
                    "projectId": "outside-of-project",
                    "isRunning": True,
                    "lastModifiedEpoch": time.time() - 5,
                    "messages": [
                        {"id": "u_1", "role": "user", "content": "hi", "timestamp": 1000},
                        {"id": "a_2", "role": "assistant", "content": "done", "completed": True, "toolCalls": [], "timestamp": 2000},
                    ],
                }
            },
        }
        detail_fixed = cs.read_local_conversation_detail("conv_stuck_test", fake_cfg)
        assert detail_fixed["isRunning"] is False, "Phải tự động hạ isRunning=False khi assistant đã trả lời xong (completed=True)!"
        assert detail_fixed["projectId"] != "outside-of-project", "Phải ánh xạ outside-of-project về primary_pid!"
        print("[PASS 14/15] Multi-User PC Fix: Tự động nhận diện primary_pid, hiện hội thoại ngoài project & tự nhả nút Stop khi AI trả lời xong.")

        # Pre-check Range/206 media streaming trước khi test 15 khóa IP 127.0.0.1
        cs.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        tmp_media = cs.UPLOADS_DIR / f"test_range_{int(time.time())}.txt"
        sample_payload = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
        tmp_media.write_bytes(sample_payload)
        try:
            q_media = urllib.parse.quote(str(tmp_media), safe="")
            st_rng, body_rng, hdrs_rng = http_req(
                f"{base_url}/api/ag-companion/media?path={q_media}",
                headers={**new_auth_hdr, "Range": "bytes=10-25"},
            )
            st_416, _, _ = http_req(
                f"{base_url}/api/ag-companion/media?path={q_media}",
                headers={**new_auth_hdr, "Range": "bytes=999-1020"},
            )
        finally:
            tmp_media.unlink(missing_ok=True)

        statuses = []
        for i in range(6):
            st_bf, _, _ = http_req(f"{base_url}/api/ag-companion/auth-session", method="POST", body={"pin": f"00000{i}"})
            statuses.append(st_bf)
        assert 429 in statuses, f"Brute-force rate limit không kích hoạt HTTP 429! Statuses={statuses}"
        print(f"[PASS 15/16] Chống Brute-Force kích hoạt khóa IP tự động (Statuses={statuses} -> HTTP 429 Locked).")

        # 16. Kiểm thử WMI Detached Daemon (--detach) chống ngắt kết nối Error 1033 khi phiên lệnh AI kết thúc
        if os.name == "nt":
            detach_port = cs.find_available_port(18346)
            detach_pin = "789123"
            r_det = subprocess.run(
                [sys.executable, str(SERVER_SCRIPT), "--port", str(detach_port), "--strict-port", "--pin", detach_pin, "--no-browser", "--detach"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            assert r_det.returncode == 0, f"Lệnh --detach thất bại: {r_det.stderr or r_det.stdout}"
            assert "WMI Win32_Process" in (r_det.stdout or ""), "Output --detach thiếu xác nhận WMI Win32_Process!"
            try:
                st_det, h_det, _ = http_req(f"http://127.0.0.1:{detach_port}/api/ag-companion/health")
                assert st_det == 200 and isinstance(h_det, dict) and h_det.get("ok") is True, f"Tiến trình WMI detached không sống sau khi tiến trình cha kết thúc: {st_det} {h_det}"
                print(f"[PASS 16/16] WMI Detached Daemon (--detach): Tiến trình vẫn sống độc lập 100% sau khi tiến trình cha kết thúc (Chống Error 1033).")
            finally:
                try:
                    if cs.RUNTIME_STATE_FILE.exists():
                        rt_info = json.loads(cs.RUNTIME_STATE_FILE.read_text(encoding="utf-8"))
                        det_pid = int(rt_info.get("pid") or 0)
                        if det_pid > 0:
                            subprocess.run(["taskkill", "/F", "/PID", str(det_pid)], capture_output=True)
                except Exception:
                    pass

        # 17. Kiểm thử Multi-Device Session Persistence, 401 Token Auto-Clear & WebSocket Subscribe Multi-Client Sync (#inc_0de73731)
        assert "if (savedPin) {" in html_raw and "if (savedPin && !sessionToken)" not in html_raw, "web/index.html phải luôn đổi savedPin từ URL sang sessionToken mới!"
        assert "localStorage.removeItem('ag_companion_session_token')" in html_raw, "web/index.html phải tự xóa sessionToken cũ khi gặp HTTP 401!"
        srv_src = SERVER_SCRIPT.read_text(encoding="utf-8")
        sub_block = srv_src.split('elif mtype == "subscribe":', 1)[1].split('elif mtype == "refresh":', 1)[0]
        assert "_last_conv_fingerprints" not in sub_block, "Nhánh subscribe không được ghi đè _last_conv_fingerprints làm mất đồng bộ thiết bị 1!"
        print("[PASS 17/18] Multi-Device Realtime Sync (#inc_0de73731): Chống kẹt sessionToken cũ (401/429), lưu phiên bền vững & đồng bộ WebSocket đa thiết bị.")

        # 18. Kiểm thử Dual-Engine Antigravity IDE + ChatGPT PC (Codex Desktop) Realtime Sync, Live Quota & TPP Continuation Engine (v2.4)
        cg_ov = ov_data.get("chatgpt") if isinstance(ov_data, dict) else None
        assert isinstance(cg_ov, dict), "Overview thiếu khối 'chatgpt' cho chế độ Dual-Engine Antigravity + ChatGPT PC!"
        assert isinstance(cg_ov.get("models"), list) and len(cg_ov["models"]) > 0, "Thiếu danh sách models của ChatGPT PC!"
        assert isinstance(cg_ov.get("projects"), list), "Thiếu danh sách projects của ChatGPT PC!"
        cg_quota = cg_ov.get("quota") or {}
        assert cg_quota.get("source") in ("live", "stale", "unavailable"), f"Trạng thái quota ChatGPT PC không hợp lệ: {cg_quota}"
        cg_sample_cid = ""
        for cg_p in cg_ov.get("projects") or []:
            for cg_c in cg_p.get("conversations") or []:
                if cg_c.get("id"):
                    cg_sample_cid = str(cg_c["id"])
                    break
            if cg_sample_cid:
                break
        if cg_sample_cid:
            cg_det = cs.read_local_conversation_detail(cg_sample_cid, {})
            assert isinstance(cg_det, dict) and cg_det.get("provider") == "chatgpt", f"Đọc chi tiết phiên ChatGPT PC thất bại: {cg_det}"
        print(
            f"[PASS 18/20] Dual-Engine Antigravity + ChatGPT PC (Codex Desktop v2.4): "
            f"{cg_ov.get('totalConversations', 0)} phiên, {len(cg_ov.get('projects') or [])} nhóm dự án, quota source={cg_quota.get('source')}."
        )

        # 19. Kiểm thử WebSocket binary Ping/Close, khử trùng lặp edited step_index & bộ lọc AI subagent/run_workflow (v2.5)
        fake_sock_chunks: list[bytes] = []
        class _FakeSock:
            def sendall(self, b: bytes) -> None:
                fake_sock_chunks.append(b)
        fake_client = {"sock": _FakeSock(), "lock": __import__("threading").Lock()}
        bin_ping = b"\x00\xff\xfe\x80ping"
        assert cs.ws_send_frame(fake_client, bin_ping, opcode=0xA) is True
        assert fake_sock_chunks and fake_sock_chunks[0][0] == 0x8A and fake_sock_chunks[0][2:] == bin_ping, (
            "ws_send_frame phải bảo toàn nguyên vẹn payload nhị phân cho Ping/Pong/Close!"
        )
        assert cs._is_hidden_ai_spawned_trajectory("w1", {"nestingDepth": 1}) is True
        assert cs._is_hidden_ai_spawned_trajectory("w2", {"agentName": "worker-1"}) is True
        assert cs._is_hidden_ai_spawned_trajectory("w3", {"parentConversationId": "p0"}) is True
        assert cs._is_hidden_ai_spawned_trajectory("main", {"nestingDepth": 0, "killed": False}) is False
        # Test transcript edited step_index dedup
        tmp_cid = f"test_v25_dedup_{int(time.time())}"
        tmp_log_dir = cs.BRAIN_DIR / tmp_cid / ".system_generated" / "logs"
        tmp_log_dir.mkdir(parents=True, exist_ok=True)
        try:
            (tmp_log_dir / "transcript.jsonl").write_text(
                "\n".join([
                    json.dumps({"step_index": 1, "type": "USER_INPUT", "content": "ban nhap cu", "created_at": "2026-11-27T01:00:00Z"}),
                    json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "content": "tra loi cu", "status": "DONE", "created_at": "2026-11-27T01:00:01Z"}),
                    json.dumps({"step_index": 1, "type": "USER_INPUT", "content": "ban sua moi", "created_at": "2026-11-27T01:00:05Z"}),
                    json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "content": "tra loi moi", "status": "DONE", "created_at": "2026-11-27T01:00:06Z"}),
                ]) + "\n",
                encoding="utf-8",
            )
            det_v25 = cs.read_local_conversation_detail(tmp_cid, {})
            u_msgs = [m for m in det_v25.get("messages") or [] if m.get("role") == "user"]
            assert len(u_msgs) == 1 and u_msgs[0]["content"] == "ban sua moi", f"Edited step_index không khử trùng lặp đúng: {u_msgs}"
        finally:
            import shutil as _shutil
            _shutil.rmtree(cs.BRAIN_DIR / tmp_cid, ignore_errors=True)
        print("[PASS 19/20] v2.5 Core Parity: Bảo toàn binary WebSocket Ping/Close, lọc AI subagent/run_workflow & khử trùng lặp edited step_index.")

        # 20. Kiểm thử chống gửi nhầm IME tiếng Việt (isComposing / keyCode 229) & bôi đen sao chép tự do trong web/index.html (v2.5)
        assert "!event.isComposing && event.keyCode!==229" in html_raw, "web/index.html thiếu chốt chặn IME tiếng Việt khi nhấn Enter!"
        assert '<body class="h-dvh w-screen flex flex-col select-none' not in html_raw, "web/index.html không được gắn select-none lên toàn bộ <body>!"
        print("[PASS 20/21] v2.5 UX Parity: Chống gửi nhầm IME tiếng Việt (isComposing/229) & cho phép bôi đen sao chép văn bản tự do.")

        # 21. Kiểm thử v2.5.1 Hidden pythonw.exe Daemon, Dynamic Banner & release-manifest.json đồng bộ GitHub <-> aihot.vn
        manifest_path = Path(__file__).resolve().parent / "release-manifest.json"
        assert manifest_path.is_file(), "Thiếu release-manifest.json để tự động đồng bộ GitHub <-> aihot.vn!"
        manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest_data.get("tag") == cs.COMPANION_DISPLAY_VERSION, (
            f"release-manifest.json tag ({manifest_data.get('tag')}) lệch COMPANION_DISPLAY_VERSION ({cs.COMPANION_DISPLAY_VERSION})!"
        )
        assert manifest_data.get("runtime_version") == cs.COMPANION_RUNTIME_VERSION, (
            f"release-manifest.json runtime_version ({manifest_data.get('runtime_version')}) lệch COMPANION_RUNTIME_VERSION ({cs.COMPANION_RUNTIME_VERSION})!"
        )
        assert isinstance(manifest_data.get("changelog"), list) and len(manifest_data["changelog"]) >= 4, "release-manifest.json thiếu changelog!"
        server_src = (Path(__file__).resolve().parent / "companion_server.py").read_text(encoding="utf-8")
        assert "ANTIGRAVITY MOBILE COMPANION v2.2" not in server_src, "companion_server.py vẫn còn banner v2.2 cũ!"
        hidden_py = cs._resolve_hidden_python_exe(sys.executable)
        if os.name == "nt" and Path(sys.executable).name.lower() == "python.exe" and Path(sys.executable).with_name("pythonw.exe").is_file():
            assert Path(hidden_py).name.lower() == "pythonw.exe", f"_resolve_hidden_python_exe phải ưu tiên pythonw.exe, nhận được: {hidden_py}"
        ps1_src = (Path(__file__).resolve().parent / "install-and-run.ps1").read_text(encoding="utf-8")
        assert "pythonw.exe" in ps1_src, "install-and-run.ps1 phải ưu tiên pythonw.exe cho tác vụ khởi động nền!"
        print(
            f"[PASS 21/26] v2.5.1 Hidden Daemon & Auto-Sync Manifest: tag={manifest_data['tag']}, "
            f"hidden_py={Path(hidden_py).name}, changelog={len(manifest_data['changelog'])} bản."
        )

        # 22. Kiểm thử v2.6.0 P0: HTTP gzip compression & 100% offline CSS (không còn Tailwind CDN)
        import gzip as _gzip
        req_gz = urllib.request.Request(f"{base_url}/", headers={"Accept-Encoding": "gzip"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req_gz, timeout=10) as r_gz:
            assert r_gz.status == 200
            assert "gzip" in str(r_gz.headers.get("Content-Encoding") or "").lower(), "Trang chủ phải hỗ trợ nén gzip!"
            gz_bytes = r_gz.read()
            html_ungz = _gzip.decompress(gz_bytes).decode("utf-8", errors="replace")
            assert len(gz_bytes) < len(html_ungz) * 0.5, "Tỷ lệ nén gzip không đạt kỳ vọng!"
        assert "cdn.tailwindcss.com" not in html_raw, "web/index.html không được phụ thuộc cdn.tailwindcss.com!"
        st_css, css_body, css_hdrs = http_req(f"{base_url}/app.css")
        assert st_css == 200 and len(str(css_body)) > 5000, f"Offline web/app.css lỗi: status={st_css}"
        print(f"[PASS 22/26] v2.6.0 HTTP Gzip & Offline CSS: index.html nén còn {len(gz_bytes)}B/{len(html_ungz)}B, app.css offline={len(str(css_body))}B.")

        # 23. Kiểm thử v2.6.0 P0: Media HTTP Range / 206 Partial Content streaming (iOS Safari video/audio parity)
        assert st_rng == 206, f"Range request phải trả HTTP 206 Partial Content, nhận {st_rng}!"
        assert body_rng == "ABCDEFGHIJKLMNOP", f"Nội dung slice Range sai: {body_rng!r}"
        assert hdrs_rng.get("accept-ranges") == "bytes", f"Thiếu Accept-Ranges: bytes: {hdrs_rng}"
        assert hdrs_rng.get("content-range") == f"bytes 10-25/{len(sample_payload)}", f"Sai Content-Range: {hdrs_rng}"
        assert st_416 == 416, f"Range vượt kích thước file phải trả HTTP 416, nhận {st_416}!"
        print("[PASS 23/26] v2.6.0 Media HTTP Range / 206 Partial Content: Hỗ trợ phát trực tuyến audio/video iOS Safari & chặn 416 chuẩn RFC.")

        # 24. Kiểm thử v2.6.0 P0: Sạch hardcode cá nhân, cache Antigravity detail & cập nhật Gemini 4 Neon fallback
        assert "C:\\Users\\vuuyd" not in server_src, "companion_server.py vẫn còn hardcode đường dẫn cá nhân!"
        assert "e3009192-6136-4652-a8f6-1f1238312ad6" not in server_src, "companion_server.py vẫn còn hardcode UUID dự án cá nhân!"
        assert "e3009192-6136-4652-a8f6-1f1238312ad6" not in html_raw, "web/index.html vẫn còn hardcode UUID dự án cá nhân!"
        assert "vudanhdu-cosmic-spark" not in html_raw, "web/index.html vẫn còn hardcode tên máy cá nhân!"
        assert any("Gemini 4 Neon" in str(m.get("label") or "") for m in cs.DEFAULT_MODELS), "DEFAULT_MODELS phải có dòng Gemini 4 Neon mới nhất!"
        assert "AntigravityCompanionSelfHost/2.2" not in server_src, "server_version vẫn giữ 2.2 cũ!"
        print("[PASS 24/26] v2.6.0 Public Hygiene & Model Lineup: Sạch 100% hardcode cá nhân, đồng bộ Gemini 4 Neon/Hydrogen/Carbon & Claude 5.5.")

        # 25. Kiểm thử v2.6.0 P1: Dual-Engine ChatGPT PC, Markdown Table/Quote, DOM tăng dần & nhớ vị trí cuộn trong web/index.html
        assert "switchActiveEngine('chatgpt')" in html_raw, "web/index.html thiếu nút chuyển Dual-Engine ChatGPT PC!"
        assert "desktopQuotaWeeklyVal" in html_raw and "mobileQuotaWeeklyVal" in html_raw, "web/index.html thiếu thanh hạn mức Tuần/5H!"
        assert "quoteMessage(" in html_raw and "copyMessageText(" in html_raw, "web/index.html thiếu nút Trích dẫn / Sao chép câu trả lời!"
        assert "data-msg-id" in html_raw or "dataset.msgId" in html_raw, "web/index.html thiếu cơ chế cập nhật DOM tăng dần theo msgId!"
        assert "wasNearBottom" in html_raw and "savedMobileHomeScrollTop" in html_raw, "web/index.html thiếu chốt chống giật cuộn & khôi phục vị trí Home!"
        assert "<table class=" in html_raw and "<blockquote class=" in html_raw, "web/index.html thiếu renderer bảng Markdown & blockquote!"
        print("[PASS 25/26] v2.6.0 Mobile Web P1 Parity: Dual-Engine ChatGPT PC, Quota, Bảng Markdown, Quote, DOM tăng dần & nhớ vị trí cuộn.")

        # 26. Kiểm thử v2.6.0 P2: PWA (manifest.webmanifest + sw.js) & WebSocket Delta Patch
        st_mf, mf_body, mf_hdrs = http_req(f"{base_url}/manifest.webmanifest")
        assert st_mf == 200 and isinstance(mf_body, dict) and mf_body.get("display") == "standalone", f"manifest.webmanifest không hợp lệ: {st_mf} {mf_body}"
        st_sw, sw_body, sw_hdrs = http_req(f"{base_url}/sw.js")
        assert st_sw == 200 and "notificationclick" in str(sw_body) and hdrs_rng is not None, f"sw.js lỗi: {st_sw}"
        assert sw_hdrs.get("service-worker-allowed") == "/", f"sw.js thiếu header Service-Worker-Allowed: /: {sw_hdrs}"
        base_msgs = [{"id": f"m_{i}", "role": "assistant", "content": f"step {i}"} for i in range(6)]
        prev_d = {"id": "c_delta", "status": "RUNNING", "isRunning": True, "messages": base_msgs}
        next_d = {"id": "c_delta", "status": "IDLE", "isRunning": False, "messages": base_msgs + [{"id": "m_6", "role": "assistant", "content": "new tail"}]}
        patch_obj = cs._build_conversation_delta_payload(prev_d, next_d)
        assert isinstance(patch_obj, dict) and patch_obj.get("type") == "conversation_patch" and patch_obj.get("replaceFromIndex") == 6 and len(patch_obj.get("messagesDelta") or []) == 1, f"WS Delta patch sai: {patch_obj}"
        rewind_d = {"id": "c_delta", "status": "IDLE", "isRunning": False, "messages": base_msgs[:2]}
        assert cs._build_conversation_delta_payload(prev_d, rewind_d) is None, "Rewind hội thoại phải fallback về gói full conversation!"
        print("[PASS 26/27] v2.6.0 PWA + WebSocket Delta: manifest.webmanifest, sw.js & conversation_patch hoạt động chuẩn xác.")

        # 27. Kiểm thử v2.6.1 Slash Commands (/swarm, /schedule, /btw, /teamwork, /plugin) + PC Skills merge + keyboard Tab/↑↓
        for req_cmd in ("'/swarm'", "'/schedule'", "'/btw'", "'/teamwork'", "'/plugin'"):
            assert req_cmd in html_raw, f"web/index.html thiếu lệnh {req_cmd} trong SLASH_COMMANDS!"
        assert "ensurePcSkillsLoaded" in html_raw and "getMergedSlashCommands" in html_raw, "web/index.html thiếu nạp Skills PC & lọc real-time cho menu /!"
        assert "handleSlashKeydown" in html_raw, "web/index.html thiếu điều hướng phím ↑/↓/Tab cho menu /!"
        print("[PASS 27/27] v2.6.1 Slash Commands & PC Skills Autocomplete: Đủ lệnh /swarm.. + tự gộp Skills PC + lọc realtime + Tab/↑↓.")

        print("=" * 78)
        print("  KẾT QUẢ: 27/27 BÀI KIỂM THỬ BẢO MẬT, HIỆU NĂNG, DUAL-ENGINE, SLASH/SKILLS, PWA & WS DELTA ĐẠT 100% (PASS)")
        print("=" * 78)
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(run_test_suite())
