# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Vũ Thanh Toàn
- MSSV: 2A202603654
- Link repo: https://github.com/kyo708/K5-L34-Track3-DAY18-VuThanhToan-2A202603654-MemorySystems4Agent
- Commit code đã chạy để tạo log: `c5813b1` (Implement CP1-CP5). Log và báo cáo được commit sau, không đổi code.
- Môi trường: Windows 11, Python 3.13.17, PowerShell. Không dùng API key, mạng, GPU hay database.

```powershell
python -m pip install -r lab/config/requirements.txt
$env:PYTHONUTF8=1   # tránh lỗi encoding tiếng Việt khi ghi output qua pipe trên Windows
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q 2>&1 | Tee-Object lab/results/pytest-core.txt
python lab/tools/test_lab.py lab/tests/student -q 2>&1 | Tee-Object lab/results/pytest-student.txt
python lab/src/benchmark.py 2>&1 | Tee-Object lab/results/benchmark.txt
```

Kết quả: `FROZEN OK: 39/39`; autograder `27 passed`; student `4 passed`; toàn bộ `python lab/tools/test_lab.py -q` là `51 passed`. Mọi lệnh có `$LASTEXITCODE = 0`.

## Thiết kế CP1–CP3

### Ba lớp memory

| Lớp | Nơi lưu | Vai trò | Code |
|---|---|---|---|
| Short-term (trong thread) | RAM, theo `thread_id` | Giữ nguyên văn các lượt gần nhất | `CompactMemoryManager.state`, `BaselineAgent.sessions` |
| Persistent `User.md` | `state/profiles/<user>/User.md` | Lưu fact ổn định qua phiên và qua instance mới | `UserProfileStore`, `upsert_facts` |
| Compact memory | Trường `summary` của từng thread | Dồn lịch sử cũ thành summary có giới hạn khi thread dài | `CompactMemoryManager.append/_compact` |

**Estimator (`estimate_tokens`).** Cắt khoảng trắng hai đầu. Chuỗi rỗng trả `0`, còn lại trả `max(1, len(text) // 4)`. Cả hai agent và benchmark dùng chung hàm này nên số liệu so sánh được với nhau.

**Định dạng hồ sơ.** `User.md` là markdown, mỗi field một dòng, ví dụ `- location: Huế`. Các field theo `PROFILE_FIELDS`: `name`, `location`, `profession`, `response_style`, `interests`, `favorite_drink`, `favorite_food`, `pet`.
- Field đơn như nơi ở hay nghề: giá trị mới **thay** dòng cũ bằng `edit_text`. Vì vậy file không bao giờ giữ đồng thời giá trị cũ và mới.
- Field danh sách (`response_style`, `interests`): giá trị mới được **gộp** và khử trùng lặp, tối đa 6 mục. Lý do là preference thường tích lũy dần qua nhiều phiên.

**Trích fact (`extract_profile_updates`).** Dùng `split_sentences`, sau đó:
1. Bỏ câu hỏi và câu yêu cầu nhắc lại (`is_question`): câu kết thúc bằng `?`, câu bắt đầu bằng "nhắc/tóm tắt", hoặc chứa "là gì", "ở đâu", "phải không", "có biết", "sẽ hỏi"…
2. Tách mỗi câu thành mệnh đề theo `, ; :` và các liên từ `nhưng / chứ / dù`. Mọi quyết định đính chính hay nhiễu đều xét ở mức mệnh đề.
3. **Nơi ở:** lấy địa danh từ `find_known_locations`. Một địa danh chỉ được nhận khi trước nó trong cùng mệnh đề có từ chỉ cư trú (`ở / sống / chuyển / về / tại / nơi ở`). Bỏ địa danh nếu:
   - phía trước có dấu hiệu "đã cũ" (`không còn`, `lúc đầu`, `trước đó`, `nhắc`, `nếu`, `từ … sang`), hoặc
   - mệnh đề chứa từ chỉ nhiễu (`đi họp`, `công tác`, `du lịch`, `chỉ là`, `đùa`).

   Nếu còn nhiều địa danh hợp lệ thì lấy địa danh cuối cùng.
