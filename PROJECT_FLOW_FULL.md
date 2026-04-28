# Tai Lieu Luong Xu Ly Toan Du An LLM Wiki (Chi Tiet)

Cap nhat theo codebase hien tai tai thoi diem: 2026-04-12.

Tai lieu nay mo ta chi tiet:
- Kien truc tong the.
- Luong upload -> OCR/parse -> chunk -> luu DB.
- Luong RAG Chat (search + streaming SSE).
- Luong File-back (turn chat thanh note wiki).
- Vi tri va noi dung prompt hien tai.
- Loai file duoc ho tro.
- Cac endpoint API/MCP.
- Cac huong mo rong (bao gom multi-user cung 1 wiki).

---

## 1) Tong quan kien truc

He thong gom 5 khoi chinh:

1. `web/` (Next.js, React): UI wiki + viewer + chatbox + upload.
2. `api/` (FastAPI): auth, upload TUS, xu ly tai lieu, chunking, RAG chat, file-back.
3. `mcp/` (FastMCP): bo tool cho Claude/Cursor (guide/search/read/write/delete).
4. `converter/` (FastAPI + LibreOffice): convert office file -> PDF (service tach rieng, tuy chon).
5. Supabase Postgres + S3-compatible storage.

### So do luong tong quan

```mermaid
flowchart LR
  U["User (Web)"] --> W["Next.js Frontend (web/)"]
  W --> A["FastAPI API (api/)"]
  A --> DB["PostgreSQL (Supabase)"]
  A --> S3["S3 Object Storage"]
  A --> LLM["LLM Providers (Gemini/OpenAI/Anthropic)"]

  C["Claude/Cursor"] --> MCP["MCP Server (mcp/)"]
  MCP --> DB
  MCP --> S3

  A --> CV["Converter (converter/) (optional)"]
  CV --> S3
```

---

## 2) Cau truc thu muc quan trong

### Backend API
- `api/main.py`: khoi tao app, pool DB, OCR service, register routes.
- `api/config.py`: doc env va config toan bo backend.
- `api/auth.py`: verify JWT Supabase (JWKS).
- `api/deps.py`: dependency injection (`pool`, `user_id`, `ScopedDB`).
- `api/scoped_db.py`: wrapper query co RLS cho read routes.
- `api/routes/documents.py`: CRUD documents/note + file-back.
- `api/routes/chat.py`: `/v1/chat/search`, `/v1/chat/completions` (SSE).
- `api/services/chat_rag.py`: retrieval chunks bang Postgres FTS + fallback.
- `api/services/chat_llm.py`: stream den Gemini/OpenAI/Anthropic + fallback provider.
- `api/services/ocr.py`: xu ly PDF/Office/Image/HTML/Spreadsheet.
- `api/services/chunker.py`: chunk text/pages va luu `document_chunks`.
- `api/infra/tus.py`: resumable upload theo TUS protocol.

### Frontend
- `web/src/components/kb/KBDetail.tsx`: man hinh wiki chinh, upload, viewer, chatbox.
- `web/src/components/kb/KBChatbox.tsx`: giao dien chat RAG + file-back buttons.
- `web/src/components/kb/KBSidenav.tsx`: tree wiki/sources + rename/delete/move.
- `web/src/components/wiki/WikiContent.tsx`: render markdown, toc, citation popover.
- `web/src/components/editor/NoteEditor.tsx`: editor note/wiki markdown autosave.
- `web/src/lib/api.ts`: helper API json + parser SSE.
- `web/src/hooks/useKBDocuments.ts`: subscribe documents realtime qua Supabase channel.

### MCP
- `mcp/server.py`: MCP HTTP server (co OAuth verifier).
- `mcp/local_server.py`: MCP local stdio (bypass auth qua `SUPAVAULT_USER_ID`).
- `mcp/tools/*.py`: `guide`, `search`, `read`, `write`, `delete`.

### Database migrations
- `supabase/migrations/001_initial.sql`: schema chinh + indexes + RLS + triggers.
- `supabase/migrations/002_chat_fts.sql`: GIN index phuc vu chat FTS.

---

## 3) Auth, RLS, va permission model

