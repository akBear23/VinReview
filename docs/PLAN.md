# VinReview: kế hoạch và kiến trúc

Nguồn yêu cầu: `docs/VinReview-pitch.tex`, cộng yêu cầu bổ sung ngày 28/12/2026 (tự lấy deadline hội nghị, chỗ nộp bài theo venue, giao diện theo ảnh OpenReview). Trạng thái: **đã duyệt 28/12/2026; giai đoạn 0–5 đã triển khai**, xem [PROGRESS.md](PROGRESS.md).

**Hình dạng đã chọn:** một ứng dụng Django render phía server. Cơ sở dữ liệu chỉ lưu *sự kiện gốc* (ai đăng ký, ai mời, ai nhận lời, ngày đã chốt, email đã gửi). Việc đến hạn, trễ hạn, tải phản biện và email cần gửi đều *tính ra* từ các sự kiện đó.

## 1. Danh sách tính năng

### Pitch nêu rõ

| # | Tính năng |
|---|---|
| F1 | Tác giả đăng ký bài và hạn nộp |
| F2 | Tính lịch từ lịch riêng của lab (ví dụ: xin phản biện trước 21 ngày, gửi bản đầy đủ trước 14, hạn review trước 7) |
| F3 | Gửi email đúng người ở từng bước |
| F4 | Gợi ý người phản biện toàn VinUni theo chủ đề và tải hiện tại, không bao giờ gợi ý đồng tác giả |
| F5 | "Xin 2 review thì cho 2 review"; trưởng lab chỉnh được cho sinh viên mới |
| F6 | Form review theo định dạng của hội nghị hoặc tạp chí đích |
| F7 | Bôi đậm chữ và bình luận trực tiếp trên PDF |
| F8 | Email khi có yêu cầu mới và trước hạn; trưởng lab được báo review trễ |
| F9 | Phản biện từ nhóm mình, lab khác hoặc trường/viện khác trong VinUni |
| F10 | Tác giả quyết định ai mở được từng bản thảo |
| F11 | Ghi log mọi lượt truy cập |

### Bổ sung theo yêu cầu (không có trong pitch)

| # | Tính năng |
|---|---|
| F12 | Tự lấy deadline các hội nghị, cập nhật hằng ngày |
| F13 | Mỗi hội nghị có trang venue kiểu OpenReview, tác giả nộp bài vào đó **để review nội bộ** |
| F14 | Các trang theo ảnh OpenReview team cung cấp: Notifications, Activity, Tasks, Profile, tìm kiếm, console theo venue |
| F15 | Phản hồi nhiều tầng dưới mỗi review (trang forum) |
| F16 | Form nộp bài khác nhau theo từng venue |
| F17 | Người review tự chọn hiện tên hay ẩn danh |

F13 không nộp bài cho hội nghị. Nút ghi rõ "Submit for internal review", kèm link trang chính thức, để không ai tưởng mình đã nộp cho hội nghị.

### Ngầm định (cần để các tính năng trên chạy được)

Đăng nhập và hồ sơ (lab, chủ đề); lab có trưởng lab và lịch; danh sách đồng tác giả; nhận hoặc từ chối lời mời, rút lui; tải PDF nhiều phiên bản; viết, nộp, đọc review; đổi hạn và đóng bài; trang xem log; người quản lý form của các venue; trang "việc của tôi".

### Không có trong pitch nên không làm

AI viết review, ghép cặp bằng LLM, quyết định accept/reject, bình luận công khai, trang bài công khai, đồng bộ lịch, app di động. Chữ "AI" trong pitch chỉ công cụ lập trình. Bản thảo không được gửi ra dịch vụ bên ngoài.

## 2. Các luồng và hệ thống bên ngoài

| Luồng | Đường đi |
|---|---|
| Tham gia | Đăng ký bằng email thuộc domain cho phép, hoặc được mời → link đặt mật khẩu → chọn lab, chủ đề |
| Đồng bộ venue | Mỗi ngày tải dữ liệu `ccfddl` và OpenReview → kiểm tra → cập nhật bảng venue và form nộp |
| Đăng ký bài | Chọn venue (hoặc "Other" và tự nhập hạn) → tiêu đề, abstract, chủ đề, đồng tác giả → xem lịch đề xuất → xác nhận |
| Venue đổi hạn | Báo chủ bài → chủ bài xác nhận → lịch mới dời theo |
| Mời | Gợi ý hoặc tìm theo tên → lời mời → email. Mời nghĩa là tác giả cho phép mở bản thảo, có hiệu lực khi nhận lời |
| Trả lời | Người được mời thấy tiêu đề, abstract, lịch (chưa thấy PDF) → nhận hoặc từ chối → báo tác giả |
| Tải bản thảo | Kiểm tra file → lưu ngoài web root → cấp quyền cho người đã chọn → email |
| Đọc | Kiểm tra quyền → ghi log → mới trả PDF |
| Review | Bôi đậm, điền form, nộp → tác giả mới thấy → email |
| Phản hồi | Tác giả và người review trao đổi dưới review đó → email cho bên kia |
| Nhắc hạn | Tiến trình `tick` → tính email còn thiếu → SMTP |
| Đổi hạn | Sửa hạn → lịch mới hiện ngay → báo người phản biện; nhắc cũ tự mất hiệu lực |
| Rút lui / gỡ người | Thu quyền ngay → báo cho bên còn lại |
| Đóng bài | Dừng nhắc, thu quyền người ngoài nhóm tác giả, báo họ |

Bên ngoài: SMTP, trình duyệt (chạy PDF.js trên PDF không tin cậy), đĩa (PDF), PostgreSQL, TLS/reverse proxy, nơi sao lưu, đồng hồ (giờ Việt Nam), GitHub và API công khai của OpenReview (chỉ đọc dữ liệu venue, không gửi dữ liệu nào của người dùng). Không giả định SSO hay hệ thống nào của VinUni. Hệ thống nộp bài của hội nghị không được gọi tới: tác giả tự nộp.