4. **Nghề:** regex dạng `làm / là / sang / nghề … <role>`, trong đó role là các từ như `engineer`, `developer`, `manager`, `analyst`, `kỹ sư`, `giáo viên`… Bỏ mệnh đề chứa `không còn`, `đùa`, `cũ`, `muốn làm`, `nếu`.
5. **Tên:** lấy sau `mình tên là` hoặc `tên mình là`, giữ các từ viết hoa liên tiếp. Không áp dụng cho câu nói về thú cưng (`nuôi … tên Bơ`).
6. **Style:** chỉ xét câu có cả từ khóa (`trả lời`, `giải thích`, `style`) và động từ mong muốn (`muốn`, `hãy`, `thích`…). Từ câu đó trích các tag như `3 bullet`, `ngắn gọn`, `rõ ý`, `có ví dụ thực chiến`, `nhấn trade-off`. Bỏ mệnh đề phủ định (`đừng`, `không thích`).
7. **Sở thích:** lấy các mục sau `thích` hoặc `quan tâm đến` mà bắt đầu bằng chữ hoa (Python, AI ứng dụng, MLOps). Nhờ vậy loại được "cà phê sữa đá" hay "chạy bộ" khỏi mối quan tâm kỹ thuật.
8. **Đồ uống, món ăn:** cần mẫu `… yêu thích là X` hoặc `thích/vẫn uống X`. **Thú cưng:** mẫu `nuôi … X`.

**Compact (`CompactMemoryManager`).**
- **Khi nào nén:** khi `est(summary) + Σ est(messages) > threshold_tokens` và số message lớn hơn `keep_messages`.
- **Nén thế nào:** phần cũ được chuyển vào summary, `keep_messages` message cuối được giữ nguyên văn và đúng thứ tự, `compactions` tăng thêm 1.
- **Summary gồm hai phần:**
  - `Facts:` gộp fact từ mọi lần nén và **không bao giờ bị cắt**. Nhờ vậy summary kế thừa thông tin cũ, ví dụ "Ngọc An" vẫn còn sau nhiều lần nén.
  - `Earlier:` tối đa 4 trích đoạn, mỗi đoạn khoảng 60 ký tự.

  Với cách này, độ dài summary có giới hạn và không phình theo độ dài hội thoại.
- `context()` trên thread chưa tồn tại trả state rỗng, không tạo thread mới. Mỗi thread có counter và danh sách message riêng.

**Baseline (`agent_baseline.py`).** Mỗi lượt, agent gửi lại toàn bộ lịch sử của thread:
- prompt cộng thêm `Σ est(tất cả message của thread)`, đã gồm message hiện tại;
- câu trả lời chỉ dùng fact trích từ chính thread đó;
- không tạo file. Vì vậy sang thread mới là quên hết.

**Advanced (`agent_advanced.py`).** Mỗi lượt chạy theo thứ tự:
1. Trích fact.
2. `upsert_facts` vào `User.md`.
3. `compact_memory.append`.
4. Cộng prompt: `est(User.md) + est(summary) + Σ est(recent)`. Message hiện tại đã nằm trong recent nên chỉ được tính một lần.
5. Đọc hồ sơ **từ file** và trả lời.
6. Append lượt assistant và cộng token.

Câu trả lời (`answer_from_facts`) chỉ in **giá trị hiện tại** của các field được hỏi, không in cả profile hay summary. Nhờ đó câu trả lời không lộ giá trị cũ như "Đà Nẵng" hay "product manager". Với câu khẳng định, agent trả "Đã ghi nhận." để không lặp lại message của user.

**Bảo vệ đường dẫn (`path_for`).** Mọi ký tự ngoài `[A-Za-z0-9_-]` được thay bằng `_`. Nếu ID bị đổi, thêm 8 ký tự hex của SHA-256 ID gốc vào cuối. Kết quả:
- `../../outside`, `..\outside`, `C:/outside` đều nằm trong `root_dir`;
- hai ID khác nhau, ví dụ `bao.tran` và `bao_tran`, không bao giờ dùng chung file.

## Hai bảng benchmark CP4

Hai bảng dưới đây copy nguyên từ `lab/results/benchmark.txt`.

### Standard benchmark (10 conversations, 101 turns, 14 recall questions)

| Agent    |   Agent tokens only |   Prompt tokens processed |   Cross-session recall |   Response quality |   Memory growth (bytes) |   Compactions |
|----------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline |                2274 |                      9574 |                      0 |                  1 |                       0 |             0 |
| Advanced |                2277 |                     17105 |                      1 |                  5 |                     344 |             0 |

