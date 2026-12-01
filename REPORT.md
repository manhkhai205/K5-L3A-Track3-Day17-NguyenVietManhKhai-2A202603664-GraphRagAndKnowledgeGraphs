# Báo cáo Lab Day 17 — Agent Knowledge Base

> Sao chép tệp này thành `REPORT.md` ở gốc repo. Tối đa 4 trang. Mỗi nhận định nên dẫn về một con số hoặc một câu hỏi cụ thể (`q11`, `q14`…).

**Họ tên:** Nguyễn Viết Mạnh Khải · **MSSV:** 2A202603664 · **Provider / model:** `LLM_PROVIDER=openai` (Gemini endpoint), `MODEL_STRONG=gemini-3.8-flash`, `MODEL_FAST=gemini-3.1-flash-lite`

## 0. Đọc repo (mục 0.1)

1. **Công bằng & cộng dồn token đa luồng (`kb/llm.py`):** Cả 6 hệ thống đều gọi chung `llm.chat()` (cùng client, model `MODEL_STRONG`, `max_tokens`) và cùng prompt sinh đáp án `ANSWER_SYSTEM` trong `flat_rag.generate()`, chỉ khác phần `context`; cache hit cũng cộng lại `sec` gốc. Trong `llm.imap()`/`pmap()`, mỗi luồng worker ghi vào biến thread-local `_local.usage` riêng rồi gộp qua `_merge(parent, child)` dưới `_lock` về bộ đếm `Usage` của luồng gọi.
2. **Metadata trang trong `data/raw/` (`kb/crawl.py`):** Mỗi tệp gồm 7 trường front-matter (`url`, `title`, `section`, `prev`, `next`, `links`, `symbols`), kèm `slug` và thân `markdown`. `prev/next` và `links` dùng cho `tool_follow_links` (Part 3) và cạnh `NEXT`/`LINKS_TO` lớp deterministic (Part 5); `symbols` dùng để thống kê Part 1 và tạo cạnh `MENTIONS`/`MEMBER_OF` → `RELATED` (Part 5–6).
3. **Các loại câu hỏi trong `data/questions.json`:** 25 câu thuộc 6 nhóm — `single_hop` (13), `multi_hop` (4), `cross_component` (3), `aggregation` (2), `unanswerable` (2), `conflict` (1). Dự đoán ban đầu: `flat` RAG sẽ yếu ở `conflict` (`q11`), `multi_hop` (`q18`) và `cross_component` (`q09`, `q10`) vì bằng chứng rải nhiều trang/section; đối chiếu mục 7 cho thấy dự đoán đúng ở `q11` (0,5) và `q18` (0,5), nhưng `flat` vẫn đạt 100% ở `cross_component`.

## 1. Khám phá corpus

Tổng cộng **110 trang** (443.612 ký tự markdown, trung vị 2.841 ký tự/trang, trung bình 4.033 ký tự/trang, 347 liên kết nội bộ ≈ 3,15 link/trang):

| Section          | Số trang | Section          | Số trang |
| ---------------- | -------: | ---------------- | -------: |
| `timeline-js`    |       24 | `best-practices` |        7 |
| `timeline-react` |       21 | `integrations`   |        6 |
| `examples`       |       13 | `about`          |        5 |
| `features`       |       12 | `graph-nexus`    |        3 |
| `installing`     |       10 | `site`           |        1 |
| `basics`         |        8 | **Tổng**         |  **110** |