## 3. Hai hình dạng kiến trúc

| | A: lưu trạng thái + hàng đợi job | **B: lưu sự kiện, tính mọi thứ (chọn)** |
|---|---|---|
| Ý tưởng | Bài có cột `status`; mỗi chuyển trạng thái tạo, hủy, dời job nhắc việc | Lệnh chỉ ghi sự kiện; hàm thuần tính lịch, việc cần làm, email |
| Chữ ký chính | `fire(paper, event)`, `enqueue(job)`, `cancel_for(paper, kinds)`, `grant()/revoke()` | `obligations(today)`, `plan(now)`, `tick(now)` |
| Mỗi trạng thái một chủ | Ngày nằm ở bài, ở task và ở job | Ngày chỉ nằm ở bài |
| Một cách làm một việc | Email đi từ cả chuyển trạng thái lẫn job | Mọi email đi qua `plan()` + `tick()` |
| Người gọi cần biết | Mỗi lệnh phải nhớ hủy và dời job nào | Lệnh chỉ ghi dữ liệu của nó |

B thắng cả ba tiêu chí. Lỗi điển hình của A (nhắc theo ngày cũ sau khi đổi hạn) không xảy ra trong B. Giá phải trả: mỗi lần chạy, `tick` quét lại mọi bài đang mở (vài trăm dòng, không đáng kể).

## 4. Thiết kế

### 4.1 Công nghệ

| Phần | Chọn | Lý do |
|---|---|---|
| Ứng dụng | Python, Django bản LTS hiện hành, template server | Có sẵn đăng nhập, CSRF, form, migration, email, admin. Đội không có frontend lead nên không làm SPA |
| CSDL | PostgreSQL | Ràng buộc; role của app chỉ được thêm vào log, không được sửa |
| Gửi mail | Cùng image, `manage.py tick` lặp mỗi phút, khóa advisory | Không cần Redis hay Celery |
| PDF | PDF.js (chép vào repo) + một file JS | JS đáng kể duy nhất |
| Chạy | Docker Compose trên một VM: proxy (TLS, giới hạn đăng nhập), web, tick, db | Ít thành phần |

Phụ thuộc runtime: Django, psycopg, gunicorn, PyYAML (đọc dữ liệu venue), markdown-it-py và mdit-py-plugins (Markdown, công thức), PDF.js, KaTeX.

**Lưu ý máy hiện tại:** thư mục dự án nằm trên ổ `fuseblk`, file có quyền 777. Mã nguồn để đây được; **CSDL và PDF phải nằm trong Docker named volume trên đĩa Linux**.

### 4.2 Module và chữ ký

```text
web/ (views, templates)  →  core/  ←  mail/          core không import web hay mail

core/schedule.py    thuần: không DB, không đồng hồ
  Base  = (request: int, draft: int, review: int)     # số ngày trước hạn, 1 ≤ review ≤ draft ≤ request
  Dates = (draft_due: date, reviews_due: date, deadline: date)
  propose(base, deadline, today) -> Dates
  replan(base, current: Dates, new_deadline, today, has_draft, reviews_pending) -> Dates
  review_due(dates, access_from: date|None, pulled_in_on: date|None) -> date|None

core/gate.py        nơi duy nhất quyết định quyền và ghi access_log
  view_paper(actor, paper_id, ip) -> PaperView        # chỉ gồm phần actor được xem
  open_pdf(actor, draft_id, ip) -> BinaryIO           # kiểm tra → ghi log → trả file
  signature(participant_id, viewer) -> str            # nơi duy nhất biến người review thành chữ để hiển thị
  # không có quyền → NotFound (không lộ là bài có tồn tại)

core/actions.py     nơi duy nhất ghi bảng nghiệp vụ; mỗi hàm tự kiểm tra quyền
  register_paper(actor, PaperInput) -> PaperId              # nút nộp ở trang venue cũng gọi hàm này
  save_venue(admin, VenueInput) -> VenueId                  # thêm tay hoặc sửa và khóa
  set_coauthors(actor, paper_id, emails) -> None
  invite(actor, paper_id, email, role: "reviewer"|"viewer") -> ParticipantId
  respond(actor, participant_id, accept: bool) -> None      # cũng dùng để rút lui
  remove(actor, participant_id) -> None
  upload_draft(actor, paper_id, file, exclude: set[PersonId]) -> DraftId
  set_access(actor, draft_id, person_id, allowed: bool) -> None
  change_deadline(actor, paper_id, deadline) -> Dates
  add_highlight(actor, draft_id, HighlightInput) -> HighlightId
  delete_highlight(actor, highlight_id) -> None
  save_review(actor, participant_id, answers, submit: bool, signed: bool|None) -> None   # nộp thì bắt buộc chọn signed
  reveal_identity(actor, participant_id) -> None            # ẩn danh → hiện tên, không có chiều ngược
  add_reply(actor, review_id, parent_id|None, body) -> ReplyId   # chỉ sau khi review đã nộp
  close_paper(actor, paper_id) -> None
  set_give_quota(lead, person_id, n: int) -> None
  set_lab_base(lead, lab_id, Base) -> None

core/obligations.py
  Obligation = (kind: ANSWER|FIND_REVIEWERS|UPLOAD|REVIEW|SUBMIT, person_id, paper_id, due: date, done_at|None)
  obligations(today, person_id=None) -> list[Obligation]    # trang Tasks và email dùng chung

core/venues.py      cùng actions là hai nơi ghi bảng venue (import tự động / sửa tay)
  parse_ccfddl(files), parse_openreview(json) -> list[VenueRecord]  # thuần, dữ liệu không tin cậy
  local_deadline(printed: datetime, tz: str) -> (cutoff_utc, date)
  sync_venues(now) -> SyncReport                            # chạy hằng ngày, không ghi đè dòng đã khóa

core/feeds.py       chỉ đọc, lọc theo gate
  render_markdown(text) -> SafeHtml                         # dùng cho cả trang và tab Preview
  activity(actor) -> list[Event]                            # suy ra từ các mốc thời gian đã lưu
  search(actor, q) -> SearchResults

core/matching.py    chỉ đọc
  suggest(paper_id, limit=10) -> list[Suggestion]           # người, chủ đề trùng, tải (không xếp theo số dư)
  balance(person_id) -> int

mail/
  Wanted = (key, kind, to, paper_id)
  plan(now, paper_id=None) -> list[Wanted]                  # chỉ đọc
  tick(now) -> TickReport                                   # nơi duy nhất gửi mail nghiệp vụ
  inbox(actor) -> list[Message];  mark_read(actor, ids)     # trang Notifications; chỉ mail/ ghi email_log
```

