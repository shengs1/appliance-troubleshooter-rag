# Trợ Lý Sự Cố Thiết Bị Điện Gia Dụng (appliance-troubleshooter-rag)

Hệ thống RAG Chatbot hỗ trợ tra cứu và hướng dẫn chẩn đoán, xử lý sự cố thiết bị điện tử gia dụng (điều hòa, tủ lạnh, máy giặt, máy sấy, lò vi sóng, bếp từ, TV...) cho 3 hãng phổ biến: **Samsung**, **LG** và **Panasonic**.

Ứng dụng kết hợp kỹ thuật **Hybrid RAG** (tìm kiếm ngữ nghĩa Vector qua **ChromaDB** kết hợp truy vấn tri thức đồ thị có cấu trúc qua **Neo4j**), mô hình ngôn ngữ lớn cục bộ (**Local LLM Ollama & Qwen2.5:7B**), giao diện hội thoại **Chainlit** hiện đại, hệ thống xác thực bảo mật **Argon2id**, dịch vụ gửi email khôi phục mật khẩu tin cậy qua **Brevo SMTP**, cơ chế mã hóa dữ liệu tại chỗ (**Encryption at Rest với AES Fernet**) trong SQLite và trang Quản trị viên (Admin Dashboard) chuyên dụng.

---

## Mục lục

