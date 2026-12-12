# FDown – Tải video Facebook, TikTok, YouTube hàng loạt

<img src="web/logo.png" width="96" align="right">

Dán link **kênh** → FDown tự quét toàn bộ video → sắp xếp **mới nhất / xem nhiều nhất**, chọn video và tải về tốc độ cao.

| Nền tảng | Link hỗ trợ | Quét được |
|---|---|---|
| Facebook | `facebook.com/tenpage`, `profile.php?id=…`, link video/reel | Video, Reels |
| TikTok | `tiktok.com/@tenkenh` (hoặc gõ `@tenkenh`), link video | Toàn bộ video |
| YouTube | `youtube.com/@kenh`, `/channel/…`, playlist, link video/shorts | Video, Shorts |

## Cài đặt
Tải **`FDown-Setup-x.y.z.exe`** ở trang [Releases](https://github.com/luongthevietpt-rgb/FDown/releases/latest) và chạy. Không cần quyền Admin, đã kèm sẵn ffmpeg.
Bộ cài chưa được ký số nên Windows SmartScreen có thể cảnh báo → bấm *More info → Run anyway*.

**Tự động cập nhật:** mỗi lần mở, FDown kiểm tra bản mới trên GitHub. Có bản mới thì hiện thanh thông báo, bấm **Cập nhật ngay** là app tự tải, cài và mở lại.

## Cách dùng
1. Facebook: bấm **Đăng nhập Facebook** (góc phải) và tự đăng nhập trong cửa sổ riêng của FDown – chỉ 1 lần. TikTok/YouTube không cần đăng nhập.
2. Dán link kênh → **Quét video**.
3. Lọc theo nền tảng, Video / Reels-Shorts, tìm theo tiêu đề; sắp xếp Mới nhất / Xem nhiều nhất / Cũ nhất / Dài / Ngắn.
4. Tick chọn, *Chọn tất cả* hoặc *Chọn nhanh top 10/20/50/100* → **Tải xuống**.

Cài đặt: thư mục lưu, chất lượng (cao nhất / 1080p / 720p / 480p / MP3), số video tải song song, số luồng mỗi video, tự kiểm tra cập nhật.

## Chạy từ mã nguồn
```powershell
pip install -r requirements.txt
python app.py
```

## Phát hành bản mới (cho người phát triển)
1. Sửa code, commit.
2. Tạo tag và đẩy lên:
   ```powershell
   git tag v1.2.0
   git push origin v1.2.0
   ```
3. GitHub Actions tự build `FDown-Setup-1.2.0.exe` và tạo Release → mọi máy đã cài sẽ nhận cập nhật.

Nên phát hành định kỳ để có **yt-dlp** mới nhất (Facebook/TikTok/YouTube hay thay đổi).

## Cấu trúc
- `app.py` – server nội bộ, mở cửa sổ app (Edge chế độ app), API
- `core/scanner.py` – quét Facebook bằng trình duyệt (Playwright + Edge)
- `core/platforms.py` – quét kênh YouTube / TikTok (yt-dlp)
- `core/engine.py` – lấy thông tin, tải song song
- `core/updater.py` – tự động cập nhật qua GitHub Releases
- `web/` – giao diện cam đen, logo
- `FDown.spec`, `installer/` – đóng gói PyInstaller + Inno Setup
- Dữ liệu người dùng (cookie, cài đặt): `%LOCALAPPDATA%\FDown` (bản cài) hoặc `data/` (mã nguồn) – không bao giờ được đưa lên git.

Chỉ tải video bạn có quyền sử dụng; tôn trọng bản quyền của chủ sở hữu.