### 4.3 Dữ liệu

```text
lab          name, lead_id, base_request=21, base_draft=14, base_review=7
person       email (duy nhất, chữ thường), name, lab_id, give_per_paper=2, topics
topic        name
venue        source (ccfddl|openreview|manual), external_id, round_no, series, year, full_name,
             short_name, area, website, contact, location, dates, printed_deadline, tz, cutoff_utc,
             deadline, abstract_cutoff_utc, submission_form_id, revision, hidden, locked, synced_at
                                                                   UNIQUE(source, external_id, round_no)
venue_form   kind submission|review, series, fields (JSON), created_at   bất biến; sửa = bản mới
paper        owner_id, lab_id, title, abstract, topics (= Keywords), review_form_id,
             submission_form_id, extra (JSON trường của venue),
             venue_id (trống nếu "Other"), venue_revision_seen,
             deadline, draft_due, reviews_due, base_*(chép từ lab), give_back(chép từ person),
             schedule_rev, pulled_in_on, dates_changed_at, registered_at, closed_at
participant  paper_id, person_id, role author|reviewer|viewer, invited_at, responded_at,
             accepted, ended_at, alias (4 ký tự ngẫu nhiên)        UNIQUE(paper, person)
draft        paper_id, number, path, sha256, size, uploaded_at     bất biến
grant        draft_id, person_id, granted_at, revoked_at
review       participant_id (duy nhất), draft_id, answers (JSON), signed, updated_at, submitted_at
highlight    participant_id, draft_id, page, rects (tọa độ PDF), quote, body, created_at
reply        review_id, parent_id, author_id, body, created_at
access_log   at, actor_id, paper_id, draft_id, action, allowed, ip       chỉ thêm
email_log    dedup_key (duy nhất), to_id, kind, paper_id, subject, body, attempts, next_try_at,
             sent_at, failed_at, read_at, last_error
tick_run     finished_at
```

`UNIQUE(paper, person)` khiến một người không thể vừa là đồng tác giả vừa là phản biện của cùng bài, kể cả khi mời tay. Đồng tác giả ngoài hệ thống vẫn là một dòng `person` chưa có mật khẩu.

| Trạng thái | Chủ sở hữu duy nhất |
|---|---|
| Deadline của hội nghị | `venue` |
| Lịch của bài | 3 cột ngày trên `paper` (đổi lịch lab hay đổi venue không tự làm dời bài đang chạy) |
| Ai thuộc về bài | `participant` |
| Ai mở được bản thảo | tác giả theo vai; người khác: `grant` còn hiệu lực **và** `participant` còn hiệu lực |
| Đã nộp review | `review.submitted_at` |
| Hiện tên hay ẩn danh | `review.signed`; chỉ `gate.signature()` đọc để hiển thị |
| Trạng thái, trễ hạn, tải, số dư | không lưu, tính ra |
| Email đã gửi | `email_log` (không quyết định email nào *nên* gửi) |

### 4.4 Quy tắc ngày

Mọi ngày là ngày dương lịch theo giờ Việt Nam. Hạn lấy từ venue được đổi tự động (mục 4.8); với "Other", tác giả nhập hạn đã đổi sang giờ Việt Nam. Hạn đã qua thì bị từ chối.

- **Đủ thời gian:** `draft_due = deadline − base_draft`, `reviews_due = deadline − base_review`.
- **Đăng ký muộn** (còn `left` ngày, ít hơn `base_request`): co tỷ lệ, `review = max(min(1,left), floor(base_review × left / base_request))`, `draft = max(review, floor(base_draft × left / base_request))`. Không từ chối; hiện cảnh báo "lịch rút gọn". Ví dụ còn 9 ngày: bản thảo trước 6 ngày, review trước 3 ngày.
- **Dời hạn:** cả hai mốc dịch đúng bằng số ngày dời. Chỉ khi kéo hạn **sớm lại** và một mốc chưa hoàn thành rơi vào quá khứ thì mới co lại lịch. Tác giả xác nhận trước khi lưu.
- **Hạn của từng phản biện:** `min(deadline, max(reviews_due, ngày_có_quyền_đọc + 3, ngày_kéo_sớm + 2))`. Chưa có bản thảo thì không có hạn và **không bị tính trễ**. Người thay thế không bị trễ ngay khi nhận lời.

Ba hàm trên đã được mô phỏng bằng script tạm (417.615 trường hợp): thứ tự mốc luôn đúng, gia hạn không bao giờ làm co lịch, hạn phản biện luôn nằm giữa ngày được đọc và hạn nộp.

### 4.5 Email