- **Trang dài nhất / ngắn nhất:** Dài nhất là `graph-nexus-timeline-js-api` (**41.246 ký tự** / 6.357 từ; kế tiếp `graph-nexus-timeline-react-api` 34.757 ký tự và `graph-nexus-api` 19.027 ký tự). Ngắn nhất là `examples-teammessages` (**105 ký tự** / 19 từ); nếu bỏ nhóm demo `examples`, trang tài liệu ngắn nhất là `graph-nexus-timeline-js-updating` (**249 ký tự**).
- **Số cặp gần trùng:** **16 cặp** khác section có Jaccard shingle 5 từ ≥ 0,5 — toàn bộ là cặp `timeline-js-*` ↔ `timeline-react-*` với Jaccard từ **0,523** (`handling-events`) đến **0,978** (`handling-time`) và **0,967** (`time-zones`). (Ngoài ra còn 1 cặp cùng section trong `installing` vượt 0,5 là `using-graph-nexus-with-react` ↔ `using-graph-nexus-with-vue`, Jaccard = 0,568.)
- **Top API symbol** (theo số trang chứa trong metadata `symbols`; 266 symbol duy nhất trên 34/110 trang): `Chart.load` (12 trang), `Chart.layout` (10), `Chart.foreground` (8), `Chart.expand` / `Chart.merge` / `Chart.options` / `Chart.setProperties` / `Graph.neighbours` (cùng 6), `Chart.export` / `Chart.filter` / `Chart.getItem` / `Chart.serialize` / `Chart.show` / `GraphNexus.create` / `TimeBarEvents` (cùng 5).

**Nhận xét:** Corpus này gây khó cho chunk-level retrieval vì bốn đặc điểm cấu trúc rõ rệt. Thứ nhất, **trùng lặp nặng giữa hai nhánh framework** (16 cặp `timeline-js-*` ↔ `timeline-react-*` có Jaccard 0,523–0,978, cộng thêm các trang cài đặt cùng khuôn) làm các chunk gần giống hệt nhau chiếm hết top-k và đẩy mất bằng chứng bổ sung (ví dụ liên quan `q14`). Thứ hai, **thông tin rải rác qua nhiều trang liên kết chéo** (347 internal links), khiến các câu hỏi suy luận nhiều bước hoặc giao thoa tính năng như `q06` (`self-links` + `graph-centrality`), `q09`/`q10` (`combos`/`3d-view` + `map-mode`) hay `q18` (`deprecation-process` + `installing-upgrading`) dễ bị thiếu nửa ngữ cảnh nếu chỉ lấy độc lập vài chunk. Thứ ba, **mâu thuẫn trực tiếp giữa các trang khác section** — điển hình ở `q11`, `graph-nexus-features-pdf-export` ghi _"None. The PDF writer is built into Nexus"_ trong khi `graph-nexus-about-security`, `graph-nexus-integrations-third-party-libraries` và `graph-nexus-installing-upgrading` lại nêu cần `PDFKit`/`SVG-to-PDFKit` — khiến flat chunk retrieval thường chỉ kéo trang khớp từ khoá mạnh nhất và bỏ sót phía đối lập. Cuối cùng, **độ dài trang chênh lệch tới ~393 lần** (105 vs 41.246 ký tự) kèm mật độ mã nguồn/API hub cao (`Chart.load` trên 12 trang, `Chart.layout` trên 10 trang) làm cách cắt chunk cố định dễ làm mất tiêu đề ngữ cảnh hoặc lẫn các mục API tương tự.

## 2. Chunking, BM25, flat RAG

So sánh BM25 top-6 trên 8 câu hỏi tiêu biểu (và tổng hợp toàn bộ 23 câu có gold page trong `data/questions.json`, `EMBED_MODEL=""`):

