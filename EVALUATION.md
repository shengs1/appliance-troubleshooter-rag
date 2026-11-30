# Đánh giá hệ thống Hybrid RAG

## Kiểm thử bản clone ngày 30 tháng 11 năm 2026

Trên Windows, bản clone từ GitHub được cài bằng `uv sync --locked` với môi trường ảo mới. Tệp Excel trong Git tạo 1.090 tài liệu ChromaDB, 3.188 nút và 4.391 quan hệ Neo4j trong các kho thử mới. Launcher mở FastAPI và Chainlit trên hai cổng đặt trong `.env`. Khi thử với cổng đã được dùng, launcher báo lỗi và giữ các tiến trình đang chạy.

Bộ pytest đạt **143/143 ca**, gồm các ca tích hợp Neo4j. Trên Chrome, các luồng thử gồm đăng ký, đăng nhập, đặt lại mật khẩu qua SMTP cục bộ, quản trị tài khoản và đăng xuất. Hỏi đáp trên FastAPI và Chainlit dùng Ollama cùng hai kho truy xuất đã nạp mới. Câu hỏi về điều hòa Samsung hiển thị đường dẫn tham khảo và cảnh báo an toàn. Lịch sử hỗ trợ tìm kiếm, phân trang, đổi tên và xóa. Đánh giá tin nhắn được lưu và đọc lại sau khi tải lại trang.

## Môi trường kiểm thử

Ngày 26 tháng 11 năm 2026, lần kiểm tra dùng Neo4j Community 2026.10.2 trên loopback, dữ liệu Excel nạp vào đồ thị tạm, bản sao ChromaDB, SQLite tạm và Ollama chạy Qwen2.5:7B. Kho thử có 3.188 nút và 4.391 quan hệ, khớp số bản ghi của các sheet đồ thị. ChromaDB có 1.090 bản ghi và dùng khoảng cách cosine.

Bộ pytest đạt 141/141 ca, không có ca thất bại hoặc bị bỏ qua. Kết quả bao gồm các ca tích hợp Neo4j và sáu ca hồi quy trong `tests/test_release_flows.py`. Lệnh chạy là `uv run pytest -q -rs`.

## Luồng đã kiểm tra tại chỗ

| Luồng | Kiểm chứng |
|---|---|
| HTTP và giao diện | API và Chainlit khởi động. Các trang đăng ký, quên mật khẩu, đặt lại mật khẩu và quản trị trả nội dung qua HTTP. |
| Xác thực và lịch sử | Đăng ký, đăng nhập FastAPI bằng email, đăng nhập Chainlit, phân quyền quản trị, lưu và lấy lại hội thoại, đăng xuất. |
| Trả lời và từ chối | Câu hỏi Samsung CF lấy bản ghi Q0358 từ cả ChromaDB và Neo4j. Ollama sinh câu trả lời và bộ kiểm định chấp nhận. Câu trả lời hiển thị qua API và kết nối Chainlit. Câu ngoài phạm vi được từ chối. |
| Thu hồi phiên | Tài khoản bị khóa mất phiên API và bị từ chối trên kết nối Chainlit đang mở. Mở khóa yêu cầu đăng nhập mới. Đổi mật khẩu hủy liên kết khôi phục còn hiệu lực và phiên cũ. |
| SMTP | Máy chủ thử trên loopback đã nhận email. Liên kết trong email đặt lại được mật khẩu một lần. Chế độ gửi thật yêu cầu cấu hình và kiểm tra TLS cho máy chủ ngoài loopback. |
| Dữ liệu | Đã đối chiếu đủ 1.090 câu trả lời giữa Excel và ChromaDB. Các ID sửa nội dung gồm Q0548, Q0579, Q0610, Q0641, Q0672, Q0554, Q0585, Q0616, Q0647 và Q0678. |
| Khởi động | Khi cổng đã có tiến trình sử dụng, tập lệnh báo lỗi và giữ tiến trình đó hoạt động. |

Phạm vi kiểm thử gồm SMTP cục bộ. Khả năng chuyển thư qua Brevo và việc triển khai HTTPS qua proxy cần được xác minh trong môi trường sử dụng.

## Kết quả truy xuất đã lưu

Các số liệu dưới đây lấy từ [rag_eval_results_200.json](data/evaluation/rag_eval_results_200.json). Kết quả được lưu từ lần đo trước. Lần chạy kiểm thử tích hợp ở trên xác nhận hành vi trên các ca thử, còn bảng 200 câu phản ánh lần đo đã lưu.

| Chế độ | Hit@1 | Hit@3 | Hit@5 | MRR | Trung bình (ms) |
|---|---:|---:|---:|---:|---:|
| ChromaDB | 87,0% | 98,0% | 99,5% | 0,9260 | 137,76 |
| Neo4j | 36,5% | 47,5% | 47,5% | 0,4167 | 12,85 |
| Hybrid trước xếp hạng lại | 74,0% | 97,0% | 99,5% | 0,8404 | 139,69 |
| Hybrid xếp hạng cố định | 87,0% | 98,5% | 99,5% | 0,9283 | 139,34 |

Hit@k tính tỷ lệ xuất hiện đúng ID trong k kết quả đầu. MRR lấy trung bình nghịch đảo hạng của ID kỳ vọng. Cả 200 câu truy vấn trùng câu hỏi đã làm sạch trong kho sau khi bỏ qua chữ hoa, chữ thường và khoảng trắng. Vì vậy bộ này đo khả năng tìm lại bản ghi. Để đánh giá khả năng tổng quát hóa, cần một tập câu hỏi diễn đạt độc lập và tiêu chí tương đương được gán trước.

Hybrid cố định trượt 26 câu ở hạng đầu theo ID. Trong 26 cặp này, 10 cặp thuộc cùng nhóm trùng lặp, 15 cặp có cùng văn bản trả lời khi chuẩn hóa và 21 cặp có cùng mã sự cố. Các số này đếm các tiêu chí có thể chồng lấp. Hiện chưa có bộ nhãn đủ để công bố Hit@1 theo tri thức 100%.

## Lọc phạm vi và kiểm định câu trả lời

- **Ngoài phạm vi:** Từ chối đúng 30/30 trong lần đo đã lưu.
- **Trong phạm vi:** Chấp nhận 190/200, từ chối nhầm 10/200 (5%).
- **Kiểm định theo luật:** 26/26 câu đạt trong [answer_validation_results.json](data/evaluation/answer_validation_results.json). Kết quả áp dụng cho bộ mẫu và bộ luật của lần đo.
- **Mẫu LLM 12 câu:** Cột mã lỗi cũ có 11/12 đạt. Các cờ cũ là phép đo lưu theo mã trước bản sửa. Hàm đánh giá hiện tại lấy trạng thái và cờ trực tiếp từ bộ kiểm định.

Các tập trên có mẫu số, tiêu chí và mục đích khác nhau. Báo cáo từng chỉ số riêng. Nếu cần đo mới, dùng `run_comprehensive_evaluation` với một đường dẫn đầu ra riêng, `run_scope_evaluation` với hai tập phạm vi và `run_sample_llm_evaluation` cho mẫu LLM.

## Nguồn tài liệu

Trong sheet DATA_CLEAN_TECH có 948/1.090 bản ghi (86,97%) từ tên miền của Samsung, LG hoặc Panasonic. 142/1.090 bản ghi (13,03%) từ bốn trang kỹ thuật tổng hợp. Giao diện phân loại bằng hostname và hiển thị đường dẫn HTTP(S) phù hợp khi câu trả lời vượt qua kiểm định.