## 3.1 Web auth
- Web dung Supabase Auth (email/pass + Google OAuth).
- Middleware web (`web/src/middleware.ts`) goi `updateSession` de redirect:
  - chua login -> `/login`
  - da login vao `/`/`/login`/`/signup` -> `/wikis`

## 3.2 API auth
- API yeu cau header `Authorization: Bearer <token>`.
- `api/auth.py` verify JWT qua Supabase JWKS endpoint:
  - `audience="authenticated"`
  - lay `sub` lam `user_id`.

## 3.3 RLS va write strategy
- Read routes dung `ScopedDB` + `SET LOCAL ROLE authenticated` + `request.jwt.claims`.
- Write routes dung pool service role + check ownership explicit (`user_id`).
- Soft delete document = `archived=true` (khong xoa hard data ngay).

---

## 4) Luong upload va xu ly tai lieu

## 4.1 Hai duong ingest tu frontend

1. Van ban note (`.md`, `.txt`)
- Frontend (`KBDetail.uploadFiles`) doc text file.
- Goi `POST /v1/knowledge-bases/{kb_id}/documents/note`.
- Backend tao document `file_type='md'`, status `ready`, chunk ngay.

2. Binary/office/image/html/sheet
- Frontend goi TUS endpoint `POST/HEAD/PATCH /v1/uploads...`.
- Backend finalize upload, luu source len S3, insert `documents.status='pending'`.
- OCR/background processor xu ly de dua ve `ready`.

## 4.2 TUS workflow (chi tiet)

Code: `api/infra/tus.py`

- `OPTIONS /v1/uploads`
  - khai bao `Tus-Version=1.0.0`, max size, extension.
- `POST /v1/uploads`
  - nhan `Upload-Length`.
  - nhan metadata base64: `filename`, `knowledge_base_id`.
  - validate extension + ownership KB + quota storage.
  - tao upload session in-memory (`_uploads`) + temp file.
- `HEAD /v1/uploads/{upload_id}`
  - tra `Upload-Offset`.
- `PATCH /v1/uploads/{upload_id}`
  - append bytes theo offset.
  - khi du length -> `_finalize()`:
    - upload temp file len S3 key `user_id/document_id/source.ext`.
    - insert `documents` (`pending`).
    - enqueue `ocr_service.process_document(...)`.

## 4.3 Loai file TUS duoc chap nhan (backend hard check)

Tu `ALLOWED_EXTENSIONS`:
- PDF: `.pdf`
- Office: `.pptx`, `.ppt`, `.docx`, `.doc`
- Image: `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`
- Spreadsheet: `.xlsx`, `.xls`, `.csv`
- HTML: `.html`, `.htm`

Gioi han:
- `MAX_SIZE` upload TUS: 100 MB/file.

## 4.4 OCR/parse pipeline theo tung file type

Code: `api/services/ocr.py`

1. PDF
- Neu `PDF_BACKEND=mistral`:
  - goi Mistral OCR API (`mistral-ocr-latest`), co retry.
- Neu mac dinh `pdf_oxide`:
  - extract markdown theo page local.

2. Office (`pptx/ppt/docx/doc`)
- Convert sang PDF:
  - uu tien `CONVERTER_URL` (service rieng).
  - fallback LibreOffice local.
- Sau do xu ly nhu PDF.

3. Image (`png/jpg/jpeg/webp/gif`)
- Khong OCR text hien tai.
- Danh dau `ready`, `page_count=1`, parser=`native`.

4. HTML (`html/htm`)
- Parse qua `api/html_parser/`.
- Tao markdown content + luu `tagged.html` len S3.
- Chunk markdown.

5. Spreadsheet (`xlsx/xls/csv`)
- Parse sheet thanh markdown table.
- Moi sheet thanh 1 "page" trong `document_pages`.
- Tao `content` tong hop + chunk.

## 4.5 Chunking logic hien tai

Code: `api/services/chunker.py`

- Mac dinh:
  - `CHUNK_SIZE=512` (token estimate, rough).
  - `CHUNK_OVERLAP=128`.
  - `MIN_CHUNK_TOKENS=32`.
