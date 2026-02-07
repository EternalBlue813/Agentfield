import os
from dotenv import load_dotenv
load_dotenv()

from agentfield import Agent, AIConfig
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from reasoners import g_tune

# Basic agent setup - works immediately
app = Agent(
    node_id="my-agent",
    agentfield_server="http://localhost:8080",
    version="1.0.0",
    dev_mode=True,
    # AI features enabled:
    ai_config=AIConfig(
        model="openrouter/arcee-ai/trinity-large-preview:free",  # LiteLLM auto-detects provider from model name
        api_key=os.getenv("AI_API_KEY", ""), 
        temperature=0.7,
    ),
)

# Include reasoners from separate file
app.include_router(g_tune)

# Static file serving
static_dir = Path(__file__).parent / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

@app.get("/")
async def serve_index():
    return FileResponse(static_dir / "index.html")


if __name__ == "__main__":
    # Auto-discover available port starting from 8000
    app.serve(auto_port=True, dev=True, reload=False)
