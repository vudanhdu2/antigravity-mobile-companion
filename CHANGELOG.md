# Lịch Sử Phát Hành & Các Bản Cập Nhật (Changelog)

Toàn bộ lịch sử phiên bản, ngày giờ phát hành (múi giờ Việt Nam `GMT+7`) và mã commit đối chiếu của dự án **Antigravity Mobile Companion (Self-Host)** được công bố minh bạch dưới đây:

---

## `v2.6.1` — Phát hành: `05/12/2026 10:00 (GMT+7)`
- **Menu lệnh `/` thông minh đồng bộ trên cả `aihot.vn` & Self-Host (`web/index.html`)**:
  - Bổ sung đầy đủ bộ lệnh mới của Antigravity (`/swarm`, `/teamwork`, `/schedule`, `/automation`, `/btw`, `/plugin`...).
  - Tự động nạp danh sách **Skills đang cài trên PC** (từ `/api/ag-companion/customizations`) và gộp vào gợi ý `/` kèm huy hiệu `Skill`.
  - Lọc real-time theo chữ đang gõ (ưu tiên khớp tiền tố `startsWith`, hỗ trợ tìm cả trong mô tả) + điều hướng bàn phím `↑`/`↓`, `Tab`, `Esc`, `Enter` và thông báo rõ khi không có lệnh khớp.
  - Mở rộng bộ kiểm thử lên **27/27 PASS**.

---

## `v2.6.0` — Phát hành: `05/12/2026 01:20 (GMT+7)`
- **P0 — Tối ưu lõi PC, băng thông 4G/5G & sạch mã nguồn public**:
  - Cache `(mtime_ns, size)` cho `read_local_conversation_detail()` (Antigravity) & `conversation_summaries.db` (kèm `-wal` signature + `contextlib.closing`), giảm mạnh Disk I/O và chống bão WAL checkpoint.
  - Bật nén **HTTP `gzip`** tự động cho HTML/CSS/JSON (`web/index.html` giảm ~5x dung lượng qua 4G) và thêm socket send timeout `2.5s` cho `ws_send_frame()` chống 1 máy rớt sóng làm khựng broadcast.
  - Nâng cấp `/api/ag-companion/media` hỗ trợ **HTTP `Range` / `206 Partial Content`** & streaming chunk 64 KB (phát mượt video/audio tới 200 MB trên iOS Safari mà không ngốn RAM).
  - Xóa hoàn toàn đường dẫn/UUID cá nhân trong code public, đồng bộ `server_version` động và cập nhật fallback model lên **Gemini 4 Neon / Hydrogen / Carbon** & **Claude 5.5**.
- **P1 — Nâng cấp toàn diện `web/index.html` Self-Host**:
  - Đưa trực tiếp **Dual-Engine `ANTIGRAVITY ↔ CHATGPT PC (Codex Desktop)`** kèm thanh hạn mức **Tuần / 5 giờ** vào `web/index.html` trên cả Desktop và Mobile.
  - Biên dịch sẵn **CSS tĩnh offline `web/app.css` (37 KB)**, gỡ bỏ hoàn toàn `cdn.tailwindcss.com` giúp chạy 100% không cần Internet trên Wi-Fi LAN.
  - Cập nhật DOM tăng dần theo từng `data-msg-id` (không phá vùng bôi đen copy hay thanh cuộn ngang khối code/bảng khi AI đang stream), chỉ auto-scroll khi đang ở gần đáy và khôi phục vị trí cuộn Home Mobile khi bấm `←`.
  - Nâng cấp Markdown parser hỗ trợ **bảng (`|...|`)**, danh sách đánh số, blockquote (`> `), italic/strikethrough, phát `<video>`/`<audio>` inline và thêm nút **Trích dẫn (`Quote`)** + **Sao chép** cho mỗi câu trả lời AI.
- **P2 — PWA, Thông báo thông minh & WebSocket Delta**:
  - Bổ sung `web/manifest.webmanifest` + `web/sw.js` cài ra Màn hình chính iOS/Android và thông báo khi AI xong lượt chạy (`turn_done` — chặn bắn nhầm khi `canceled` hoặc subagent phụ).
  - Hỗ trợ giao thức **WebSocket Delta (`conversation_patch`)** khi chỉ có bước mới/đang stream ở cuối hội thoại (tự fallback bản đầy đủ khi rewind/sửa prompt).
  - Đồng bộ `src/RemoteAntigravityAgent.tsx` mới nhất và mở rộng bộ kiểm thử lên **26/26 PASS**.

---

## `v2.5.1` — Phát hành: `01/12/2026 22:30 (GMT+7)`
- **Chạy ngầm ẩn 100% cửa sổ console (`pythonw.exe`) trên Windows**:
  - `companion_server.py` (`_resolve_hidden_python_exe` + `spawn_wmi_detached_companion`) và `install-and-run.ps1` (Scheduled Task `AgMobileCompanionWatchdog`) ưu tiên `pythonw.exe` khi chạy `--detach` / khởi động cùng Windows, loại bỏ hoàn toàn cửa sổ `conhost.exe` thừa.