| Loại | Gửi ai | Khi nào |
|---|---|---|
| invite | người được mời | có lời mời |
| invite_reminder | người được mời chưa trả lời | 2 ngày trước `draft_due` |
| answered | chủ bài | nhận lời, từ chối, rút lui |
| find_reviewers | chủ bài | dưới 2 người nhận lời hoặc đang chờ, từ 3 ngày trước mốc xin phản biện |
| draft_soon / draft_late | chủ bài | 2 ngày trước / sau `draft_due` mà chưa có bản thảo |
| draft_ready | phản biện | được cấp quyền một bản mới |
| review_soon | phản biện | 2 ngày trước hạn của người đó |
| review_late | phản biện **và** trưởng lab của bài | qua hạn |
| review_in | chủ bài | có review nộp |
| reply | bên còn lại của luồng (tác giả hoặc người review) | có phản hồi mới |
| dates_changed | người được mời hoặc đã nhận | đổi hạn |
| venue_changed | chủ bài | hạn của venue khác với bản chủ bài đã xem |
| submit_soon | chủ bài | 2 ngày trước hạn nộp |
| removed / closed | người bị gỡ / mọi phản biện | gỡ người, đóng bài |

- **Không trùng:** `dedup_key` duy nhất, gồm loại, đối tượng, **người nhận** và `schedule_rev`. Dời hạn rồi dời về vẫn nhắc đúng.
- **Không lỗi thời:** trước mỗi lần gửi, hỏi lại `plan(now, paper_id)`. Đã nộp, đã gỡ, đã đổi hạn thì không gửi. Không có job nào phải hủy.
- **SMTP hỏng:** lỗi kết nối không tính vào số lần thử, lượt sau gửi tiếp. Thư bị từ chối thì lùi dần, tối đa 8 lần rồi hiện ở trang admin.
- **Bảo đảm:** gửi ít nhất một lần. Nếu sập giữa lúc gửi và lúc ghi, có thể trùng đúng một thư.
- **Giờ:** thư theo ngày gửi sau 08:00.
- **Nội dung:** tiêu đề bài, ngày, link cần đăng nhập. Không abstract, không file, không token đăng nhập.
- **Thư đặt mật khẩu** đi đường riêng của Django. Phải ghi đè form mặc định, vì nó bỏ qua tài khoản chưa có mật khẩu (người được mời).
- `/health` báo lỗi nếu `tick` im quá 10 phút; cần một giám sát bên ngoài theo dõi.

### 4.6 Quyền truy cập và log

| Vai | Thấy gì |
|---|---|
| Chủ bài | Tất cả; là người duy nhất mời, gỡ, cấp quyền, đổi hạn, tải bản thảo, đóng bài |
| Đồng tác giả | Bản thảo, review đã nộp, log |
| Được mời, chưa trả lời | Tiêu đề, tác giả, abstract, lịch |
| Phản biện đã nhận | Bản thảo được cấp, review và highlight của chính mình |
| Viewer (ví dụ người hướng dẫn) | Bản thảo được cấp |
| Trưởng lab không tham gia bài | Tiêu đề, ngày, trạng thái review. **Không PDF, không nội dung review** |
| Admin | Lab, chủ đề, form, mail lỗi. Draft, review, highlight **không** đăng ký vào Django admin |
| Người khác | "Không tìm thấy" |

- Tác giả chỉ thấy review và highlight sau khi phản biện nộp (tên hiện theo lựa chọn ẩn danh). Phản biện không thấy review của nhau.
- Luồng phản hồi dưới một review chỉ người viết review đó và các tác giả thấy; đọc nó cũng ghi log.
- Markdown tắt HTML thô và chặn link `javascript:`; KaTeX chạy với `trust: false`.
- **Quyền theo từng bản:** khi tải bản mới, mọi người đang nhận được tick sẵn; tác giả bỏ tick người muốn loại. Hàm nhận danh sách *loại trừ*, nên ai nhận lời giữa chừng không bị sót.
- Ghi log: mở PDF, đọc nội dung review/highlight (có trích bản thảo), và mọi lần bị từ chối. Ghi log **trước** khi trả dữ liệu; ghi lỗi thì không trả.
- Role CSDL của app không có UPDATE/DELETE trên `access_log`; migration chạy bằng role khác (chủ bảng).
- PDF chỉ đi qua app, `Cache-Control: no-store`, tắt range loading: một lần mở là một dòng log.
- Upload: giới hạn 30 MB, kiểm tra chữ ký PDF, tên file ngẫu nhiên. PDF.js tắt chạy script, CSP chặt, mọi chữ của người dùng được escape.
- **Giới hạn phải nói với người dùng:** quản trị server vẫn đọc được đĩa; file đã tải về thì không thu hồi được; log chứng minh file đã được gửi, không chứng minh đã đọc.

#### Ẩn danh

- Người review chọn **lúc nộp**: "Show my name" hoặc "Stay anonymous". Không chọn sẵn mục nào, để không ai lộ tên vì quên. Trước khi nộp tác giả không thấy gì của họ nên không cần chọn sớm hơn.
- Sau khi nộp: được đổi từ ẩn danh sang hiện tên, không đổi ngược lại.
- Ẩn danh hiện là "Reviewer 7kQ2" (`participant.alias`), dùng cho thẻ review, highlight, phản hồi, console, email, Notifications và Activity. Tất cả lấy chữ qua `signature()`; không nơi nào khác ghép tên người review vào nội dung.
- Tác giả không thấy trạng thái nộp hay hạn của **từng người**, chỉ thấy tổng ("1 of 2 reviews submitted"). Tab People chỉ ghi invited, accepted, declined.
- Tab Access log của tác giả chỉ hiện lượt mở PDF và lượt bị từ chối. Lượt đọc luồng review vẫn được ghi, chỉ admin xem được, để giờ đọc không chỉ ra ai vừa phản hồi.
- Trang mời không hiện số dư của người khác và không xếp hạng theo số dư (thứ tự đổi sẽ lộ ai vừa nộp), và "tải" đếm mọi lời review chưa qua `reviews_due`, không phụ thuộc đã nộp hay chưa.
- **Giới hạn, hiện ngay cạnh ô chọn cho người review đọc:** tác giả biết họ đã mời ai. Với hai người review, nếu một người hiện tên thì người còn lại bị đoán ra. Lượt mở PDF cũng hiện tên. Review ẩn danh đã nộp thì chỉ người viết (và admin qua CSDL) biết tên, kể cả trưởng lab. Trưởng lab chỉ thấy tên người đang trễ hạn. Số phiên bản bản thảo trên review cũng có thể gợi ra người viết nếu có người bị loại khỏi bản mới.

