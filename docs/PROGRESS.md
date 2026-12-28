# VinReview: tình trạng triển khai (28/12/2026)

Đặc tả: [PLAN.md](PLAN.md). Cách chạy, test, triển khai: [README.md](../README.md).

## Đã làm

Giai đoạn 0–5 của mục 6: đăng ký và đăng nhập, lịch tính từ hạn nộp, cổng quyền và log truy cập, venue từ `ccfddl` và OpenReview, form nộp theo venue, mời và gợi ý người review, email nhắc hạn, Tasks, Notifications, Activity, tìm kiếm, tải bản thảo theo phiên bản, bôi đậm trên PDF, review có tên hoặc ẩn danh, phản hồi, console, hồ sơ, trang trưởng lab, trang quản trị.

**Đã kiểm:** 330 test trên PostgreSQL thật; `ruff` và `manage.py check` sạch; đi trọn quy trình bằng Chrome từ database trống; một agent tấn công thử quyền truy cập và ẩn danh, các lỗi tìm được đã sửa kèm test; đồng bộ đầy đủ từ hai nguồn hai lượt (3137 dòng venue; lượt sau, chạy bằng mã cuối, không tạo bản trùng, cập nhật 1 dòng).

## Chưa làm

| Việc | Cần gì |
|---|---|
| Sao lưu và diễn tập phục hồi | Chốt nơi đặt server (Q3) |
| CI | Thư mục chưa là git repo |
| Pilot (giai đoạn 6) | Một lab và một hạn thật |

## Chưa kiểm được

- Image Docker chưa từng build, `nginx.conf` chưa chạy (máy phát triển không có quyền dùng Docker).
- Gửi email qua máy chủ thật.
- Firefox, Safari, màn hình cảm ứng, trình đọc màn hình, PDF scan thật.
- Tranh chấp đồng thời khi mời, gửi trùng form và gỡ người review: test chỉ mô phỏng.
- Điều khoản sử dụng API OpenReview: mới dò từ khóa, chưa đọc hết. **Cần đọc trước khi bật `sync` trên server thật.**

## Khác với kế hoạch hoặc quyết định khi làm

- Gợi ý người review xếp theo chủ đề trùng rồi đến tải, **không theo số dư**, vì thứ tự đổi làm lộ ai vừa nộp.
- Review ẩn danh đã nộp thì trưởng lab cũng không thấy tên. Trưởng lab chỉ thấy tên người đang trễ.
- Email "đã trả lời lời mời" không ghi tên, để không nối được tên với mã ẩn danh.
- Đồng tác giả không có tab People; trưởng lab không thấy tên tác giả (đúng bảng quyền mục 4.6). **Cần team xác nhận.**
- Đồng bộ venue mất khoảng 50 phút vì OpenReview giới hạn 20 lượt/phút cho form.
- Không nhập các trang "ARR commitment" (bài đã được review).
- Thêm cột `paper.dates_changed_at` so với mục 4.3.
- Hạn nộp bị giới hạn tối đa 3 năm kể từ hôm nay.
- Mọi trang đều cần đăng nhập. Chỉ email thuộc `ALLOWED_EMAIL_DOMAINS` (mặc định `vinuni.edu.vn`) được vào và nhận mail.

## Giới hạn đã biết

- Người review rút lui sau khi đã nộp thì con số "đã nộp / cần nộp" có thể thiếu một người đang chờ.
- Gửi form hai lần khi trình duyệt tắt JavaScript vẫn tạo hai bài.
- Trang Activity dựng toàn bộ sự kiện rồi mới phân trang (0,22 giây với 300 bài).
- "Other venue" không lưu tên hội nghị.
- Track phụ có hai mốc mà OpenReview không ghi rõ (ví dụ KDD 2027 Applied Data Science và Datasets) hiện hạn đăng ký tóm tắt như hạn bài, tức là sớm hơn thật.
- Ẩn danh: tác giả biết họ đã mời ai (xem mục 4.6 của kế hoạch).