- Token estimate: `len(text)//4`.
- Co tracking breadcrumb tu markdown headings (`#..######`) vao `header_breadcrumb`.
- Moi lan sync chunk:
  - xoa chunk cu theo `document_id`.
  - insert chunk moi (`document_chunks`).

## 4.6 Quota va gioi han

Tu `api/config.py` + `ocr.py` + `tus.py`:

- User-level:
  - `QUOTA_MAX_PAGES=500`
  - `QUOTA_MAX_STORAGE_BYTES=1_073_741_824` (1GB)
  - lay override tu bang `users.page_limit`, `users.storage_limit_bytes`.
- Per-doc:
  - `QUOTA_MAX_PAGES_PER_DOC=300`
- Global:
  - `GLOBAL_OCR_ENABLED`
  - `GLOBAL_MAX_PAGES`
  - `GLOBAL_MAX_USERS`

---

## 5) RAG Chat flow (Phase 1)

## 5.1 Endpoint search chunks

Code: `api/routes/chat.py` -> `POST /v1/chat/search`

Input:
- `knowledge_base_id`
- `query`
- `top_k` (default 8, max 20)
- `include_wiki` (default true)

Flow:
1. Check KB ownership (`verify_kb_access`).
2. Goi `search_relevant_chunks(...)` trong `chat_rag.py`.
3. Tra danh sach chunks co score + metadata source.

## 5.2 Retrieval engine hien tai

Code: `api/services/chat_rag.py`

Thu tu fallback:
1. Full-text search `plainto_tsquery('simple', query)` tren:
   - chunk content + header breadcrumb (weight B/C)
   - title document (weight A bonus)
2. Neu khong co ket qua:
   - `to_tsquery` voi term prefix (`term:*`) sau khi loai stopwords.
3. Neu van khong co:
   - `ILIKE` fallback (content/title).
4. Neu chunk-level van khong co:
   - query tren `documents.content` roi cat snippet quanh query.

Co `include_wiki=false` de loai bo path `/wiki/%`.

## 5.3 Endpoint completions SSE

Code: `api/routes/chat.py` -> `POST /v1/chat/completions`

Input chinh:
- `question`
- `history[]`
- `context_chunks[]` (co the tu frontend truyen vao)
- `top_k`, `include_wiki`
- `provider/model/temperature/max_tokens`

Default hien tai:
- `top_k=8`
- `temperature=0.3`
- `max_tokens=2200`

Neu client khong truyen `context_chunks`, backend se tu search.

## 5.4 Prompt hien tai (quan trong)

### 1) System prompt chat
Vi tri: `api/routes/chat.py` -> `_system_prompt()`

Noi dung:
- tro ly LLM Wiki assistant.
- phai grounded vao context chunks.
- uu tien tra loi day du, khong one-liner.
- khong bia fact/citation.

### 2) User prompt wrapper cho moi turn
Vi tri: `api/routes/chat.py` -> `_build_chat_messages()`

Backend dong goi:
- block "Context you must use" (tat ca chunks [1], [2], ...).
- block "User question".
- Instructions:
  - factual claims chi duoc dua tren context.
  - neu thieu context phai noi ro thieu gi.
  - cite theo [1], [2], ...
  - tra loi co chieu sau, co reasoning/tradeoff/implication.
  - chi ngan gon neu user yeu cau.
  - tra loi cung ngon ngu user.

## 5.5 Provider fallback order

Code: `api/services/chat_llm.py`

- Alias:
  - `chatgpt` -> `openai`
  - `claude` -> `anthropic`
- `auto` order: `gemini -> openai -> anthropic`.
- Neu provider dau loi (va chua emit token) thi fallback provider sau.

Key env:
- `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-2.5-flash`)
- `OPENAI_API_KEY`, `OPENAI_MODEL` (default `gpt-4.1-mini`)
- `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` (default `claude-3-5-sonnet-latest`)

## 5.6 Streaming format SSE

Backend phat events:
- `event: meta` (references)
- `event: token` (text delta)
- `event: error` (provider/stream error)
- `event: done` (answer full + references)

Frontend parse SSE:
- `web/src/lib/api.ts` -> `apiStreamSSE(...)`

## 5.7 Frontend chatbox flow