### 4.7 Bôi đậm trên PDF

PDF.js vẽ trang kèm lớp chữ. Khi chọn chữ, lấy các hình chữ nhật của vùng chọn và đổi sang **tọa độ trang PDF** (không phụ thuộc zoom, xoay, màn hình). Server kiểm tra quyền, giới hạn số ô và độ dài. PDF gốc không bị sửa. Highlight gắn với đúng một phiên bản, không tự chuyển sang bản mới. PDF scan không có lớp chữ thì ghi nhận xét theo trang.

### 4.8 Deadline hội nghị và trang venue

**Hai cách đã cân nhắc**

| | Tự cào trang web từng hội nghị | **Nhập dữ liệu có cấu trúc (chọn)** |
|---|---|---|
| Phạm vi | Hội nghị nào cũng được, nếu viết được bộ đọc | Chỉ những gì nguồn có, cộng thêm tay |
| Bảo trì | Mỗi trang một kiểu, đổi giao diện là hỏng; dùng LLM thì có thể đọc sai ngày mà không báo | Một bộ nhập duy nhất |

**Nguồn đã kiểm tra ngày 28/12/2026**

| Nguồn | Kết quả | Dùng? |
|---|---|---|
| `github.com/ccfddl/ccf-deadlines` | MIT, commit cùng ngày, 401 hội nghị, 170 còn deadline, chỉ ngành CS | **Có** |
| `github.com/huggingface/ai-deadlines` | MIT, commit cuối 23/09/2026, chỉ 7 hội nghị còn deadline | Không |
| API OpenReview | Công khai; giới hạn đọc từ header: 180 lượt/phút cho venue, 20 lượt/phút cho form (một lượt đồng bộ mất khoảng 50 phút). 992 venue đang hoạt động. Venue còn mở trả về hạn, địa điểm, website và **định nghĩa form nộp**; venue đã hết hạn báo lỗi | **Có** |

**Phải biết:** `ccfddl` chỉ có hội nghị CS. OpenReview bổ sung workshop và track, nhưng chỉ những venue chạy trên đó. Tạp chí và ngành khác thì admin thêm tay, hoặc tác giả chọn "Other". **Chưa đọc điều khoản sử dụng API của OpenReview**; cần đọc trước khi bật nguồn này.

**Khi hai nguồn cùng có một hội nghị** (trùng tên viết tắt và năm, track chính): giữ bản OpenReview vì đó là hệ thống thực sự đóng cổng, ẩn bản `ccfddl`. Gọi OpenReview tối đa 1 lượt/giây và theo giới hạn trong header.

**Form nộp theo venue**

- Trường cố định: Title, Authors, Keywords, Abstract, PDF.
- Trường riêng (TL;DR, area, contribution type...) lấy từ OpenReview hoặc admin định nghĩa. **Đều không bắt buộc**, để không chặn việc xin review.
- Bỏ các trường thủ tục của hội nghị (email sharing, data release, license, readers, signatures) và các file phụ.
- Một bộ hiển thị và kiểm tra form dùng chung cho form nộp và form review.

**Quy tắc**

- Đổi múi giờ: `AoE` = UTC−12, `PT` = giờ Los Angeles, còn lại theo `UTC±n`. `deadline` = ngày nhỏ hơn giữa ngày in trên CFP và ngày của thời điểm đóng theo giờ Việt Nam. Trang venue hiện cả giờ gốc và giờ Việt Nam chính xác.
- Nhiều đợt nộp: mỗi đợt một dòng `venue`, nhận diện theo thứ tự trong dữ liệu nguồn. Nếu nguồn chèn thêm một đợt, có thể phát sinh một thông báo đổi hạn thừa.
- Ngày "TBD": bỏ qua đến khi có ngày.
- **Venue đổi hạn không tự dời lịch của bài.** Chủ bài được báo (khẩn nếu hạn kéo sớm), xác nhận thì mới chạy `change_deadline`. Dữ liệu bên thứ ba sai sẽ không làm xáo trộn lịch phản biện.
- Nguồn lỗi, không đọc được, hoặc số venue giảm bất thường: giữ dữ liệu cũ và báo admin. Không bao giờ xóa venue đã có bài.
- Dữ liệu nguồn là không tin cậy: `yaml.safe_load`, giới hạn kích thước, chỉ nhận link `http(s)`, đọc file nén trong bộ nhớ, không giải nén ra đĩa theo đường dẫn của nó.

**Trang venue** khác OpenReview ở một điểm: **không liệt kê bài của người khác**, vì bản thảo chưa công bố. Người dùng chỉ thấy bài của mình. Bố cục ở mục 5.4.

## 5. Giao diện kiểu OpenReview

Chỉ bắt chước bố cục và phong cách bằng CSS của mình. Mã `openreview-web` là AGPL-3.0 nên **không chép**; không dùng tên, logo hay câu khẩu hiệu của OpenReview. Cơ sở: 13 ảnh chụp màn hình do team cung cấp và SCSS công khai của họ.

### 5.1 Thông số đo từ ảnh

