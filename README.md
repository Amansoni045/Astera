# Astera

Astera takes a question, searches the web, reads selected pages and writes a Markdown report with sources. You can ask follow-up questions, reopen a conversation or share a read-only link.

## How to explain it in an interview

> The Next.js app sends a question to FastAPI. Python decides whether the question needs web research. For a new topic it asks a language model for search queries, runs them in parallel and removes duplicate URLs. It ranks the results, reads up to four pages and gives the evidence to the model to write a report. The server streams progress so the user can see what is happening. Guests keep their history in the current browser tab. Signed-in users save conversations in PostgreSQL.

Start with [backend/research.py](backend/research.py). Follow the function `stream_research_pipeline` from top to bottom. Each `yield` sends one update and pauses until the caller asks for the next one. The final event contains the report.

### Trace a question through the code

| Step | File | Responsibility |
| --- | --- | --- |
| 1 | [ui/app/page.tsx](ui/app/page.tsx) | Connects the search box, sidebar and chat. |
| 2 | [ui/hooks/useConversation.ts](ui/hooks/useConversation.ts) | Starts a request, tracks progress and saves completed answers. |
| 3 | [ui/lib/api.ts](ui/lib/api.ts) | Checks server health and reads server-sent events from a POST response. |
| 4 | [api.py](api.py) | Validates input, applies [request limits](backend/limits.py) and returns JSON or a stream. |
| 5 | [backend/research.py](backend/research.py) | Chooses a direct reply, cached answer, follow-up or full search. |
| 6 | [backend/sources.py](backend/sources.py) | Searches Tavily, ranks unique URLs, reads pages and limits the evidence sent to the model. |
| 7 | [backend/providers.py](backend/providers.py) | Calls the chosen model, retries temporary failures and switches providers if needed. |
| 8 | [ui/components/report](ui/components/report) | Renders the report and the sources tab. |
| 9 | [ui/lib/history.ts](ui/lib/history.ts) and [ui/lib/conversations.ts](ui/lib/conversations.ts) | Store guest history in session storage or signed-in history through Prisma. |

The browser sends research requests directly to FastAPI. The separate [Next.js routes](ui/app/api) handle Google sign-in, conversation storage, sharing and data export. The [Prisma schema](ui/prisma/schema.prisma) defines the database tables.

### Questions worth practicing

- **Why use a stream?** Research may take several seconds. One HTTP request carries progress updates, heartbeats and the final answer. A client that only wants the result can use `POST /research`.
- **When does Astera skip search?** Greetings get a direct response. A follow-up such as “Summarize this” uses the previous report. If the model asks for fresh evidence, the backend runs one targeted query and reads up to two pages.
- **Why use threads?** Search and page downloads spend much of their time waiting for network responses. Independent requests can overlap. Keeping the ranked order makes source numbers consistent.
- **How do you manage cost?** The [cache](backend/cache.py) holds up to 50 initial reports for ten minutes. Follow-ups and requests with personal keys skip it. The writer receives at most 10,500 characters of evidence. See [config.py](backend/config.py) for the limits.
- **What can go wrong?** An unreadable page still has its search snippet. An empty search stops the report. The ranking is a heuristic and a model can misinterpret evidence, so readers should check the linked sources. The cache and request limits are per Python process and reset on restart.

## Run locally

Use Python 3.11 and Node.js 22. Run the backend and frontend in separate terminals. Keep any existing environment files.

### Backend

From the project root, create a virtual environment and install the dependencies.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

Set `TAVILY_API_KEY` and at least one model key in `.env`. Leave unused keys blank. The priority is Groq, Gemini, Mistral, then OpenRouter. Model names can be overridden with `GROQ_MODEL`, `GEMINI_MODEL`, `MISTRAL_MODEL` or `OPENROUTER_MODEL`.

```sh
python api.py
```

Open [API docs](http://localhost:8000/docs) or [health check](http://localhost:8000/health). For a terminal-only report, run `python main.py`.

### Frontend

```sh
cd ui
npm ci
cp -n .env.example .env
openssl rand -base64 32
```

Put the generated value in `AUTH_SECRET` in `ui/.env`. The guest workflow uses browser storage. For Google sign-in and saved conversations, set the Google credentials and both PostgreSQL URLs. Register `http://localhost:3000/api/auth/callback/google` as the local callback. For a new, empty development database, run `npx prisma db push` from `ui/`.

```sh
npx prisma generate
npm run dev
```

Open [Astera](http://localhost:3000). Personal API keys entered in Settings are stored in browser local storage and sent to the backend for research. A shared link shows the conversation, including later follow-ups.

## Verify changes

From the root with the virtual environment active, run the offline tests. They replace external model, search and page requests with test data.

```sh
python -m unittest discover -v
cd ui
npm run lint
npm run build
```

For a manual check, research a topic, open Sources, ask for a summary, reload the tab and reopen the conversation. With a test account, also check renaming, pinning, sharing and deleting a conversation.

## Deploy

Use the root [Dockerfile](Dockerfile) and [Render configuration](render.yaml) for FastAPI. Set the backend environment variables on the host and use `/health` for health checks. Deploy `ui/` as the Next.js project, set its environment variables and update the Google callback URL for the deployed domain. Set `NEXT_PUBLIC_API_URL` to the backend URL and both `NEXT_PUBLIC_APP_URL` and `AUTH_URL` to the frontend URL before building. For a local production preview with `npm start`, make sure `AUTH_URL` includes the port you use.

[MIT license](LICENSE)
