# LLM Wiki 

[![License](https://img.shields.io/badge/license-Apache%202.0-green)](https://opensource.org/licenses/Apache-2.0)

Customized fork of the LLM Wiki project. This repository is focused on running a private, self-hosted knowledge wiki powered by LLM + MCP, with your own Supabase and S3-compatible storage.

![LLM Wiki — compiled wiki page with citations and table of contents](wiki-page.png)

## What This Project Does

- Upload and parse source files (PDF, HTML, office docs, notes).
- Store and index knowledge in Postgres/Supabase.
- Expose MCP tools (`guide`, `search`, `read`, `write`, `delete`) for Claude.
- Generate and maintain wiki pages with citations and cross-references.

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Next.js   │────▶│   FastAPI   │────▶│  Supabase   │
│   Frontend  │     │   Backend   │     │  (Postgres) │
└─────────────┘     └──────┬──────┘     └─────────────┘
                           │
                    ┌──────┴──────┐
                    │  MCP Server │◀──── Claude
                    └─────────────┘
```

| Component | Stack | Responsibilities |
|-----------|-------|------------------|
| `web/` | Next.js, React, Tailwind | Dashboard, settings, wiki reader, KB chat UI |
| `api/` | FastAPI, asyncpg, aioboto3 | Auth, uploads, indexing, RAG/chat endpoints |
| `mcp/` | MCP SDK + Supabase OAuth | MCP tools used by Claude |
| `converter/` | FastAPI + LibreOffice | Office document conversion |
| `supabase/` | SQL migrations | Schema, RLS, FTS/usage migrations |

## Prerequisites

- Python 3.11+
- Node.js 20+
- Supabase project (cloud or local)
- S3-compatible bucket

## Local Setup

### 1) Clone and prepare environment

```bash
git clone <your-repo-url>
cd llmwiki
```

Copy and update root env file:

```bash
cp .env.example .env
```

### 2) Run database migrations

```bash
psql $DATABASE_URL -f supabase/migrations/001_initial.sql
psql $DATABASE_URL -f supabase/migrations/002_chat_fts.sql
psql $DATABASE_URL -f supabase/migrations/003_ai_usage_events.sql
```

### 3) Run API server

```bash
cd api
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

### 4) Run MCP server

```bash
cd mcp
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn server:app --reload --port 8080
```

### 5) Run web app

```bash
cd web
npm install
cp .env.example .env.local
npm run dev
```

### 6) Connect Claude to MCP (optional)

Point your Claude custom connector to:

```
http://localhost:8080/mcp
```

## Environment Variables

### API (`api/.env`)

```env
DATABASE_URL=postgresql://...
SUPABASE_URL=https://your-ref.supabase.co
SUPABASE_JWT_SECRET=
MISTRAL_API_KEY=
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
AWS_REGION=us-east-1
S3_BUCKET=your-bucket
APP_URL=http://localhost:3000
CONVERTER_URL=
```

### Web (`web/.env.local`)

```env
NEXT_PUBLIC_SUPABASE_URL=https://your-ref.supabase.co
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-anon-key
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_MCP_URL=http://localhost:8080/mcp
```

## Notes for This Fork

- This repo no longer assumes the original hosted demo flow.
- Update branding, URLs, and screenshots to match your own deployment.
- Keep secrets only in local `.env` files, never commit credentials.

## License

Apache 2.0