| Thành phần | Giá trị |
|---|---|
| Thanh trên (cao khoảng 52px) | `#8c1b13`; mục đang mở `#7d1803`; menu người dùng đang mở `#2c3a4a` |
| Dải khẩu hiệu dưới thanh trên (chỉ trang chủ, đăng nhập) | `#dddddd` |
| Nền trang | `#fffdfa` |
| Link, nút chính | `#3e6775`; mục được chọn `#3f6978` |
| Tiêu đề trang | `#2c3a4a`, đậm; tiêu đề mục trong hồ sơ và nhãn trường màu `#8c1b13` |
| Banner, footer | `#efece3`; dải dưới cùng `#2c3a4a` |
| Thẻ | dòng đã đọc `#f1f1f0`; thẻ Activity `#f5f3f0`; thẻ Task `#efefef` |
| Forum, form | thẻ review `#f7f6f4`; khung form `#efece3`; ô nhập `#fffaf4`, viền xanh; hàng bảng `#f9f9f9` |
| Nhãn loại ghi chú | hồng `#ffbbff` (dùng cho Review), tím `#bbbbff` (dùng cho Reply) |
| Cột nội dung | rộng 1140px, căn giữa |
| Góc | bo nhẹ 3–4px ở nút và khung |
| Font | nhìn giống Noto Sans (nhận bằng mắt); tự host, giấy phép OFL |

### 5.2 Khung chung

```text
████ VinReview   [ Search venues, papers, people…  🔍]   Notifications●  Activity  Tasks  Tên ▾ ████
                                                                     Tên ▾: Profile · Security settings ·
                                                                     Lab console (trưởng lab) · Admin · Logout
... nội dung 1140px ...
──── footer 4 cột link (nền cát) ──── dải xanh đậm ────
```

Không có mục Payments.

### 5.3 Trang

| URL | Trang | Theo ảnh |
|---|---|---|
| `/` | Hai cột "Your Active Consoles" và "Open for Submissions", rồi "All Venues" | Trang chủ |
| `/venues`, `/venues/series/<tên>` | Danh sách; các năm của một hội nghị | Trang chuỗi |
| `/venues/<id>` | Trang venue, form nộp mở tại chỗ | Form nộp |
| `/venues/<id>/authors`, `/reviewers` | Console theo venue và vai; venue "Other" cũng có | Author console |
| `/tasks` | Nhóm theo venue, gập được, "N pending tasks and M completed", nhãn hạn đỏ | Tasks |
| `/notifications` | Hộp thư trong app: danh sách mail đã gửi cho tôi, "Show message", "Mark all as read" | Notifications |
| `/activity` | Thẻ sự kiện: ai làm gì, ở bài nào, bao lâu trước | Activity |
| `/profile` | Chế độ xem và sửa; trái: tên, link cá nhân, lab, chủ đề; phải: bài của tôi trên VinReview | Profile |
| `/login`, `/signup` | Hai cột "Login" và "New User?" | Login |
| `/papers/new` | Cùng form nộp, cho venue "Other" | Form nộp |
| `/papers/<id>` | Forum: thông tin bài, Discussion, People, Access log | Forum |
| `/papers/<id>/invite` | Gợi ý và mời người | chưa có ảnh |
| `/drafts/<id>`, `/drafts/<id>/file` | PDF + highlight + form; byte PDF qua `gate` | chưa có ảnh |
| `/lab`, `/admin` | Trưởng lab, quản trị | |

Ô tìm kiếm chỉ trả về venue, người, và bài mà người tìm được phép thấy (tiêu đề).

**Khác OpenReview có chủ ý**

- Notifications chỉ báo "Sent / Failed / đã đọc". Không báo "Delivered, Viewed", vì muốn biết phải gắn pixel theo dõi.
- Activity chỉ ghi sự kiện ("Reviewer X submitted a review"), **không in nội dung review**, để nội dung bản thảo chỉ đi qua `gate` và log.
- Hồ sơ không kéo danh sách công bố từ bên ngoài; không có khối Advisors & Conflicts (pitch không yêu cầu).
- Không có khung News (chưa có nguồn nội dung).

### 5.4 Wireframe

Mọi trang con có dải xám "← Back to …" ngay dưới thanh trên.

Trang chủ:

```text
Your Active Consoles                 │ Open for Submissions
NAACL 2027 Authors                   │ AAMAS 2027 Demo Track
AAAI 2027 Reviewer                   │ ⏱ Due 28 Dec 2026, 18:59 Indochina Time
                                     │ ...                     Show all N venues
──────────────────────────────────────────────────────────────────────────────
All Venues
AAAI  AAMAS  ACL  ACM  ...           (bấm vào → trang chuỗi: AAAI 2027, AAAI 2026, …)
```

Trang venue và form nộp (form mở ngay trong trang):

```text
Full conference name
SHORT NAME 2027
🌐 City, Country   📅 May 03 2027   ↗ website   ✉ contact
┌──────────────────────────────────────────────────────────────────────────┐
│ Add: [ SHORT NAME: Submit for internal review ]   Deadline: … (VN time)  │
├──────────────────────────────────────────────────────────────────────────┤
│ Đây KHÔNG phải nộp cho hội nghị.                * trường bắt buộc        │
│ Title*      [__________________________________]                         │
│ Authors*    (chip tên ✕)  [tìm theo tên]  [Search]  hoặc thêm bằng email │
│ Keywords*   [gợi ý từ danh sách chủ đề, gõ mới được]                     │
│ Abstract*   [Write | Preview]  Markdown + TeX                            │
│ PDF         [Choose PDF]   (có thể tải sau, trước mốc bản thảo)          │
│ … trường riêng của venue (TL;DR, track, area…), đều không bắt buộc       │
│ 👁 Visible only to: [Authors] [Reviewers you invite]                     │
│ Schedule: draft 14/03 · reviews 21/03 · submit 28/03                     │
│ [Submit]  [Cancel]                                                       │
└──────────────────────────────────────────────────────────────────────────┘
[ Recent Activity ]
```