### Long-context stress benchmark (1 conversations, 16 turns, 3 recall questions)

| Agent    |   Agent tokens only |   Prompt tokens processed |   Cross-session recall |   Response quality |   Memory growth (bytes) |   Compactions |
|----------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline |                2545 |                     20913 |                      0 |                  1 |                       0 |             0 |
| Advanced |                2563 |                      7750 |                      1 |                  5 |                     241 |             7 |

**Công thức quality (0–5), hàm `heuristic_quality`:**

```
quality = 3 × recall_points(answer, expected)
        + 1 nếu response không rỗng
        + 1 nếu 0 < len(response) ≤ 400 ký tự và không chứa "không biết" / "chưa có thông tin" / "chưa rõ"
```

Kết quả được kẹp trong [0, 5]. Đây là heuristic so chuỗi, **không phải** đánh giá ngữ nghĩa của một model thật. Một câu trả lời đúng chuỗi nhưng diễn đạt kém vẫn có thể đạt 5.

**Recall (`recall_points`).** Cả câu trả lời và chuỗi kỳ vọng đều được chuẩn hóa Unicode NFC rồi `casefold()`.
- Có đủ mọi chuỗi kỳ vọng → `1`.
- Có một phần → `0.5`.
- Không có chuỗi nào, hoặc `expected` rỗng → `0`.

Agent chỉ nhận `q["question"]`. `expected_contains` chỉ được dùng trong hàm chấm.

**Phạm vi phép đo (`run_agent_benchmark`):**
- Mỗi conversation chạy trên thread `"{id}:{user}:train"`. **Ngay sau đó**, mỗi câu recall được hỏi trên một thread mới `"{id}:{user}:recall:{i}"`.
- `Agent tokens only`, `Prompt tokens processed` và `Compactions` được cộng trên **mọi** thread, gồm cả thread train và thread recall.
- `Memory growth` = tổng kích thước `User.md` của các user trong suite sau khi chạy trừ trước khi chạy.
- Hồ sơ được giữ giữa các conversation trong cùng suite.

**State sạch và tính lặp lại.** Trong `main()`, mỗi cặp suite × agent chạy trong một `tempfile.TemporaryDirectory()` riêng, với `dataclasses.replace(config, state_dir=Path(tmp))` và agent mới tạo bằng `force_offline=True`. Mình chạy `python lab/src/benchmark.py` hai lần liên tiếp và so sánh output: **giống hệt nhau** (dùng `cmp` trong Bash và so sánh chuỗi trong PowerShell). Lý do là offline không có ngẫu nhiên, thời gian hay mạng.

## Phân tích và test CP5

**Recall qua instance mới.** Fact nằm trong `User.md` trên đĩa, và `_offline_response` đọc hồ sơ từ file ở mỗi lượt. Vì vậy một `AdvancedAgent` mới tạo, hỏi ở thread mới, vẫn trả lời đúng (test `test_advanced_recalls_after_instance_restart` và test cá nhân `test_cross_session_recall`). Baseline chỉ có `sessions` trong RAM theo thread, nên recall chéo phiên bằng 0 ở cả hai suite.

**Vì sao Advanced tốn prompt hơn ở hội thoại ngắn (Standard: 17105 so với 9574).**
- Mỗi lượt Advanced phải mang theo cả `User.md`. Hồ sơ tăng tới khoảng 344 byte, tức khoảng 85 token, và bị cộng vào **mọi** lượt, kể cả lượt "Đã ghi nhận.".
- Conversation Standard chỉ có 10–11 câu ngắn (khoảng 15 token mỗi câu). Tổng ngữ cảnh không bao giờ vượt ngưỡng 600 token, nên Compactions = 0 và compact chưa giúp giảm gì.
- Baseline chỉ gửi lại lịch sử ngắn của thread hiện tại.

Kết luận: với thread ngắn, chi phí cố định của persistent memory lớn hơn lợi ích. Đổi lại, recall tăng từ 0 lên 1 và quality từ 1 lên 5. `Agent tokens only` gần như bằng nhau (2277 so với 2274), vì phần chênh chỉ đến từ câu trả lời recall dài hơn.