Code: `web/src/components/kb/KBChatbox.tsx`

Khi user send:
1. Goi `/v1/chat/search` lay top 8 chunks.
2. Goi `/v1/chat/completions` (SSE).
3. Render token real-time.
4. Render references theo `[index] filename`.
5. Cho click reference de nhay source viewer.

---

## 6) File-back loop (Phase 2)

## 6.1 Frontend

Tren bong bong assistant co 2 nut:
- `Mo rong thanh Wiki` (mode=`expand`)
- `Luu Insight` (mode=`save`)

Code: `KBChatbox.handleFileBack(...)`

Payload den backend:
- `knowledge_base_id`
- `insight` (noi dung assistant)
- `title` (rut gon tu dong)
- `path` mac dinh `/wiki/insights/`
- `chat_messages` (chi gui trong mode expand)
- `references`

## 6.2 Backend endpoint file-back

Code: `api/routes/documents.py` -> `POST /v1/documents/file-back`

Xu ly:
1. Check insight (tu field `insight` hoac assistant message gan nhat).
2. Tao title/filename (slug, auto `.md`).
3. Build markdown:
   - frontmatter (`title`, `tags`, `date`)
   - `## Insight`
   - `## Chat Context` (toi da 8 messages gan nhat neu co)
   - `## References`
4. Goi chung `_create_note_document(...)`.
5. Ham nay insert `documents` + chunk ngay.

=> Insight moi vao DB va se duoc retrieve ngay trong lan chat sau.

## 6.3 Delete insight/source

Da ho tro tren frontend:
- Source delete: menu context source -> `DELETE /v1/documents/{doc_id}`.
- Insight/wiki page delete: context menu tren wiki tree -> cung endpoint delete tren.

Delete hien tai la soft delete (`archived=true`).

---

## 7) Prompt inventory: dang de o dau, va dang prompt nhu nao

## 7.1 Chat prompt
- File: `api/routes/chat.py`
  - `_system_prompt()`
  - `_build_chat_messages()`

## 7.2 MCP server-level instruction prompt
- File: `mcp/server.py`
- File: `mcp/local_server.py`
- `FastMCP(..., instructions=...)`
  - noi ro assistant duoc ket noi vao workspace LLM Wiki.
  - huong dan goi tool `guide` truoc.

## 7.3 MCP "guide" long prompt
- File: `mcp/tools/guide.py`
- Bien `GUIDE_TEXT` la prompt/rulebook rat dai:
  - quy tac ingest/query/lint.
  - structure wiki (`/wiki/overview.md`, `/wiki/log.md`, concepts/entities...).
  - writing standards, citations, mermaid/table requirement.

## 7.4 Prompt dang hardcode

Hien tai prompt dang hardcode trong code Python, chua tach ra:
- file config ngoai (`.yaml`, `.md` prompt templates).
- DB prompt table.

Neu muon thay doi tone/quality dong bo, nen tach prompt ve 1 module template rieng.

---

## 8) Danh sach file upload/view duoc ho tro (thuc te hien tai)

## 8.1 Upload qua Web UI

### A. Qua API note (text)
- `.md`, `.txt`
- Di theo route create note, khong qua TUS.

### B. Qua TUS + OCR pipeline
- `.pdf`
- `.pptx`, `.ppt`
- `.docx`, `.doc`
- `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`
- `.xlsx`, `.xls`, `.csv`
- `.html`, `.htm`

Luu y:
- FE input accept co `.svg`, nhung logic upload hien tai khong xu ly `.svg` qua Web UI.
- `.svg` hien tai chu yeu tao duoc qua MCP `write(command="create", title="*.svg")`.

## 8.2 Viewer ho tro tren frontend

Code: `web/src/components/kb/DocViewers.tsx`

- PDF/Office convert sang PDF -> `PdfViewer`.
- Images -> `ImageViewer`.
- HTML -> `HtmlViewer`.
- Spreadsheet/CSV -> `ContentViewer`.
- Markdown/text notes -> `NoteEditor`/`WikiContent`.

---

## 9) API route map (backend)

## 9.1 Health
- `GET /health`