Console tác giả theo venue (console reviewer cùng bố cục):

```text
[ Your Submissions ] [ Author Tasks ]
# │ Submission Summary        │ Reviews                        │ Next step
12│ Paper title               │ 2 of 2 reviews submitted       │ Revise
  │ ⤓ Download PDF            │ Reviewer 7kQ2: Rating 4, Conf 4│ Due 28/03
  │ Author One, Author Two    │ Read review                    │
  │ [In review] Show details  │ Average Rating: 3.5            │
```

Điểm trung bình chỉ hiện khi form review có trường điểm. Không có cột Decision (pitch không có quyết định accept/reject).

Trang bài (forum):

```text
← Back to Author Console
Paper title                                                            [PDF]
Author One, Author Two
📅 Submitted 01/03, Last Modified 08/03  📁 Venue  👁 Authors, Reviewers  ⧉ Revisions   [Edit ▾]
● Registered ─ ● Draft 08/03 ─ ◉ Reviews 15/03 ─ ○ Submit 22/03
TL;DR: …     Keywords: …     Abstract: …     (các trường của venue)
[ Discussion ] [ People ] [ Access log ]
┌ Filter by type ▾ │ Filter by author ▾ │ Search… │ Sort ▾ │ − = ≡      3 / 3 shown ┐
┌ Official Review by Reviewer 7kQ2 ────────────────────────────────────────┐
│ [Review] by Reviewer 7kQ2 · 14/03 · draft v2 · 👁 Authors, Reviewer      │
│ Summary: …        Rating: 4        Confidence: 4                         │
│   ▸ p.4 "quoted text…"  → comment                           [open p.4]   │
│                                                        Add: [ Reply ]    │
│   ┌ Response by Authors ───────────────────────────────────────────────┐ │
│   │ [Reply] by Authors · 16/03                             [ Reply ]   │ │
│   └────────────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────┘
```

Menu **Edit**: tải bản mới, đổi hạn, mời người, đóng bài.

Trang review (chưa có ảnh, là đề xuất):

```text
Paper title · draft v2 · due 15/03
┌ PDF (zoom, chuyển trang) ────────────┬ [Form] [Comments (6)] ─────────────┐
│ ...we assume ▓the graph is▓ ...      │ Summary*     [Write | Preview]     │
│            ┌ Comment ─────┐          │ Rating*      (1) (2) (3) (4) (5)   │
│            └──────────────┘          │ Sign as*  ( ) Show my name         │
│                                      │           ( ) Stay anonymous       │
│                                      │ [Save draft]  [Submit review]      │
└──────────────────────────────────────┴────────────────────────────────────┘
```

Dưới 992px hai cột xếp chồng. Ngôn ngữ giao diện: tiếng Anh.

## 6. Lộ trình

PL = product lead, AR = architect, BE = backend lead, TL = test lead, DO = DevOps & AI lead. Đội không có frontend lead: đề xuất AR làm trình xem PDF, BE làm template, PL duyệt giao diện. Chưa có ước lượng thời gian vì chưa biết lịch và quỹ giờ.

| Giai đoạn | Việc theo vai | Xong khi |
|---|---|---|
| **0. Nền** | PL: trả lời mục 8, gom 3 form venue thật. AR: chốt chữ ký module, thử highlight PDF.js trên 10 bài công khai. BE: khung Django, đăng nhập, khung trang và CSS theo mục 5.1–5.2. TL: CI. DO: Compose, TLS, staging, tài khoản SMTP, `CLAUDE.md`/`AGENTS.md` | Đăng nhập được trên staging; thư thử đến hộp thư thật; highlight giữ đúng chỗ sau khi đổi zoom |
| **1. Đăng ký, lịch, cổng quyền** | AR: `schedule`, `gate`. BE: lab, bài, đồng tác giả, admin. TL: test bảng ngày. DO: sao lưu | Ví dụ 21/14/7 ra đúng; test đăng ký muộn và dời hạn; người lạ nhận "không tìm thấy" và có dòng log |
| **1b. Venue** | DO: `sync_venues` hằng ngày từ hai nguồn, cảnh báo khi lỗi. AR: `parse_*`, đổi múi giờ, bộ form dùng chung. BE: trang venue, form nộp, admin thêm/khóa. PL: chọn lĩnh vực hiển thị. TL: dữ liệu mẫu | Test đổi giờ AoE, PT, UTC+n; nguồn hỏng thì dữ liệu cũ còn nguyên; dòng đã khóa không bị ghi đè; nộp từ trang venue tạo bài có đúng hạn; form của hai venue khác nhau hiện đúng trường |
| **2. Mời và email** | BE: participant, `suggest` cơ bản. AR: `obligations`, `plan`, `tick`. DO: dịch vụ tick, SPF/DKIM, giám sát. TL: SMTP giả | Đồng hồ giả chạy từ ngày −21 đến 0 cho đúng danh sách thư; chạy tick hai lần không thêm thư; tắt SMTP rồi bật lại, mỗi thư đến một lần; không mời được đồng tác giả |
| **3. Bản thảo và log** | AR: upload, PDF route, quyền theo bản, trình xem. BE: trang People, Access log. TL: ma trận vai × trang × hành động | Ma trận đạt, test fail khi có URL mới chưa khai báo; mở PDF thêm đúng một dòng log; ép lỗi ghi log thì không byte nào được trả; role app không xóa được log |
| **4. Review** | AR: highlight. BE: form review theo venue, nộp review, forum và phản hồi. TL: test trình duyệt | Highlight ở 100% vẫn đúng chữ ở 200% trên trình duyệt khác; tác giả không thấy gì trước khi nộp; script trong comment và link `javascript:` không chạy; công thức TeX hiện đúng; người review khác không thấy luồng phản hồi; với review ẩn danh, không trang, email hay Activity nào của tác giả chứa tên người viết |
| **5. Hoàn thiện** | BE: Tasks, console theo venue, thanh lọc ở forum, trang chuỗi, Notifications, Activity, Profile, tìm kiếm, trang lab, số dư. PL: câu chữ email và giao diện | Người ít tải hơn xếp trước khi trùng chủ đề như nhau; tìm kiếm và Activity không lộ bài người khác; trưởng lab thấy review trễ mà không mở được PDF |
| **6. Pilot** | PL: một lab, một hạn thật. DO: diễn tập phục hồi. TL: rà soát bảo mật | Một bài đi trọn: đăng ký → 2 review → sửa → đóng; khôi phục bản sao lưu trên máy sạch còn đủ PDF và log |