**Compact ở thread dài (Stress: 7750 so với 20913, giảm khoảng 63%).**
- Mỗi lượt của Stress dài khoảng 150–250 token.
- Baseline gửi lại toàn bộ lịch sử, nên prompt tăng gần theo bậc hai theo số lượt.
- Advanced compact 7 lần. Mỗi lượt nó chỉ mang hồ sơ, summary có giới hạn và `keep_messages = 4` message gần nhất, nên prompt mỗi lượt gần như không đổi.

Test `test_compact_reduces_prompt_load_on_long_thread`, cả bản autograder lẫn bản cá nhân, xác nhận `0 < prompt Advanced < prompt Baseline`. Bản cá nhân còn kiểm tra prompt Advanced nhỏ hơn một nửa prompt Baseline.

**Memory growth.** Standard tăng 344 byte, Stress tăng 241 byte. File không phình vô hạn vì:
- field đơn được ghi đè;
- field danh sách bị giới hạn 6 mục.

Đây vẫn là chi phí thật. Mỗi byte trong hồ sơ được cộng vào prompt của **mọi** lượt sau đó.

**Correction và nhiễu.**
- Stress chuyển nơi ở từ Huế sang Đà Nẵng. Nhờ ghi đè có điều kiện, dòng `location` được sửa thành Đà Nẵng.
- Hà Nội ("nơi đi họp") và product manager ("câu đùa") bị bỏ qua.
- Ở Standard, nghề backend engineer được thay bằng MLOps engineer. Câu "nếu sau này mình có nhắc lại Đà Nẵng…" không ghi đè Huế.

**Giới hạn còn lại:**
- **So khớp chuỗi:** chấm theo chuỗi con nên không nhận ra cách diễn đạt khác. Ví dụ "Sài Gòn" và "TP.HCM" là cùng một nơi nhưng không khớp nhau. Ngược lại, chuỗi đúng vẫn có thể đi kèm một fact sai.
- **Trích fact bằng luật:** chỉ nhận địa danh trong `KNOWN_LOCATIONS` và nghề có từ khóa role. Một số cách nói cũng bị bỏ sót, ví dụ "dọn ra Đà Lạt ở" thì đúng, nhưng "giờ là dân Đà Lạt" thì không bắt được.
- **Đính chính:** câu phủ định phức tạp hoặc đính chính kéo qua nhiều câu có thể bị hiểu sai.
- **Summary và style:**
  - Trích đoạn bị cắt ở 60 ký tự nên mất chi tiết không phải fact. Ví dụ, các con số trong tin tức của bộ Stress chỉ còn ở dạng rút gọn.
  - Style chỉ cộng dồn tag, không loại bỏ preference đã lỗi thời.

**Bốn test cá nhân (`lab/tests/student/test_agents.py`).** Cấu hình dùng `make_config` = `replace(load_config(tmp), state_dir=tmp/"state", threshold=80, keep=2)`. Mọi test dùng dữ liệu **ngoài dataset**: user `khoa` / `bao_tran`, tên "Trần Bảo Khoa", nơi ở Quy Nhơn và Vũng Tàu, nghề "data analyst".
1. `test_user_markdown_read_write_edit`:
   - đọc rỗng, ghi, sửa đúng một lần; `edit_text` trả `False` khi không tìm thấy chuỗi;
   - hai ID `bao.tran` và `bao_tran` không đè nhau; `../escape` vẫn nằm trong root;
   - correction qua agent làm `User.md` không còn "Quy Nhơn".
2. `test_compact_trigger`:
   - `compaction_count > 0` và summary vẫn giữ tên ở lượt đầu;
   - recent gồm đúng 2 message, đúng thứ tự user → assistant, đúng nội dung;
   - thread khác có counter bằng 0.
3. `test_cross_session_recall`:
   - một Advanced instance **mới**, hỏi ở thread mới, trả về đủ tên, nơi ở và nghề;
   - Baseline nhớ trong cùng thread nhưng quên ở thread mới, và `memory_file_size = 0`;
   - user khác không thấy hồ sơ của `khoa`.
4. `test_compact_reduces_prompt_load_on_long_thread`: chạy 30 lượt dài và kiểm tra `0 < prompt Advanced < prompt Baseline`, đồng thời prompt Advanced nhỏ hơn một nửa prompt Baseline.

Log: `lab/results/pytest-core.txt` (27 passed), `lab/results/pytest-student.txt` (4 passed).