## 9.2 Knowledge bases
- `GET /v1/knowledge-bases`
- `GET /v1/knowledge-bases/{kb_id}`
- `POST /v1/knowledge-bases`
- `PATCH /v1/knowledge-bases/{kb_id}`
- `DELETE /v1/knowledge-bases/{kb_id}`

## 9.3 Documents
- `GET /v1/knowledge-bases/{kb_id}/documents`
- `GET /v1/documents/{doc_id}`
- `GET /v1/documents/{doc_id}/url`
- `GET /v1/documents/{doc_id}/content`
- `POST /v1/knowledge-bases/{kb_id}/documents/note`
- `POST /v1/documents/file-back`
- `PUT /v1/documents/{doc_id}/content`
- `PATCH /v1/documents/{doc_id}`
- `POST /v1/documents/bulk-delete`
- `DELETE /v1/documents/{doc_id}`

## 9.4 Chat
- `POST /v1/chat/search`
- `POST /v1/chat/completions` (SSE)

## 9.5 Upload TUS
- `OPTIONS /v1/uploads`
- `POST /v1/uploads`
- `HEAD /v1/uploads/{upload_id}`
- `PATCH /v1/uploads/{upload_id}`

## 9.6 User/API key/usage/admin
- `GET /v1/me`
- `POST /v1/onboarding/complete`
- `GET /v1/usage`
- `GET /v1/api-keys`
- `POST /v1/api-keys`
- `DELETE /v1/api-keys/{key_id}`
- `GET /v1/admin/stats`

---

## 10) MCP tool map

Code: `mcp/tools/*.py`

- `guide`: huong dan cach dung workspace + list KBs.
- `search`: list/search files (chu yeu dua tren PGroonga cho content search).
- `read`: doc file, pages, glob batch, include images.
- `write`: create/replace/append, ho tro asset (`.svg/.csv/.json/.xml/.html`) va sync chunk.
- `delete`: archive document/wiki page (co protect `overview.md` + `log.md`).

Luu y quan trong:
- MCP `search` hien dang dung operator PGroonga (`&@~`).
- Neu DB khong co extension/index PGroonga thi tool search MCP se gap loi.
- RAG chat web khong phu thuoc PGroonga; no dung Postgres FTS (`to_tsvector`).

---

## 11) DB schema can nam

Migration: `supabase/migrations/001_initial.sql`

Bang chinh:
- `users`
- `api_keys`
- `knowledge_bases`
- `documents`
- `document_pages`
- `document_chunks`

Diem can luu y:
- `documents.status` enum: `pending|processing|ready|failed|archived`.
- `documents.archived` = soft delete flag.
- `documents.path` phan tang source (`/`) va wiki (`/wiki/...`).
- `document_chunks` unique theo `(document_id, chunk_index)`.
- Trigger tu dong:
  - tao user record khi co auth user moi.
  - set `updated_at`.
  - set slug KB.
  - set `document_number` theo KB.

Migration chat:
- `supabase/migrations/002_chat_fts.sql` tao GIN index cho chat retrieval nhanh hon.

---

## 12) Bien moi truong va thu tu doc env

## 12.1 Backend API (`api/config.py`)

`SettingsConfigDict(env_file=(".env", "../.env", "api/.env"))`

Nghia la backend doc env theo thu tu:
1. `.env` (thuong la root repo khi run tai root)
2. `../.env`
3. `api/.env`

=> Day la ly do hay bi nham giua `.env` va `.env.local`.

## 12.2 Frontend

- Web doc tu `web/.env.local` (theo Next.js convention).
- Bien can co:
  - `NEXT_PUBLIC_SUPABASE_URL`
  - `NEXT_PUBLIC_SUPABASE_ANON_KEY`
  - `NEXT_PUBLIC_API_URL`
  - `NEXT_PUBLIC_MCP_URL`

## 12.3 MCP

- `mcp/config.py` doc root `.env` (`Path(__file__).parent.parent / ".env"`).

## 12.4 Chat provider keys

- `GEMINI_API_KEY` (uu tien cao nhat khi `CHAT_PROVIDER=auto`)
- `OPENAI_API_KEY`
- `ANTHROPIC_API_KEY`

---