Bản thảo thật không được đưa vào hệ thống trước khi giai đoạn 3 đạt. Claude Code và Codex không bao giờ được cấp bản thảo, dump hay log thật.

## 7. Rủi ro

| Rủi ro | Giảm thiểu |
|---|---|
| Lộ bản thảo qua URL mới quên kiểm tra | Chỉ `gate` trả nội dung; test ma trận; CI cấm module khác đọc thư mục PDF |
| Thư vào spam, sản phẩm hỏng âm thầm | Thử hộp thư thật từ giai đoạn 0; trang Tasks vẫn dùng được không cần mail |
| Ít thành viên, gợi ý yếu | Mời bằng email; bắt buộc chọn chủ đề khi vào lần đầu |
| Highlight khó hơn dự kiến | Thử ngay giai đoạn 0; phương án lùi là nhận xét theo trang |
| Không ai duy trì form venue | Chỉ định người phụ trách; có form chung dự phòng |
| Mất server | Sao lưu mã hóa mỗi đêm ra máy khác, có diễn tập phục hồi |
| Dữ liệu deadline sai hoặc nguồn ngừng cập nhật | Luôn hiện link chính thức; chủ bài xác nhận đổi hạn; admin sửa và khóa; cảnh báo khi quá 7 ngày không đồng bộ được |
| Tác giả tưởng đã nộp cho hội nghị | Nút và email ghi rõ "internal review" |
| Ẩn danh bị lộ qua một chỗ quên che | Một hàm `signature()`; test quét mọi trang và email của tác giả để tìm tên |
| API OpenReview đổi hoặc điều khoản không cho dùng | Đọc điều khoản trước; `ccfddl`, thêm tay và form chung vẫn chạy |

## 8. Câu hỏi cần bạn quyết (kèm mặc định tôi sẽ dùng)

| # | Câu hỏi | Mặc định | Cần trước |
|---|---|---|---|
| Q1 | ~~Có tên hay ẩn danh?~~ | **Đã chốt 28/12/2026:** người review tự chọn (mục 4.6) | |
| Q2 | Đăng nhập bằng gì? Có xin được SSO của trường không? Domain nào? | Email + mật khẩu, giới hạn domain theo cấu hình | Giai đoạn 0 |
| Q3 | Đặt server ở đâu? Ai cho phép lưu bản thảo chưa công bố? SMTP nào? | Một VM do trường/đội quản lý | Giai đoạn 0 |
| Q4 | Đội quen Python không? | Python/Django | Giai đoạn 0 |
| Q5 | Quyền đọc theo từng bản hay theo cả bài? | Theo từng bản | Giai đoạn 3 |
| Q6 | "Cho 2 nhận 2" bắt buộc hay chỉ hiển thị? | Chỉ hiển thị cho chính người đó, không chặn | Giai đoạn 2 |
| Q7 | "Không đồng tác giả": của bài này, hay mọi bài từng viết chung? | Chỉ bài này | Giai đoạn 2 |
| Q8 | Trưởng lab có được mở bản thảo và đọc review không? | Không, trừ khi được tác giả thêm | Giai đoạn 3 |
| Q9 | Đóng bài thì phản biện mất quyền đọc? Giữ PDF bao lâu? | Mất quyền; không tự xóa file | Giai đoạn 3 |
| Q10 | Người review có được sửa review sau khi nộp không? | Không; trao đổi tiếp bằng phản hồi | Giai đoạn 4 |
| Q11 | Ngoài CS, cần venue ngành nào? | Admin thêm tay | Giai đoạn 1b |
| Q12 | Venue đổi hạn thì tự dời lịch hay chờ chủ bài xác nhận? | Chờ xác nhận | Giai đoạn 1b |

## Phụ lục: cách kế hoạch này được tạo

Ba agent thiết kế độc lập, một agent chấm chéo. Ghế Fable không chạy được (cần usage credits) nên thay bằng model mặc định. Mọi agent đều là Claude, nên không có giám khảo khác hãng. Cả ba cùng chọn Django và "lưu sự kiện, tính mọi thứ".

- **Nền:** bản 1 (điểm cao nhất, 26/30; một hàm `obligations()` cho cả Tasks và mail).
- **Ghép thêm:** dịch hai mốc khi dời hạn và nhắc người chưa trả lời lời mời (bản 2); cổng chỉ trả nội dung đã lọc, hạn riêng từng phản biện, quyền theo từng bản (bản 3).
- **Lỗi của bản nền đã sửa:** dời hạn làm co lịch; người thay thế bị trễ ngay; đồng tác giả có quyền quản lý; người được mời không kích hoạt được tài khoản; cổng quyền đến sau các trang cần nó; mail bị bỏ sau một ngày SMTP hỏng.
- **Đã loại:** workflow có trạng thái + hàng đợi, SPA React + API, Celery/Redis, SQLite (không khóa được log ở mức role), ghép cặp bằng AI, fork OpenReview.