- **Nguồn sự thật `release-manifest.json` tự động đồng bộ GitHub ↔ `aihot.vn`**:
  - Chuẩn hóa metadata phiên bản, mốc phát hành gốc (`created_at`), thời điểm cập nhật (`updated_at`), mô tả, lệnh cài và lịch sử phát hành ngay trong repo để `aihot.vn` tự động đối chiếu và cập nhật đồng bộ mỗi khi có bản mới trên GitHub.
- **Đồng bộ mã nguồn sạch & hiển thị phiên bản động**:
  - Đồng bộ `src/RemoteAntigravityAgent.tsx` sạch 100% (xóa comment địa chỉ nội bộ).
  - Hiển thị phiên bản động `COMPANION_DISPLAY_VERSION` trên banner khởi động `companion_server.py` (xóa nhãn `v2.2` cũ) và mở rộng bộ kiểm thử tự động lên **21/21 PASS**.

---

## `v2.5.0` — Phát hành: `27/11/2026 (GMT+7)` · Commit `b99ad85`
- **Khử trùng lặp bước `step_index` khi sửa/rewind prompt & mở rộng chống lặp cho ChatGPT > 6 bước**:
  - Loại bỏ triệt để bong bóng người dùng bị lặp khi `transcript_full.jsonl` ghi đè cùng `step_index` (sửa hoặc quay lại bước cũ trong Antigravity IDE).
  - Mở rộng kiểm tra trùng lặp trên toàn bộ danh sách tin nhắn (thay vì chỉ 6 bước cuối) cho cả phiên ChatGPT PC tiếp nối (`cg_cont_u_`), phiên đang stream (`cg_act_u_`) và gói gửi lạc quan (`_optimistic_convs`), đồng thời chạy bộ lọc che bí mật `_sanitize_companion_text` trước khi so khớp để không bao giờ lộ khóa và không gây lệch chuỗi.
- **Bảo toàn byte gốc WebSocket Ping / Close (RFC 6455)**:
  - `ws_send_frame` hỗ trợ truyền trực tiếp `str | bytes`, phản hồi chuẩn mã khung Close (`0x8`) và giữ nguyên payload nhị phân của khung Ping (`0x9` -> `0xA`) giúp kết nối realtime ổn định trên Safari/Chrome di động và Cloudflare Tunnel.
- **Ẩn AI Subagent & `run_workflow` Worker khỏi thanh bên**:
  - Bổ sung bộ lọc `_is_hidden_ai_spawned_trajectory` tự động ẩn các luồng phụ `nestingDepth != 0`, `killed`, `parentConversationId`, `agentName`, `isSubagent` / `workflowWorker` khỏi sidebar.
- **Trải nghiệm gõ tiếng Việt & sao chép chuẩn Antigravity PC**:
  - Chặn gửi nhầm khi đang gõ tổ hợp dấu tiếng Việt IME (`!event.isComposing && event.keyCode !== 229`) trong `web/index.html`.
  - Gỡ `select-none` khỏi `<body>` giúp bôi đen và sao chép tự do mọi nội dung hội thoại.
  - Đồng bộ `src/RemoteAntigravityAgent.tsx` lên bản mới nhất (27/11/2026) và mở rộng bộ kiểm thử tự động lên **20/20 PASS**.

---

## `v2.4.0` — Phát hành: `08/11/2026 18:50 (GMT+7)` · Commit `8462141`
- **Dual-Engine Antigravity IDE + ChatGPT PC (Codex Desktop)**:
  - Chuyển đổi tức thì `ANTIGRAVITY` ↔ `CHATGPT`, đồng bộ danh mục Đã ghim, Dự án Công việc, Trò chuyện ChatGPT, hạn mức gói 5 giờ / hằng tuần theo thời gian thực (`wham/usage`), hỗ trợ giao việc & stream realtime cho cả phiên Local Codex (`01a...`) và phiên Cloud/TPP (`6af...`).

---

## `v2.3.0` — Phát hành: `07/11/2026 22:09 (GMT+7)` · Commit `7529c3e`
- **Tối ưu giao diện Mobile Web chuẩn `antigravity.google.com` & khóa `window.visualViewport`**:
  - Neo chặt khung nhập Prompt phía trên thanh địa chỉ và bàn phím ảo trên iOS/Android, thêm Bottom Sheet chọn Model và giao diện Home Mobile trực quan.

---

## `v2.2.0` — Phát hành: `29/10/2026 10:42 (GMT+7)` · Commit `24e1d80` & `b9daa3a`
- **Multi-Device Realtime Sync & WMI Detached Daemon (`--detach`)**:
  - Tự tách tiến trình bằng WMI `Win32_Process.Create` kèm watchdog chống Cloudflare Error 1033, sửa kẹt `sessionToken` cũ `401/429` và đồng bộ WebSocket đa thiết bị.