**Lỗi đã tìm và sửa:**
- **Câu hỏi nhiều câu bị hiểu nhầm.** Lần chạy benchmark đầu cho recall Standard = **0.93**. Mình in câu trả lời của từng câu recall và thấy conv-05 bị trả "Đã ghi nhận.". Câu hỏi là "Bạn biết DũngCT là ai không? Hãy nhắc ngắn gọn tên…": câu cuối không có `?` nên agent coi cả message là câu khẳng định.
  - Cách sửa: coi message là câu hỏi nếu **bất kỳ câu nào** trong đó là câu hỏi, và nhận thêm mẫu "hãy nhắc".
  - Kiểm lại: recall Standard lên **1.00**, 27/27 test autograder vẫn pass.
- **Bắt thừa chữ vào tên nghề.** Regex nghề bắt cả "mình làm MLOps engineer", vì `\w` khớp chữ có dấu.
  - Cách sửa: chỉ cho phép từ ASCII đứng trước role noun.
  - Kiểm lại bằng câu ngoài dataset "Mình làm data scientist ở Cần Thơ", kết quả là `data scientist`.

## Bonus và tự đánh giá

Không thực hiện bonus. B1 (confidence threshold), B2 (memory decay) và B3 (live mode) đều chưa làm. `_maybe_build_langchain_agent` vẫn để trống và `reply` luôn đi đường offline.

| Mã | Tiêu chí | Tự chấm | Ghi chú |
|---|---|---:|---|
| C1 | Estimator | 5/5 | Test cp1 estimator pass; dùng chung cho mọi agent |
| C2 | CRUD + đường dẫn | 10/10 | CRUD, isolation, path containment pass; slug + hash |
| C3 | Compact | 15/15 | Giữ recent, summary kế thừa fact, giảm prompt 63% ở Stress |
| C4 | Baseline | 10/10 | Nhớ cùng thread, quên thread mới, không tạo file |
| C5 | Persistent recall | 15/15 | Đọc lại sau instance mới; prompt gồm profile + summary + recent |
| C6 | Correction / nhiễu / tách user | 9/10 | Pass test và dataset; luật vẫn có thể sót cách diễn đạt lạ |
| C7 | Định nghĩa chỉ số | 10/10 | Recall 0/0.5/1, quality 0–5 có công thức, đủ 6 cột |
| C8 | Giao thức benchmark | 10/10 | Spy test pass; state tạm riêng; hai lần chạy giống hệt |
| C9 | Test cá nhân | 5/5 | 4 test có assertion thật, dữ liệu ngoài dataset |
| C10 | Báo cáo + bằng chứng | 9/10 | Đủ mục; quality chỉ là heuristic chuỗi |
| | **Tổng bắt buộc** | **98/100** | |
| | **Bonus** | **0/10** | Không làm |

## AI, tài liệu tham khảo và khó khăn

**Công cụ AI.** Dùng Claude Code (Claude Opus 5.5) cho các việc sau:
- audit đề theo từng checkpoint;
- gợi ý và viết code cho CP1–CP5 (`memory_store.py`, hai agent, `benchmark.py`, test cá nhân);
- chạy test, benchmark và soạn bản nháp báo cáo này.

Mọi số liệu trong báo cáo lấy từ log chạy thật ở commit `c5813b1`, không có số liệu tự đặt.

**Cách kiểm chứng:**
- chạy toàn bộ test (51 passed) và `check_frozen.py`;
- chạy benchmark hai lần và so sánh output;
- in câu trả lời của từng câu recall để tìm lỗi conv-05;
- thử extraction với câu ngoài dataset (tên, thành phố và nghề khác).

**Tài liệu.** `docs/contracts.md`, `docs/CHECKPOINTS.md`, `docs/RUBRIC.md`, docstring trong `lab/src/`, helper `vi_text.py`.

**Khó khăn và quyết định:**
1. **Lưu fact có cấu trúc thay vì lưu câu nguyên văn.** Nếu lưu câu "không còn ở Đà Nẵng", câu trả lời sẽ lộ giá trị cũ và fail test correction.
2. **Summary có giới hạn (fact + trích đoạn ngắn) thay vì nối toàn bộ text cũ.** Nếu nối text, summary phình theo độ dài hội thoại và mất tác dụng giảm prompt.
3. **Chấp nhận Advanced tốn prompt hơn ở hội thoại ngắn.** Mình báo cáo trung thực số liệu này thay vì chỉnh ngưỡng compact riêng cho benchmark.