| Câu hỏi | Gold page | `fixed` top-6 có gold? | `heading` top-6 có gold? |
| --- | --- | --- | --- |
| `q01` (single_hop) | `integrations-webgl` | Có (1/1, #1) | Có (1/1, #1 — đúng mục *How to check…*) |
| `q06` (multi_hop) | `self-links`, `graph-centrality` | Đủ (2/2, #2, #3) | Đủ (2/2, **#1, #2**) |
| `q09` (cross_comp) | `map-mode`, `combos` | Thiếu (1/2, `map-mode` #2) | Thiếu (1/2, `map-mode` **#1**) |
| `q10` (cross_comp) | `3d-view`, `map-mode` | Thiếu (1/2, `3d-view` #3) | Thiếu (1/2, `3d-view` **#1**) |
| `q11` (conflict) | `pdf-export`, `security`, `third-party-libraries` | Thiếu (2/3, **mất `pdf-export`**) | **Đủ (3/3, #1, #2, #6)** |
| `q13` (single_hop) | `timeline-js-migration` | Có (1/1, #2) | Có (1/1, **#1**) |
| `q17` (multi_hop) | `aggregate-links`, `alpha-beta-features` | Đủ (2/2, #1, #4) | Đủ (2/2, **#1, #2**) |
| `q18` (multi_hop) | `deprecation-process`, `installing-upgrading` | Thiếu (1/2, thiếu `upgrading`) | Thiếu (1/2, thiếu `upgrading`) |

- **Tổng hợp 23 câu có gold:** `heading` (798 chunk, trung vị 393 ký tự) vượt `fixed` (499 chunk, trung vị 1.200 ký tự) trên cả recall trung bình (**0,935** vs 0,920; đủ toàn bộ gold **20/23** vs 19/23), thứ hạng đầu tiên (**MRR@6 = 0,946** vs 0,862), đồng thời giảm ~43% ngữ cảnh (**972** vs 1.717 token/câu theo `approx_tokens`). Tuy vậy, các câu multi-hop/cross-component như `q09`, `q10`, `q18` vẫn thiếu trang thứ hai ở cả hai chiến lược.
- **Vì sao breadcrumb và tokenizer tách `camelCase` giúp BM25?** (1) **Breadcrumb** (`Title > H2 > H3`) gắn lại ngữ cảnh trang và mục cha vào đầu mỗi chunk nhỏ; nhờ đó những mục con không lặp lại tên chủ đề (như `PDF Export > Introduction` ở `q11`, `3D View > Limitations` ở `q10`, `Map Mode > Special behaviour` ở `q09`) vẫn khớp đồng thời từ khóa chủ đề lẫn chi tiết mà không bị phạt nặng bởi chuẩn hóa độ dài `|D|/avgdl`. (2) **Tokenizer tách `camelCase` và `dotted.names`** (`GraphNexus.webGLSupport()` → `graphnexus.webglsupport`, `graphnexus`, `webglsupport`, `graph`, `nexus`, `web`, `gl`, `support`) thu hẹp độ lệch từ vựng giữa câu hỏi ngôn ngữ tự nhiên (*"WebGL support"*, *"self links"*) và tên ký hiệu API (`webGLSupport`, `selfLinks`), đồng thời vẫn giữ nguyên token đầy đủ (IDF cao) khi truy vấn gọi đích danh tên hàm (`chart.getAggregateInfo`, `chart.serialize`).

## 3. Agentic loop

| Câu | Số bước | Chuỗi hành động | Dừng vì |
| --- | --- | --- | --- |
| `q01` (dừng ngay bước 1) | 1 | `answer(...)` (`sufficient=True`, +0) | Judge chọn `answer` ngay bước 1 (cũng như cả 10 câu có gold đã thử; riêng `q11` dừng ở bước 1 dù top-4 thiếu `pdf-export`) |
| `q24` (đa bước; ghi chú `follow_links`) | 3 | `search("Graph Nexus commercial license pricing")` (+3) → `search("Graph Nexus commercial pricing page")` (+4) → `answer("")` (`sufficient=False`) | Không câu nào trong 12 câu thử nghiệm kích hoạt `follow_links` (judge đều giải quyết hoặc dừng bằng `search`/`open_page`/`answer`); `q24` dừng ở bước 3 khi judge kết luận thiếu bằng chứng và từ chối trả lời |
| `q25` (unanswerable) | 4 | `search("...Svelte installation")` (+4) → `search("...Svelte framework integration")` (+3) → `search("...Svelte support")` (+4) → `open_page("graph-nexus-installing-installing-graph-nexus")` (+1) | Hết `max_steps=4` (`sufficient=False`), selective generation trả lời *"The documentation does not cover this."* |

- **Agentic tốn thêm bao nhiêu lời gọi LLM / token so với flat?** Về lý thuyết, `agentic` tốn thêm $S \in [1, 4]$ lời gọi `fast` (`judge`) trước 1 lời gọi `strong` sinh đáp án (tổng $S+1$ lời gọi vs `1` của `flat`). Đo thực tế trên 12 câu (`q01, q04, q06, q09, q10, q11, q14, q17, q18, q23, q24, q25`): `agentic` tốn trung bình **2,42** lời gọi/câu (**+1,42** call `fast`), **2.460,2** token vào (`fast` 1.508,9 + `strong` 951,3) và **126,8** token ra (`fast` 70,6 + `strong` 56,2), so với `flat` là **1,00** call, **1.014,8** token vào và **57,2** token ra — tức tăng **+1.445,4 token vào (+142%)**, **+69,6 token ra**, chi phí **0,00141 vs 0,00098 USD/câu** (**1,44×**; ở câu lặp 3–4 bước như `q24`/`q25` tăng lên 4–5 call và ~6.600–6.800 input tokens).

## 4. Compiled wiki

- **Dòng `CONFLICT:` tìm được (trích nguyên văn từ `data/wiki/_lint.md`) và kiểm tra trên trang gốc:**
  > `CONFLICT: PDF chart export requires the PDFKit library and optional SVG-to-PDFKit plugin [graph-nexus-about-security] [graph-nexus-integrations-third-party-libraries] vs PDF export requires no external dependencies [graph-nexus-features-pdf-export].`
  (Trong tổng số 21 dòng trong `_lint.md`, chủ đề `export` cũng ghi nhận cặp mâu thuẫn này.) **Kiểm tra trang gốc:** đúng là mâu thuẫn thật — `graph-nexus-features-pdf-export.md` (mục *Dependencies*) khẳng định *"None. The PDF writer is built into Nexus, so there is nothing extra to install, import or load with a script tag."*, trong khi `graph-nexus-about-security.md` ghi *"Using PDF chart export requires importing PDFKit and optionally SVG-to-PDFKit as third-party plugins."* và `graph-nexus-integrations-third-party-libraries.md` ghi *"PDF export uses PDFKit and can also use SVG-to-PDFKit."* (trang `graph-nexus-installing-upgrading.md` cũng liệt kê `pdfkit.standalone.*` là bắt buộc). Ngoài ra wiki còn phát hiện nhiều mâu thuẫn thật khác (như yêu cầu obfuscation/source map giữa `best-practices-obfuscation-requirements` vs `timeline-js-obfuscation-requirements`, hoặc `default` renderer `'auto'` vs WebGL), bên cạnh một số cảnh báo do ngữ cảnh hẹp (ví dụ `combos`: lens vs grid thực chất áp dụng cho hình dạng combo khác nhau).
- **Chi phí index wiki (`out/index_costs.json`):** **132 lời gọi** (110 `fast` + 22 `strong` biên dịch 22 trang chủ đề, loại **16** bản gần trùng), **202.599** token vào / **48.762** token ra, thời gian LLM **781,4 s**, tổng chi phí **0,2152 USD**. Khi thử `--ask "Does PDF export need a third-party library?"`, wiki trả lời nêu rõ cả hai phía mâu thuẫn kèm trích dẫn nguồn.

## 5. Knowledge graph

Tổng cộng **732 node** (`deterministic`: 398; `llm`: 334) và **2.942 cạnh** (`deterministic`: 1.242; `llm`: 521; `derived`: 1.179). Chi phí index (`out/index_costs.json`): **110 calls**, **127.634** token vào / **42.645** token ra, **2.275,6 s**, **0,2556 USD** (`kb.viz --entity "map mode"` xuất `out/graph.html` gồm 170 node, 564 cạnh).

| Loại node | SL | Lớp | Quan hệ | SL | Lớp |
| --- | ---: | --- | --- | ---: | --- |
| `Symbol` / `Page` / `Section` / `Object` | 266 / 110 / 11 / 11 | deterministic | `MENTIONS` / `LINKS_TO` / `MEMBER_OF` / `IN_SECTION` / `NEXT` | 434 / 347 / 256 / 110 / 95 | deterministic |
| `Option` / `Feature` / `Method` / `Value` | 116 / 71 / 43 / 29 | llm | `CONFIGURED_BY` / `PART_OF` / `REQUIRES` / `DEFAULT_IS` | 201 / 106 / 64 / 53 | llm |
| `Event` / `Library` / `Component` / `Mode` | 28 / 28 / 11 / 8 | llm | `ALTERNATIVE_TO` / `IGNORES` / `INCOMPATIBLE_WITH` / `REPLACED_BY` | 39 / 22 / 19 / 17 | llm |
| **Tổng node** | **732** | — | `MENTIONED_IN` / `RELATED` (**Tổng cạnh: 2.942**) | 677 / 502 | derived |

- **Tỉ lệ triple bị loại:** sai ontology **0,57%** (`3/524`, đều là self-loop cùng `canon(head)==canon(tail)` trên `timeline-react-*`), sai evidence **0,00%** (`0/524`), giữ lại **521/524 (99,43%)**.
- **3 triple hữu ích nhất:** (1) `3D view -[INCOMPATIBLE_WITH]-> map mode [graph-nexus-features-3d-view]` (trả lời trực tiếp `q10`); (2) `PDF chart export -[REQUIRES]-> PDFKit [graph-nexus-about-security]` (nối chéo ràng buộc thư viện cho `q11`); (3) `pageRank -[IGNORES]-> Self Links [graph-nexus-features-self-links]` (nối trực tiếp `self-links` sang độ đo centrality ở `q06`).
- **1 triple sai lọt qua bộ lọc, và vì sao lọt:** `groupBy (Option) -[REQUIRES]-> data (Option) [graph-nexus-timeline-js-entities]` với evidence `"The \"season\" and \"classification\" are set within the data object for each entity"`. Thực tế `groupBy` được khai báo trong `entityType`, còn đoạn trích chỉ mô tả nơi đặt giá trị trên từng entity chứ không nhắc tới `groupBy` hay quan hệ bắt buộc `REQUIRES`; nó lọt lưới vì `Option`/`REQUIRES` hợp ontology và chuỗi trích dẫn xuất hiện nguyên văn trên trang, trong khi `evidence_ok` không kiểm tra câu trích có chứa `head` hay chứng minh đúng quan hệ.

## 6. GraphRAG

- **`q11` (`Does PDF export in Nexus require any third-party library?`):** Subgraph (`HUB_DEGREE=40`, 6 seed gồm `ent:pdf export`, `ent:export`, `ent:nexus`, `third-party-libraries`, `about-security`, `basics-architecture`) phủ **109 node / 254 cạnh / 39 trang** — có đủ cả 3 trang gold (`pdf-export`, `about-security`, `third-party-libraries`) lẫn `installing-upgrading`. Tuy nhiên khi `textualize` chọn `MAX_PAGES=6`, chỉ giữ `pdf-export`, `chart-export`, `graph-nexus`, `map-mode`, `api`, `upgrading` (đẩy `about-security` và `third-party-libraries` khỏi phần passage; `Knowledge graph facts` có `REQUIRES PDFKit`, nhưng `pdf-export` không có triple phủ định và passage của nó lại trúng `#0 Introduction` thay vì `#1 Dependencies`). Kết quả `graph`, `hybrid` và `flat` (top-6 có đủ 3 slug gold nhưng cũng chỉ lấy `pdf-export#0`) đều chọn phía *"cần PDFKit"* và đạt `0,5`.
- **Bỏ hub cut-off (`HUB_DEGREE=40` → `10^9`):** Đồ thị có 23 hub bậc > 40 (lớn nhất `page:graph-nexus-api-signatures` bậc 186, `combos` 118, `map-mode` 114, `api` 89, `graph-nexus` 79). Bỏ hub cut-off khiến `q11` phình từ **109 → 245 node**, **254 → 556 cạnh**, **39 → 96/110 trang (87% corpus)**, context tăng `2.761 → 2.946` token; trên `q10` phình từ **204 → 503 node**, **524 → 1.265 cạnh**, **87 → 105/110 trang (95% corpus)**. Việc duyệt tràn qua hub không cải thiện chất lượng câu trả lời mà chỉ tăng nhiễu và đẩy trang quan trọng ra khỏi top-6.

## 7. Benchmark

Bảng chính từ `out/benchmark.md` (25 câu · `MODEL_STRONG=gemini-3.8-flash` · `MODEL_FAST=gemini-3.1-flash-lite` · judge cùng model, không tính chi phí judge):

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
| --- | --- | --- | --- | --- | --- | --- | --- |
| closed_book | 32% | 0% | 18.05 | 1.0 | 41 / 123 | 0.0005 | 0 |
| flat | 94% | 93% | 12.20 | 1.0 | 1052 / 79 | 0.0011 | 0 |
| agentic | 96% | 92% | 11.66 | 2.3 | 2292 / 130 | 0.0014 | 0 |
| wiki | 56% | 98% | 11.56 | 1.0 | 2428 / 58 | 0.0020 | 0 |
| graph | 66% | 70% | 7.89 | 1.0 | 2937 / 47 | 0.0024 | 0 |
| hybrid | 88% | 98% | 7.27 | 1.0 | 3179 / 69 | 0.0026 | 0 |

Accuracy theo loại câu: `single_hop` (n=13) `flat`/`agentic` **100%** · `hybrid` 88% · `graph` 77% · `wiki` 38%; `multi_hop` (n=4) `flat`/`agentic`/`hybrid` **88%** · `wiki` 75% · `graph` 25%; `cross_component` (n=3) `flat`/`agentic`/`hybrid` **100%** · `wiki`/`graph` 67%; `aggregation` (n=2) `agentic` **100%** · `flat`/`hybrid` 75% · `wiki`/`graph` 50%; `conflict` (n=1) `wiki` **100%** · `flat`/`agentic`/`graph`/`hybrid` 50%; `unanswerable` (n=2) cả 5 hệ thống retrieval **100%** vs `closed_book` 0%.

1. **Hệ thống thắng ở từng loại câu:** `agentic` đứng đầu chung (**96%**), bám sát là `flat` (**94%**). `flat`/`agentic` thắng tuyệt đối ở `single_hop` (100%) nhờ `heading_chunks` giữ nguyên chi tiết kỹ thuật; `agentic` thắng `aggregation` (**100%** vs `flat` 75%) nhờ `q07` lấy đủ cả `Betweenness`, `PageRank` và `EigenCentrality` (1,0 vs `flat` thiếu `Betweenness` đạt 0,5). Duy nhất ở `conflict` (`q11`), `wiki` thắng **100%** vì nêu rõ mâu thuẫn `PDF export` không cần dependency vs cần `PDFKit`, trong khi `flat`/`agentic`/`graph`/`hybrid` đều chọn một phía (0,5). Ở `multi_hop` (`q18`), cả `flat`/`agentic`/`hybrid` đều dừng ở 0,5 vì thiếu chi tiết chu kỳ 1 năm của major release trên `installing-upgrading`.
2. **Recall có giải thích được accuracy không?** **Không.** `wiki` đạt recall cao nhất (**98%**) nhưng accuracy chỉ **56%**: có tới **10 câu đạt `recall=1,0` nhưng `score=0,0`** (`q03, q04, q08, q09, q12, q15, q16, q19, q21, q22`) vì quá trình tóm tắt ≤ 10 fact/trang làm rơi mất thông số cụ thể (`focal=1500` ở `q15`, `Leaflet < 1.3.4` ở `q08`, danh sách ngôn ngữ WebGL ở `q21`) dù vẫn giữ trích dẫn `[slug]`. Tương tự: `flat q11` (`recall=1,0` nhưng lấy chunk Intro thay vì Dependencies → `0,5`), `flat q07` (`recall=1,0`, thiếu chunk `Betweenness` → `0,5`), `hybrid q19` (`recall=1,0` nhưng `textualize` chỉ lấy 1 chunk khác của `installing-upgrading` và nhánh hybrid bỏ qua trùng trang → `0,0`). Ngược lại, `flat`/`agentic` ở `q09`/`q10` đạt `recall=0,5` vẫn ghi `1,0` vì một trang đơn chứa đủ đáp án.
3. **Điểm hoà vốn của wiki / graph:** Với $N = \frac{\text{Cost}_{\text{index}}}{\text{Cost}_{\text{baseline/q}} - \text{Cost}_{\text{sys/q}}}$, chi phí index `wiki` = **0,2152 USD**, `graph` = **0,2556 USD**, nhưng chi phí mỗi truy vấn của `wiki` (**0,00204 USD/câu**), `graph` (**0,00238 USD/câu**) và `hybrid` (**0,00264 USD/câu**) đều **cao hơn** cả `flat` (**0,00109 USD/câu**) lẫn `agentic` (**0,00140 USD/câu**) do ngữ cảnh dài hơn 2,3–3,0× (2.428–3.179 vs 1.052 token vào). Mẫu số âm nên **wiki và graph không bao giờ hoà vốn về chi phí token**; giá trị nằm ở tính năng phụ (như lint mâu thuẫn của wiki).
4. **Kiểm tra tay 5 câu của judge & bootstrap CI 95%:** Kiểm tra tay 5 mẫu (`flat q07`=0,5; `wiki q04`=0,0; `wiki q11`=1,0; `graph q03`=0,5; `hybrid q19`=0,0): **đồng ý 5/5 (100%)** với judge. Dùng chung `gemini-3.8-flash` làm judge và generator có nguy cơ *self-preference bias* (Panickssery et al., 2024) và *verbosity bias* (Zheng et al., 2023). Bootstrap 1.000 lần (`seed=42`, $n=25$): `agentic - flat` = **+2,0 đ%** (`[0,0; +6,0]`, chứa 0), `hybrid - flat` = **−6,0 đ%** (`[−16,0; 0,0]`, chứa 0), `agentic - hybrid` = **+8,0 đ%** (`[0,0; +18,0]`, chứa 0) → chưa đủ bằng chứng phân tách nhóm top; ngược lại `wiki - flat` = **−38,0 đ%** (`[−56,0; −16,0]`), `graph - flat` = **−28,0 đ%** (`[−46,0; −12,0]`) và `hybrid - graph` = **+22,0 đ%** (`[+8,0; +38,0]`) đều **không chứa 0**, xác nhận `flat`/`hybrid` vượt rõ `graph` và `wiki`.

**Giới hạn của kết quả:** Cỡ mẫu nhỏ (25 câu, riêng `conflict` $n=1$ và `aggregation` $n=2$), chạy 1 lần duy nhất (cache cố định), judge cùng model với generator; giá token `.env` (`0,75/3,75` USD/1M `strong`, `0,25/1,50` `fast`) phản ánh đơn giá Gemini Flash nhưng endpoint OpenAI-compatible không tính thinking tokens ẩn vào `completion_tokens`, nên chi phí thực có thể nhỉnh hơn bảng báo.

## 8. Khuyến nghị

> _"Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn `flat` RAG (dùng `heading_chunks` và BM25 tách `camelCase`) làm hệ thống mặc định, kết hợp `agentic` cho các truy vấn nhiều vế hoặc tổng hợp và chạy `compiled wiki` định kỳ như bộ kiểm tra mâu thuẫn tài liệu, vì số liệu mục 7 cho thấy `flat` đạt tới 94% accuracy với chi phí chỉ 0,0011 USD/câu và 0 USD index, `agentic` nâng độ chính xác lên 96% (đạt 100% ở `aggregation` với 0,0014 USD/câu), còn `graph`/`hybrid` tốn 0,2556 USD index cùng 0,0024–0,0026 USD/câu nhưng không vượt được `flat` trên corpus ~110 trang. Riêng `compiled wiki` dù giảm chi tiết kỹ thuật (56% accuracy) lại là hệ thống duy nhất bắt trọn mâu thuẫn chéo giữa các trang (`q11`: 100%), rất phù hợp để kiểm lỗi chất lượng tài liệu trước khi phát hành."_
