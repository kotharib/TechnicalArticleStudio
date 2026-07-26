# ArticleGenerator

A production-ready AI article generation agent using LangChain, FastAPI, and React.

## Backend (Python/FastAPI)

1. Navigate to backend directory:
   ```powershell
   cd backend
   ```

2. Create a `.env` file with your OpenAI API key:
   ```powershell
   # Create .env file
   # OPENAI_API_KEY=your-key-here
   ```

3. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```

4. Start the API server:
   ```powershell
   uvicorn main:app --reload
   ```
   The API will be available at `http://localhost:8000` (or the next available port if 8000 is in use)

### Optional retrieval setup
- Set `CHROMA_PERSIST_DIR` to a local directory for Chroma vector persistence
- Set `USE_TAVILY=true`, `TAVILY_BASE_URL`, and `TAVILY_API_KEY` to enable Tavily retrieval
- Use `POST /ingest` to add documents to the retrieval store before generating articles

## Frontend (React/Node.js)

**Important:** Run these commands from the `frontend` directory, NOT from the backend!

1. Navigate to frontend directory (from project root):
   ```powershell
   cd frontend
   ```

2. Install dependencies:
   ```powershell
   npm install
   ```

3. Start the development server:
   ```powershell
   npm start
   ```
   The UI will be available at `http://localhost:3000`

## Quick Start

To run the complete application, you need two terminal windows:

**Terminal 1 (Backend):**
```powershell
cd backend
# Recommended: run from the backend folder (default port 8000)
# If port 8000 is occupied, specify a port using `--port`.
uvicorn main:app --reload --port 8000
# Alternative (run from project root without changing directories):
# uvicorn backend.main:app --reload --port 8000

### Quick cleanup (if you see port conflicts)
```powershell
# Find processes listening on port 8000 (Windows)
netstat -ano | findstr :8000
# Kill a hung process (replace <PID> with the process id from netstat)
Stop-Process -Id <PID> -Force
```
```

**Terminal 2 (Frontend):**
```powershell
cd frontend
npm start
```

Then open your browser to `http://localhost:3000`

## Functionality

- Description input
- Domain selector
- Professional / Creative mode
- Platform selector
- Include code examples checkbox
- Article preview and draft save
- Ethics and evaluation status
- Regenerate support
- Knowledge Base tab for document ingestion and management
- Retrieval-augmented generation (RAG) for accurate articles

## Notes

This implementation uses a structured LangChain prompt design with separate chains for article generation, ethics review, and evaluation. The system supports RAG via Chroma vector store and optional Tavily web retrieval for grounding articles in indexed knowledge.