## 13) Cac co che moi da co trong codebase (lien quan issue truoc day)

1. Tranh trung filename khi tao note:
- API: `_ensure_unique_filename` trong `api/routes/documents.py`.
- MCP write: `_ensure_unique_note_filename` trong `mcp/tools/write.py`.

2. Tranh duplicate key React:
- Chat bubble key dung `id` ngau nhien (`KBChatbox`).
- Heading slug TOC trong `WikiContent` co co che unique (`nextUniqueSlug`).
- KBSidenav da them key co index fallback.

3. Chat tra loi sau hon:
- Prompt instruction da nhan manh "depth/reasoning/tradeoffs/implications".
- Tang defaults: `top_k=8`, `max_tokens=2200`, `temperature=0.3`.

---

## 14) Han che hien tai va rui ro can biet

1. Retrieval hien tai la lexical FTS, chua co vector embeddings cho chat.
- Co the miss y nghia dong nghia paraphrase.

2. MCP search phu thuoc PGroonga.
- Moi truong khong co PGroonga can fallback strategy hoac chuyen FTS.

3. UI accept `.svg` nhung upload path web chua xu ly svg binary qua API note/TUS.

4. Chat history hien tai theo session frontend memory.
- Chua luu persistent chat thread trong DB.

5. CORS API hien set `allow_origins=[APP_URL]`.
- Neu dung nhieu domain/stage can cap nhat.

---

## 15) Goi y mo rong tiep theo

## 15.1 Multi-user cung mot wiki (uu tien cao)

### Mo hinh du lieu de xay
- Tao `workspaces`:
  - `id`, `name`, `owner_user_id`, `created_at`.
- Tao `workspace_members`:
  - `workspace_id`, `user_id`, `role` (`owner|editor|viewer`).
- Them `knowledge_bases.workspace_id`.
- Optional: `document_locks` (soft locking khi edit).

### RLS de ho tro chia se
- Policy read/write dua tren membership role.
- `viewer`: read only.
- `editor`: create/update/delete docs, file-back.
- `owner`: full + manage members.

### Frontend de ho tro collaboration
- Workspace switcher.
- Invite member (email).
- Audit log actions.
- Presence indicator (ai dang edit page nao).

## 15.2 Nang cap retrieval
- Hybrid retrieval: FTS + embeddings + reranker.
- Query rewriting (decompose question phuc tap).
- Context compression truoc khi gui LLM.

## 15.3 Nang cap chat
- Luu thread vao DB (chat_sessions, chat_messages).
- Support follow-up mode theo thread.
- Citation verifier (check reference/claim consistency).

## 15.4 Nang cap file-back
- Them mode "auto-save after answer" co toggle.
- Them pipeline "summarize -> classify -> route to wiki path" thong minh hon.
- Them review queue truoc khi publish vao wiki.

## 15.5 Data governance
- Versioned wiki page revisions (diff view).
- Hard delete lifecycle job sau X ngay archived.
- PII redaction truoc khi gui LLM provider.

---

## 16) Checklist debug nhanh (van hanh)

1. Chat bao "No chat provider configured":
- Kiem tra key trong file env dung voi service dang run:
  - API can thay key trong env ma process `api/main.py` dang nap.
  - Restart API sau khi doi env.

2. Chat tra loi "khong co trong context":
- Kiem tra doc da `status='ready'`.
- Kiem tra `document_chunks` co data.
- Goi test `/v1/chat/search` voi query do.

3. Upload xong ma khong process:
- Kiem tra `s3_service` va `ocr_service` co duoc init trong `api/main.py`.
- Kiem tra `AWS_*`, `S3_BUCKET`.
- Kiem tra logs OCR errors trong `documents.error_message`.

4. Office file fail:
- Neu dung converter service: check `CONVERTER_URL` + `CONVERTER_SECRET`.
- Neu local convert: check LibreOffice co san.

5. MCP search loi:
- Kiem tra PGroonga extension/index neu van dung operator `&@~`.

---

## 17) Ghi chu thuc thi

- Tai lieu nay based 100% tren code hien tai trong repo.
- Neu doi prompt/route/schema, nen cap nhat file nay cung luc de giu tai lieu luon sync voi implementation.