1. [Kiến trúc hệ thống](#kiến-trúc-hệ-thống)
2. [Công nghệ sử dụng](#công-nghệ-sử-dụng)
3. [Các tính năng nổi bật](#các-tính-năng-nổi-bật)
4. [Hướng dẫn quản lý và kiểm tra dữ liệu lưu trữ (Database Guide)](#hướng-dẫn-quản-lý-và-kiểm-tra-dữ-liệu-lưu-trữ-database-guide)
   - [1. Kiểm tra tổng quan hệ thống qua CLI Tool (`scripts/view_data.py`)](#1-kiểm-tra-tổng-quan-hệ-thống-qua-cli-tool-scriptsview_datapy)
   - [2. Quản lý cấu hình SMTP mã hóa & Mã số xóa khẩn cấp (`scripts/setup_smtp.py`)](#2-quản-lý-cấu-hình-smtp-mã-hóa--mã-số-xóa-khẩn-cấp-scriptssetup_smtppy)
   - [3. Quản lý CSDL quan hệ SQLite (`data/chat_history.db`)](#3-quản-lý-csdl-quan-hệ-sqlite-datachat_historydb)
   - [4. Kiểm tra CSDL vector ChromaDB (`./chroma_data`)](#4-kiểm-tra-csdl-vector-chromadb-chroma_data)
   - [5. Truy vấn CSDL đồ thị Neo4j qua Neo4j Browser (`http://localhost:7474`)](#5-truy-vấn-csdl-đồ-thị-neo4j-qua-neo4j-browser-httplocalhost7474)
5. [Cài đặt và Khởi động hệ thống](#cài-đặt-và-khởi-động-hệ-thống)
6. [Tài khoản Quản trị viên (Admin)](#tài-khoản-quản-trị-viên-admin)
7. [Kiểm thử tự động (Testing)](#kiểm-thử-tự-động-testing)
8. [Cấu trúc thư mục dự án](#cấu-trúc-thư-mục-dự-án)
9. [Mục tiêu dự án](#mục-tiêu-dự-án)

---

## Kiến trúc hệ thống

Hệ thống được thiết kế theo mô hình phân tầng rõ ràng, đảm bảo tính giải thích cao (explainability), tính module hóa và dễ dàng bảo trì:

```mermaid
flowchart TD
    User([Người dùng / Kỹ thuật viên]) -->|Giao diện Chat :8001| ChainlitUI[Chainlit UI - Cổng 8001]
    User -->|Trang tĩnh Auth :8001| StaticPages["/public/register.html\n/public/forgot-password.html\n/public/reset-password.html"]
    User -->|Bảng điều khiển Admin :8001| AdminDashboard["/public/admin.html\n(Token Bridge an toàn)"]

    ChainlitUI -->|Xác thực mật khẩu| AuthCore["Tầng Xác thực & Phân quyền\n(Argon2id Hasher + Sessions)"]
    ChainlitUI -->|Lưu trữ hội thoại| SQLiteDataLayer["Chainlit SQLiteDataLayer"]
    AdminDashboard -->|REST API :8000| FastApiBackend["FastAPI Backend - Cổng 8000"]
    
    AuthCore -->|Quên mật khẩu| EmailService["Email Service\n(email_service.py)"]
    EmailService -->|Gửi thư TLS :587| BrevoSMTP["Brevo SMTP Relay\n(smtp-relay.brevo.com:587)"]
    BrevoSMTP --> UserMail([Hộp thư người dùng])

    AdminCLI["CLI Quản trị SMTP\n(scripts/setup_smtp.py)\nMã hóa AES Fernet + PIN bảo vệ"] -->|Mã hóa AES Fernet| SqliteDB
    EmailService -->|Đọc cấu hình đã mã hóa| SqliteDB
    
    AuthCore --> SqliteDB[("SQLite Database\ndata/chat_history.db\n(users, sessions, reset_tokens,\naudit_logs, system_settings)")]
    SQLiteDataLayer --> SqliteDB
    FastApiBackend --> SqliteDB

    ChainlitUI -->|Truy vấn RAG| VietnameseModule["Bộ chuẩn hóa tiếng Việt\n(vietnamese.py: bỏ dấu, alias, tách lỗi)"]
    VietnameseModule --> ScopeGuard["Bộ lọc phạm vi (scope.py)"]
    ScopeGuard --> HybridEngine["Truy vấn kết hợp (retrieval.py)"]

    HybridEngine -->|Tìm kiếm ngữ nghĩa| ChromaDB[("ChromaDB Vector Store\n(1.090 chunks BGE-M3)")]
    HybridEngine -->|Truy vấn quan hệ mã lỗi| Neo4j[("Neo4j Graph Database\n(3.188 nodes, 4.391 rels)")]

    ChromaDB --> ContextBuilder["Tạo ngữ cảnh (build_context)"]
    Neo4j --> ContextBuilder
    ContextBuilder --> LocalLLM["Ollama Local LLM\n(qwen2.5:7b)"]
    LocalLLM --> Validator["Bộ kiểm tra câu trả lời (answer_validator.py)"]
    Validator -->|Streaming Token| ChainlitUI
```

---

## Công nghệ sử dụng

| Công nghệ | Vai trò trong hệ thống |
| :--- | :--- |
| **Python 3.12** | Ngôn ngữ lập trình cốt lõi của toàn bộ ứng dụng (yêu cầu `>=3.12,<3.13` theo `pyproject.toml`). |
| **Chainlit** | Nền tảng giao diện người dùng duy nhất (port 8001), hỗ trợ streaming câu trả lời, prompt starters, chat history sidebar và xác thực người dùng. |
| **FastAPI** | Backend API phục vụ các endpoint RESTful (port 8000), quản lý phiên, xác thực và các API dành cho Quản trị viên (Admin). |
| **SQLite** | Cơ sở dữ liệu quan hệ cục bộ (`data/chat_history.db`) lưu trữ tài khoản, phân quyền, token đặt lại mật khẩu, cấu hình hệ thống mã hóa và lịch sử hội thoại bền vững. |
| **Argon2id (`argon2-cffi`)** | Thuật toán băm mật khẩu an toàn theo tiêu chuẩn OWASP (m=65536, t=3, p=4), tự động nâng cấp mật khẩu cũ (rehash). |
| **Brevo SMTP Relay** | Máy chủ chuyển tiếp thư điện tử tin cậy (TLS port 587) gửi email đặt lại mật khẩu qua STARTTLS. Khả năng vào hộp thư đến phụ thuộc cấu hình của bên gửi và bên nhận. |
| **AES Fernet (`cryptography`)** | Thuật toán mã hóa đối xứng AES-128-CBC kết hợp HMAC-SHA256, bảo mật cấu hình nhạy cảm (SMTP Key, tài khoản email) trong CSDL SQLite. |
| **ChromaDB** | Vector Database lưu trữ 1.090 vector nhúng tài liệu kỹ thuật từ dataset thực tế. |
| **BAAI/bge-m3** | Mô hình embedding đa ngôn ngữ hỗ trợ xuất sắc tiếng Việt (chạy qua `sentence-transformers`). |
| **Neo4j** | Graph Database lưu trữ mạng lưới quan hệ có cấu trúc giữa Hãng $\rightarrow$ Thiết bị $\rightarrow$ Sự cố $\rightarrow$ Mã lỗi $\rightarrow$ Giải pháp. |
| **Ollama (Qwen2.5:7B)** | Mô hình ngôn ngữ lớn chạy cục bộ trên máy tính. Mã Python gọi API Ollama trực tiếp. |
| **uv & pytest** | Công cụ quản lý môi trường ảo siêu tốc và bộ kiểm thử đơn vị và tích hợp. |

---

## Các tính năng nổi bật

### 1. Giao diện người dùng Chainlit & Nhận diện thương hiệu DHV
- Giao diện trực quan, hiện đại, hỗ trợ chuyển đổi linh hoạt chế độ Sáng/Tối (Light/Dark theme).
- Nhận diện thương hiệu chính thức với logo DHV và tên hệ thống: **`Trợ Lý Sự Cố Thiết Bị Điện Gia Dụng`**.
- Tích hợp các câu hỏi mẫu gợi ý ban đầu (Prompt Starters) giúp người dùng nhanh chóng làm quen và tra cứu sự cố thường gặp.
- Hộp thoại nhập liệu (Composer) hỗ trợ tiếng Việt tự nhiên và tối ưu trải nghiệm tương tác với hệ thống.
- Lịch sử hỗ trợ tìm theo tiêu đề, mở trang tiếp theo, đổi tên và xóa. Đánh giá câu trả lời được lưu trong SQLite và hiển thị khi mở lại hội thoại.

### 2. Xác thực tài khoản, Bảo mật CSDL & Khôi phục mật khẩu qua Email (Brevo SMTP)
- Hỗ trợ **Đăng ký**, **Đăng nhập** linh hoạt bằng cả `username` hoặc `email`.
- Mật khẩu được băm bảo mật bằng thuật toán hiện đại **Argon2id**.
- **Tích hợp Brevo SMTP gửi email thực tế**:
  - Tự động gửi email thông báo đặt lại mật khẩu với giao diện HTML thương hiệu chuyên nghiệp.
  - Hỗ trợ kết nối chuẩn TLS qua cổng 587 của Brevo Relay, giúp email không bị chặn hoặc đưa vào thư mục rác (Spam).
- **Mã hóa dữ liệu tại chỗ (Encryption at Rest với AES Fernet)**:
  - Cấu hình SMTP (bao gồm API Key và tài khoản) được mã hóa đối xứng an toàn trước khi lưu vào bảng `system_settings` trong SQLite.
  - Dữ liệu cấu hình được mã hóa bằng khóa riêng. Giữ khóa tách khỏi file SQLite.
- **Bảo vệ bằng mã PIN & Cơ chế Mã số xóa khẩn cấp (Master Wipe Code)**:
  - **Mã PIN quản trị**: Bắt buộc nhập đúng mã PIN bảo vệ để truy cập menu điều chỉnh hoặc xem cấu hình SMTP (khóa bí mật luôn được ẩn `••••••••`).
  - **Mã xóa khẩn cấp** chỉ có hiệu lực sau khi được cấu hình. Khi chạy tương tác, script yêu cầu xác nhận trước khi xóa.
- **Quy trình đặt lại mật khẩu an toàn**:
  - Gửi liên kết dạng: `http://localhost:8001/public/reset-password.html#token=<token>`.
  - **Bảo mật phân đoạn (#hash)**: Token đặt trong URL fragment để trình duyệt không gửi fragment lên máy chủ web hoặc qua header `Referer`.
  - Frontend tự động xóa token khỏi thanh địa chỉ bằng `window.history.replaceState` ngay khi nạp trang.
  - **Bảo vệ chống spam**: Giới hạn khoảng cách tối thiểu 15 giây (Cooldown) và tối đa 3 yêu cầu/15 phút cho mỗi địa chỉ email.
  - **Bảo vệ mật khẩu cũ**: Khi người dùng yêu cầu reset hoặc gửi token sai/hết hạn, mật khẩu cũ trong CSDL **không bao giờ bị thay đổi hay bị hỏng**.

### 3. Bảng điều khiển Quản trị viên (Dedicated Admin Dashboard)
- **Nút Quản trị** trên Chainlit hiển thị cho Admin và Super Admin. Trang `/public/admin.html` lấy phiên quản trị qua `/admin/bridge-token`.
- Khi gõ lệnh `/admin` trong chat: Chatbot chỉ đưa ra chỉ dẫn ngắn gọn hướng dẫn dùng nút trên Header, không in bảng dữ liệu rườm rà làm rác cuộc trò chuyện.
- **Tính năng quản trị đầy đủ**:
  - Xem thống kê: Tổng số người dùng, số tài khoản hoạt động, số tài khoản bị khóa.
  - Tìm kiếm và phân trang danh sách tài khoản theo username / email.
  - Khóa hoặc mở khóa đăng nhập. Khi khóa, người thao tác phải nhập lý do và hệ thống thu hồi các phiên của tài khoản đó.
  - Xóa mềm. Tài khoản mất quyền đăng nhập và được ẩn khỏi danh sách mặc định. Hội thoại và nhật ký được giữ trong SQLite.
  - Super Admin có thể nâng User lên Admin hoặc hạ Admin xuống User. Đổi vai trò và xóa yêu cầu mật khẩu hiện tại của người đang thao tác. Cả hai đều thu hồi phiên của tài khoản đích.
  - Kích hoạt gửi email đặt lại mật khẩu cho người dùng.
  - Tra cứu nhật ký kiểm toán quản trị (Admin Audit Logs).
  - Nút **Đăng xuất an toàn**: Thu hồi phiên backend FastAPI, xóa `sessionStorage` và xóa session cookie Chainlit.

### 4. Xử lý tiếng Việt đa biến thể & Hybrid Retrieval
- **Hỗ trợ gõ tiếng Việt tự do**: Có dấu, không dấu, viết hoa, viết thường, hoặc sai lỗi dấu (`dieu hoa pana bao loi f16`, `tu lanh lg khong lanh`).
- **Từ điển Alias thông minh**: Tự động nhận diện `pana` $\rightarrow$ Panasonic, `máy lạnh` $\rightarrow$ điều hòa, `lò vi ba` $\rightarrow$ lò vi sóng, `máy giặt kêu cạch cạch lúc vắt`...
- **Chuẩn hóa khoảng trắng mã lỗi**: Tự động sửa `F 16` $\rightarrow$ `F16`, `U 04` $\rightarrow$ `U04`, `H 97` $\rightarrow$ `H97`.
- **Loại trừ ảo giác (Answer Validator)**: Kiểm chứng câu trả lời của mô hình với tài liệu gốc, không tự bịa mã lỗi hoặc giải pháp sai lệch.

---

## Hướng dẫn quản lý và kiểm tra dữ liệu lưu trữ (Database Guide)

Hệ thống tích hợp 3 cơ sở dữ liệu chuyên biệt phục vụ các mục tiêu khác nhau (Quan hệ, Vector và Đồ thị tri thức). Dưới đây là các phương pháp kiểm tra và truy xuất dữ liệu của từng thành phần:

### 1. Kiểm tra tổng quan hệ thống qua CLI Tool (`scripts/view_data.py`)

Hệ thống cung cấp script công cụ tổng hợp giúp kiểm tra nhanh trạng thái kết nối và số liệu thống kê của cả 3 cơ sở dữ liệu:

```powershell
uv run python scripts/view_data.py
```

Lệnh này sẽ tự động kiểm tra và in tóm tắt trực quan:
- Danh sách các bảng và số lượng bản ghi trong **SQLite**.
- Danh sách 5 người dùng đăng ký mới nhất (kèm vai trò `admin`/`user`).
- Danh sách 3 cuộc trò chuyện và nội dung câu hỏi - đáp gần nhất.
- Trạng thái kết nối và số lượng vector chunks trong **ChromaDB**.
- Số lượng Nodes và Relationships trong **Neo4j** (nếu server đang bật).

Bạn cũng có thể xem riêng từng cơ sở dữ liệu:
```powershell
uv run python scripts/view_data.py --sqlite    # Xem riêng SQLite
uv run python scripts/view_data.py --chroma    # Xem riêng ChromaDB
uv run python scripts/view_data.py --neo4j     # Xem riêng Neo4j
```

---

### 2. Quản lý cấu hình SMTP mã hóa & Mã số xóa khẩn cấp (`scripts/setup_smtp.py`)

Công cụ CLI tương tác chuyên dụng giúp quản trị viên cấu hình Brevo SMTP an toàn:

#### a. Khởi chạy ở chế độ tương tác:
```powershell
uv run python scripts/setup_smtp.py
```
- **Nếu CSDL chưa có cấu hình (hoặc vừa bị xóa sạch)**: Hệ thống tự động vào chế độ thiết lập mới, cho phép nhập Host, Port, Username, SMTP Key mà **không yêu cầu mật khẩu cũ**. Cuối cùng, hệ thống yêu cầu thiết lập mã PIN bảo vệ mới.
- **Nếu CSDL đã có cấu hình**: Hệ thống yêu cầu nhập mã PIN bảo vệ hoặc Mã số xóa khẩn cấp (Wipe Code).

#### b. Các lệnh tiện ích dòng lệnh (CLI flags):
```powershell
# 1. Xem trạng thái cấu hình hiện tại (ẩn ký tự nhạy cảm)
uv run python scripts/setup_smtp.py --pin <ma_pin_cua_ban>

# 2. Kiểm tra bắt tay xác thực với máy chủ Brevo
uv run python scripts/setup_smtp.py --pin <ma_pin_cua_ban> --test

# 3. Đổi mã PIN bảo vệ mới
uv run python scripts/setup_smtp.py --pin <ma_pin_cu> --set-pin <ma_pin_moi>

# 4. Tự động xóa sạch cấu hình SMTP bằng Mã số xóa khẩn cấp (Wipe Code)
uv run python scripts/setup_smtp.py --wipe-code <ma_wipe_code> --purge
```

---

### 3. Quản lý CSDL quan hệ SQLite (`data/chat_history.db`)

File database nằm tại đường dẫn: `data/chat_history.db`.

#### Phương pháp 1: Dùng phần mềm giao diện trực quan (Khuyên dùng)
1. Tải và cài đặt phần mềm miễn phí [DB Browser for SQLite](https://sqlitebrowser.org/) (hoặc extension **SQLite Viewer** trên VS Code).
2. Mở file `data/chat_history.db`.
3. Nhấp vào tab **Browse Data** (Duyệt dữ liệu) để xem nội dung các bảng:
   - `users`: Tài khoản, email, mật khẩu đã băm, vai trò (`super_admin`, `admin`, `user`) và trạng thái đăng nhập (`active`, `locked`). `deleted_at` ghi thời điểm xóa mềm, `auth_version` dùng để thu hồi phiên Chainlit.
   - `conversations`: Danh sách các cuộc trò chuyện đã tạo trên Chainlit kèm tiêu đề.
   - `messages`: Toàn bộ các tin nhắn trao đổi giữa người dùng (`role = 'user'`) và trợ lý (`role = 'assistant'`).
   - `message_feedback`: Đánh giá hữu ích hoặc chưa hữu ích gắn với tin nhắn của trợ lý. Xóa tin nhắn sẽ xóa đánh giá tương ứng.
   - `sessions`: Danh sách các phiên đăng nhập đang hoạt động.
   - `password_reset_tokens`: Lịch sử các mã token đặt lại mật khẩu đã cấp.
   - `password_reset_rate_limits`: Lịch sử thời gian gửi yêu cầu để kiểm soát giới hạn tần suất gửi email.
   - `admin_audit_logs`: Nhật ký có người thao tác, tài khoản đích, hành động, lý do nếu có, IP và thời gian UTC. API trả ID dưới tên `actor_id` và `target_id`.
   - `system_settings`: Cấu hình hệ thống được mã hóa. Cột `value` của khóa `smtp_config` chứa ciphertext đã mã hóa bằng AES Fernet, cần khóa mã hóa tương thích để giải mã.

#### Phương pháp 2: Xem nhanh bằng Python CLI
```powershell
# Xem 5 user đầu tiên trong bảng users:
uv run python -c "import sqlite3; c=sqlite3.connect('data/chat_history.db'); [print(r) for r in c.execute('SELECT username, email, role, status FROM users LIMIT 5;').fetchall()]"

# Xem 5 tin nhắn gần nhất:
uv run python -c "import sqlite3; c=sqlite3.connect('data/chat_history.db'); [print(r) for r in c.execute('SELECT role, content FROM messages ORDER BY id DESC LIMIT 5;').fetchall()]"

# Xem dữ liệu cấu hình đã mã hóa trong bảng system_settings:
uv run python -c "import sqlite3; c=sqlite3.connect('data/chat_history.db'); [print(r) for r in c.execute('SELECT key, value, updated_at FROM system_settings;').fetchall()]"
```

---

### 4. Kiểm tra CSDL vector ChromaDB (`./chroma_data`)

ChromaDB lưu trữ vector nhúng của 1.090 tài liệu kỹ thuật trong thư mục `./chroma_data/`.

Dữ liệu vector được lưu dưới dạng file nhị phân của Chroma. Bạn có thể kiểm tra dữ liệu bằng lệnh:

```powershell
uv run python -c "from rag_chatbot.chroma_db import get_chroma_client; col = get_chroma_client().get_collection('electronics_troubleshooting'); print('Tổng số chunks:', col.count()); print('Tài liệu đầu tiên:', col.peek(1))"
```

Kết quả sẽ hiển thị:
- Tên collection: `electronics_troubleshooting`.
- Tổng số chunks: `1090`.
- Metadata đi kèm: `question_id`, `brand`, `device`, `error_code`, `source_url`.
- Nội dung văn bản của document chunk được trích xuất từ dataset Excel.

---

### 5. Truy vấn CSDL đồ thị Neo4j qua Neo4j Browser (`http://localhost:7474`)

Neo4j cung cấp giao diện đồ thị trực quan mạnh mẽ qua trình duyệt web:

1. Khởi động Neo4j Desktop hoặc Neo4j Service trên máy tính của bạn.
2. Mở trình duyệt web truy cập: [http://localhost:7474](http://localhost:7474).
3. Đăng nhập với thông tin cấu hình trong file `.env`:
   - **Connect URL**: `bolt://localhost:7687`
   - **Username**: `neo4j`
   - **Password**: Mật khẩu bạn đã thiết lập (mặc định trong mẫu: `password123`).
4. Gõ các câu lệnh Cypher vào thanh lệnh ở đầu trang và nhấn nút **Run** (Ctrl + Enter):

```cypher
// 1. Xem 25 node và mối quan hệ mẫu bất kỳ trên đồ thị
MATCH (n) RETURN n LIMIT 25;

// 2. Xem toàn bộ các Hãng và Thiết bị mà hệ thống hỗ trợ
MATCH (b:Brand)-[r:HAS_DEVICE]->(d:Device)
RETURN b, r, d;

// 3. Tra cứu trực quan toàn bộ cây quan hệ của mã lỗi 'CF' trên máy điều hòa Samsung (ví dụ Q0358)
MATCH (b:Brand {name: 'Samsung'})-[:HAS_DEVICE]->(d:Device {name: 'Điều hòa'})-[:HAS_ISSUE]->(i:Issue)-[:HAS_ERROR_CODE]->(e:ErrorCode {code: 'CF'})
OPTIONAL MATCH (q:Question)-[:ABOUT]->(i)
OPTIONAL MATCH (q)-[:ANSWERED_BY]->(a:Answer)
RETURN b, d, i, e, q, a;
```

---

## Cài đặt và Khởi động hệ thống

### 1. Chuẩn bị môi trường
- Hệ điều hành: Windows, macOS hoặc Linux.
- Đã cài đặt **Python 3.12** (khai báo hỗ trợ `>=3.12,<3.13` theo `pyproject.toml`) và công cụ [uv](https://github.com/astral-sh/uv).
- Đã cài đặt và khởi chạy **Neo4j** (cổng mặc định 7687) và **Ollama**. Chạy `ollama pull qwen2.5:7b` nếu máy chưa có mô hình.

### 2. Cài đặt thư viện dependencies
```powershell
uv sync --locked
```

### 3. Cấu hình file môi trường `.env`
Sao chép từ file mẫu:
```powershell
Copy-Item .env.example .env
```
Mở file `.env` và cập nhật thông tin kết nối Neo4j cùng cấu hình Chainlit:
```ini
APP_NAME=appliance-troubleshooter-rag
APP_ENV=development
DEBUG=True

# Cấu hình Neo4j
NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=<mật_khẩu_Neo4j_của_bạn>

# Cấu hình ChromaDB
CHROMA_PERSIST_DIRECTORY=./chroma_data
CHROMA_COLLECTION_NAME=electronics_troubleshooting
EMBEDDING_MODEL_NAME=BAAI/bge-m3

# Cấu hình Local LLM (Ollama)
OLLAMA_BASE_URL=http://localhost:11434
LLM_MODEL_NAME=qwen2.5:7b

# Cấu hình CSDL SQLite & URL cổng dịch vụ
SQLITE_DB_PATH=data/chat_history.db
# URL giao diện người dùng Chainlit (bắt buộc đặt http://localhost:8001 để liên kết đặt lại mật khẩu trong email trỏ chính xác về cổng giao diện 8001)
FRONTEND_BASE_URL=http://localhost:8001
CHAINLIT_PORT=8001
API_PORT=8000
CHAINLIT_AUTH_SECRET=<khóa_ngẫu_nhiên_ít_nhất_32_ký_tự>
```

Đặt `DB_ENCRYPTION_KEY` riêng, ít nhất 32 ký tự, trước khi lưu SMTP trong SQLite. Đặt `CHAINLIT_AUTH_SECRET` riêng khi triển khai. Có thể tạo từng khóa bằng `uv run python -c "import secrets; print(secrets.token_urlsafe(32))"`. Giữ khóa trong `.env`, ngoài Git.

Nếu file SMTP được mã hóa bằng một khóa cũ, tiếp tục dùng khóa tương thích để nhập. Khi chuyển từ khóa mặc định cũ, cấu hình lại SMTP với khóa mới bằng thông tin từ nhà cung cấp. Tài khoản, hội thoại và dữ liệu tri thức không phụ thuộc khóa SMTP. Đăng nhập lại Chainlit sau khi nâng cấp vì các phiên cũ chưa có phiên bản xác thực.

### 4. Cấu hình Brevo SMTP gửi email (Tùy chọn nhưng khuyên dùng)
Để kích hoạt tính năng gửi email đặt lại mật khẩu thực tế:
```powershell
uv run python scripts/setup_smtp.py
```
Nhập thông tin Brevo SMTP (Host: `smtp-relay.brevo.com`, Port: `587`, Username và SMTP Key). Chế độ ghi email giả lập phải bật rõ ràng với DEV_CAPTURE_RESET_EMAIL=true và chỉ chạy trong môi trường development hoặc test. Luồng SMTP thật không giữ token trong bộ nhớ thử.

#### 4.1. Chia sẻ cấu hình SMTP cho đồng đội

Chỉ cần làm phần này khi máy nhận muốn dùng chung SMTP với máy gửi. Nếu SMTP của máy nhận đang hoạt động và họ muốn tiếp tục dùng cấu hình đó, bỏ qua mục này.

**Trên máy gửi**

Chạy lệnh sau trong thư mục gốc của dự án để tạo file mẫu. Script đọc cơ sở dữ liệu theo `SQLITE_DB_PATH`, mặc định là `data/chat_history.db`. Script kiểm tra cấu hình nguồn và mã hóa lại bằng `DB_ENCRYPTION_KEY` đang dùng trước khi xuất ra `data/chat_history_smtp_template.db`.

```powershell
uv run python scripts/export_clean_smtp_db.py
```

Nếu file mặc định đã tồn tại, dùng `--output` với tên mới. Khi đổi khóa mã hóa, xuất lại một file mẫu và gửi file vừa tạo.

```powershell
uv run python scripts/export_clean_smtp_db.py --output data/smtp-moi.db
```

Gửi đúng hai thứ cho người được phép dùng SMTP của bạn.

1. **File mẫu** `chat_history_smtp_template.db` hoặc file có tên bạn đã chọn khi xuất. File chứa các mục cấu hình SMTP, còn dữ liệu tài khoản và hội thoại nằm trong cơ sở dữ liệu gốc.
2. **Giá trị `DB_ENCRYPTION_KEY`** đã dùng để mã hóa cấu hình. Chuyển riêng giá trị này qua kênh bảo mật. Giữ file `.env` của máy gửi, file mẫu và khóa mã hóa ngoài GitHub.

**Trên máy nhận**

1. Nếu đã chạy dự án trước đây, tắt ứng dụng rồi sao lưu `.env` và file SQLite hiện có. Xem `SQLITE_DB_PATH` trong `.env` để biết file đang dùng. Nếu mới clone, hoàn tất bước cài thư viện và tạo `.env` theo phần trên.
2. Trong `.env` của máy nhận, điền `DB_ENCRYPTION_KEY` bằng giá trị nhận được. Giữ cấu hình Neo4j, Ollama và cổng theo máy nhận. `FRONTEND_BASE_URL` phải trỏ tới Chainlit của máy nhận, mặc định là `http://localhost:8001`.
3. Chép file mẫu vào `data/chat_history_smtp_template.db` và chạy lệnh nhập trong thư mục gốc của dự án. Giữ file SQLite hiện có tại chỗ.

   ```powershell
   uv run python scripts/import_smtp_config.py
   ```

   Nếu file mẫu có tên hoặc đường dẫn khác, dùng `--source` để chỉ đúng file vừa nhận. Nếu `SQLITE_DB_PATH` trỏ sang file khác, dùng `--target` để chỉ đúng cơ sở dữ liệu của máy nhận. Lệnh sau minh họa trường hợp đổi cả hai đường dẫn.

   ```powershell
   uv run python scripts/import_smtp_config.py --source "data/smtp.db" --target "D:\duong-dan\chat_history.db"
   ```

4. Khởi động lại ứng dụng và thử **Quên mật khẩu** bằng tài khoản có email nhận thư. PIN quản trị SMTP chỉ dùng khi mở công cụ `scripts/setup_smtp.py` để kiểm tra hoặc sửa cấu hình.

Script kiểm tra khóa giải mã trước khi ghi. Khi nhập thành công, script cập nhật các mục SMTP có trong file mẫu và giữ tài khoản, mật khẩu đăng nhập, lịch sử hội thoại của máy nhận. Nếu máy nhận muốn giữ khóa mã hóa riêng, họ có thể cấu hình SMTP trực tiếp bằng `uv run python scripts/setup_smtp.py`.

### 5. Nạp dữ liệu vào cơ sở dữ liệu (chỉ chạy lần đầu)
```powershell
# Nạp dữ liệu vào Neo4j
uv run python -m rag_chatbot.neo4j_db

# Nạp dữ liệu vào ChromaDB. Lần đầu tải BGE-M3 nếu máy chưa có.
uv run python -m rag_chatbot.ingest
```

### 6. Khởi động toàn bộ hệ thống bằng 1 lệnh duy nhất

Trình khởi động PowerShell kiểm tra hai cổng trước khi chạy FastAPI và Chainlit:

```powershell
.\scripts\run_dev.ps1
```

Các đường dẫn truy cập sau khi khởi động:
- **Giao diện Chatbot Chainlit**: [http://localhost:8001](http://localhost:8001)
- **Bảng điều khiển Quản trị viên (Admin)**: [http://localhost:8001/public/admin.html](http://localhost:8001/public/admin.html)
- **Trang Đăng ký tài khoản**: [http://localhost:8001/public/register.html](http://localhost:8001/public/register.html)
- **Trang Quên mật khẩu**: [http://localhost:8001/public/forgot-password.html](http://localhost:8001/public/forgot-password.html)
- **Trang Đặt lại mật khẩu**: [http://localhost:8001/public/reset-password.html](http://localhost:8001/public/reset-password.html)
- **FastAPI REST API Docs (Swagger)**: [http://localhost:8000/docs](http://localhost:8000/docs)

---

Trình khởi động dừng với thông báo nếu cổng đang được dùng. Để chạy song song, đặt `API_PORT` và `CHAINLIT_PORT` khác trong `.env`. Cập nhật `FRONTEND_BASE_URL` theo cổng Chainlit mới để email khôi phục trỏ đúng địa chỉ. Khi tắt, launcher chỉ dừng các tiến trình mà chính nó đã khởi chạy.

## Tài khoản Quản trị viên (Admin)

Khi cập nhật dự án, ứng dụng tự bổ sung các cột mới trong SQLite và giữ vai trò hiện có. Người vận hành chọn tài khoản Super Admin từ terminal trên máy chủ. Lệnh hỏi mật khẩu trong terminal. Điền tên đăng nhập và email của chính tài khoản muốn nâng cấp để giữ ID và hội thoại của tài khoản đó.

```powershell
uv run python scripts/create_admin.py --super-admin --username "admin" --email "admin@example.com"
```

Để tạo Admin thường bằng CLI, dùng cùng lệnh và bỏ `--super-admin`.

Sau khi tạo:
1. Đăng nhập vào Chainlit tại [http://localhost:8001](http://localhost:8001) bằng tài khoản vừa tạo.
2. Nút **`🛡️ Quản trị`** sẽ xuất hiện ở góc trên bên phải header của giao diện chat.
3. Nhấn nút để mở Bảng điều khiển quản trị chuyên dụng.

---

Admin thường chỉ quản lý User. Super Admin quản lý được Admin và User. Dashboard và API bảo vệ tất cả tài khoản Super Admin, kể cả khi chính chủ thao tác. Liên kết khôi phục dùng một lần và hết hạn sau 15–30 phút theo cấu hình. Người dùng tự đặt mật khẩu mới qua liên kết. Tên đăng nhập và email của tài khoản đã xóa mềm vẫn được giữ trong SQLite.

Khi Ollama không sẵn sàng hoặc nội dung không vượt qua kiểm định, giao diện báo trạng thái hoặc từ chối an toàn. Phần nguồn tham khảo chỉ hiển thị đường dẫn phù hợp khi câu trả lời đã vượt qua kiểm định.

## Kiểm thử tự động (Testing)

Chạy pytest để xem số ca đạt, thất bại và bỏ qua của môi trường hiện tại. Các ca tích hợp yêu cầu Neo4j đã nạp dữ liệu. Xem [EVALUATION.md](EVALUATION.md) để biết phạm vi lần kiểm thử gần nhất.

```powershell
# Chạy toàn bộ kiểm thử
uv run pytest -v

# Chạy riêng kiểm thử Mã hóa CSDL & Bảo mật cấu hình SMTP
uv run pytest tests/test_smtp_db.py -v

# Chạy riêng kiểm thử luồng Đặt lại mật khẩu & Bảo mật
uv run pytest tests/test_password_reset.py -v

# Chạy riêng kiểm thử Quản trị viên & Phân quyền
uv run pytest tests/test_admin.py -v

# Chạy riêng kiểm thử Giao diện & Chat Composer
uv run pytest tests/test_ui.py -v

# Chạy riêng kiểm thử Xử lý tiếng Việt (dấu, alias, mã lỗi)
uv run pytest tests/test_vietnamese.py -v
```

---

## Cấu trúc thư mục dự án

```text
appliance-troubleshooter-rag/
├── .chainlit/
│   ├── config.toml                      # Cấu hình giao diện và hệ thống Chainlit (cache-busting v=3)
│   └── translations/
│       └── en-US.json                   # Chuỗi dịch ngôn ngữ (placeholder tiếng Việt)
├── chroma_data/                         # Thư mục lưu trữ cơ sở dữ liệu vector ChromaDB
├── data/
│   ├── chat_history.db                  # CSDL SQLite lưu users, sessions, chat history, audit logs, system_settings
│   ├── evaluation/                      # 6 tệp tập dữ liệu kiểm thử chuẩn và kết quả đo lường RAG
│   └── raw/
│       └── dataset.xlsx                 # Dataset gốc gồm 1.090 bản ghi sự cố kỹ thuật
├── public/                              # Tài nguyên tĩnh phục vụ giao diện
│   ├── admin.html                       # Giao diện Bảng điều khiển Quản trị viên chuyên biệt
│   ├── avatars/                         # Biểu tượng đại diện trợ lý ảo trên khung hội thoại
│   ├── branding/
│   │   └── dhv-logo.png                 # Logo thương hiệu DHV
│   ├── custom.css                       # CSS tùy biến giao diện đăng nhập, header button, composer
│   ├── custom.js                        # JS tùy biến giao diện, nút Quản trị và thương hiệu hệ thống
│   ├── forgot-password.html             # Giao diện yêu cầu quên mật khẩu
│   ├── register.html                    # Giao diện đăng ký tài khoản mới
│   └── reset-password.html              # Giao diện đặt lại mật khẩu với token hash
├── scripts/
│   ├── cleanup_test_accounts.py         # Script dọn dẹp các tài khoản kiểm thử
│   ├── create_admin.py                  # Script CLI tạo tài khoản Quản trị viên
│   ├── export_clean_smtp_db.py          # Script xuất CSDL mẫu sạch chỉ chứa cấu hình SMTP mã hóa để chia sẻ
│   ├── import_smtp_config.py            # Script nạp cấu hình SMTP vào CSDL hiện có mà không mất tài khoản cũ
│   ├── run_dev.ps1                      # Script PowerShell khởi động hệ thống 1 chạm
│   ├── setup_smtp.py                    # Script CLI quản lý và mã hóa cấu hình Brevo SMTP an toàn
│   └── view_data.py                     # Script xem nhanh dữ liệu các CSDL (SQLite, Chroma, Neo4j)
├── src/
│   └── rag_chatbot/
│       ├── answer_validator.py          # Bộ kiểm tra tính chính xác và an toàn câu trả lời LLM
│       ├── auth.py                      # Xác thực, băm Argon2id, quản lý phiên và token reset
│       ├── chainlit_app.py              # Ứng dụng giao diện Chainlit chính & token bridge
│       ├── chainlit_data_layer.py       # SQLiteDataLayer lưu lịch sử chat Chainlit vào SQLite
│       ├── chat_service.py              # Dịch vụ điều phối câu hỏi - đáp RAG
│       ├── chroma_db.py                 # Kết nối và cấu hình ChromaDB Vector Store
│       ├── config.py                    # Quản lý cấu hình tập trung qua Pydantic Settings
│       ├── database.py                  # Thao tác CSDL SQLite (bảng users, chat, audit logs, system_settings)
│       ├── email_service.py             # Dịch vụ gửi email khôi phục mật khẩu qua Brevo SMTP / Dev Mock
│       ├── evaluation.py                # Đo lường và đánh giá chất lượng hệ thống RAG (Hit Rate, MRR)
│       ├── ingest.py                    # Nạp dữ liệu sự cố từ dataset.xlsx vào ChromaDB & Neo4j
│       ├── main.py                      # Ứng dụng FastAPI REST API & Admin API endpoints
│       ├── neo4j_db.py                  # Kết nối và nạp dữ liệu đồ thị Neo4j
│       ├── rag.py                       # Luồng tổng hợp prompt, context và gọi Ollama LLM
│       ├── retrieval.py                 # Truy vấn kết hợp Hybrid Retrieval (ChromaDB + Neo4j + Reranking)
│       ├── scope.py                     # Bộ lọc phát hiện và chặn câu hỏi ngoài phạm vi
│       └── vietnamese.py                # Xử lý tiếng Việt (bỏ dấu, alias, tách khoảng trắng mã lỗi)
├── tests/                               # Thư mục kiểm thử đơn vị, tích hợp và hồi quy
│   ├── conftest.py                      # Cấu hình fixtures và CSDL test cô lập
│   ├── test_admin.py                    # Kiểm thử quyền Quản trị viên và bảng điều khiển
│   ├── test_answer_validator.py         # Kiểm thử chống ảo giác câu trả lời (Answer Validator)
│   ├── test_api.py                      # Kiểm thử các endpoint FastAPI backend
│   ├── test_auth_and_history.py         # Kiểm thử xác thực và lưu trữ lịch sử hội thoại SQLite
│   ├── test_chroma.py                   # Kiểm thử tìm kiếm ngữ nghĩa trên ChromaDB
│   ├── test_config.py                   # Kiểm thử nạp và quản lý cấu hình hệ thống
│   ├── test_hybrid.py                   # Kiểm thử kết hợp tìm kiếm ChromaDB và Neo4j
│   ├── test_neo4j.py                    # Kiểm thử kết nối và quan hệ đồ thị Neo4j
│   ├── test_password_reset.py           # Kiểm thử luồng gửi email và đổi mật khẩu an toàn
│   ├── test_rag.py                      # Kiểm thử pipeline RAG và tích hợp mô hình LLM
│   ├── test_scope.py                    # Kiểm thử bộ lọc câu hỏi ngoài phạm vi (Scope Guard)
│   ├── test_smtp_db.py                  # Kiểm thử mã hóa AES Fernet SMTP, PIN và Wipe Code
│   ├── test_ui.py                       # Kiểm thử giao diện Chainlit và Composer
│   └── test_vietnamese.py               # Kiểm thử chuẩn hóa tiếng Việt, alias và mã lỗi
├── .env.example                         # File mẫu cấu hình biến môi trường
├── chainlit.md                          # Nội dung trang chào mừng và câu hỏi gợi ý trên Chainlit
├── DATA_MODEL.md                        # Tài liệu phân tích mô hình dữ liệu dataset.xlsx & đồ thị Neo4j
├── EVALUATION.md                        # Báo cáo kết quả đánh giá thực nghiệm hệ thống RAG
├── pyproject.toml                       # Khai báo cấu hình dự án, gói và dependencies uv
├── README.md                            # Tài liệu hướng dẫn sử dụng chính thức
└── uv.lock                              # File khóa phiên bản thư viện đảm bảo đồng nhất môi trường
```

---

## Mục tiêu dự án

Dự án được xây dựng nhằm mục đích nghiên cứu và phát triển giải pháp ứng dụng công nghệ Retrieval-Augmented Generation (RAG) kết hợp Đồ thị tri thức (Knowledge Graph) vào bài toán tra cứu và hỗ trợ khắc phục sự cố kỹ thuật cho các thiết bị điện tử gia dụng.
