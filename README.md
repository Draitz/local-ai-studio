# Local AI Studio

**A small local web app that brings my AI tools together: start and stop ComfyUI and Ollama, talk an idea through with a local LLM prompt coach, then open the right ComfyUI workflow with one click.**

Everything stays on your machine. The studio binds to `127.0.0.1`, talks only to loopback services and never downloads models or queues renders on its own.

![Local AI Studio](docs/screenshot.png)

## Features

- **Service control:** start, stop and monitor ComfyUI and Ollama (optionally Open WebUI and a second ComfyUI for TripoSG 3D). Stopping is guarded: the studio refuses to stop ComfyUI while the queue is busy and verifies the process by executable, entry point, port and creation time before terminating anything.
- **Prompt coach:** chat with a local Ollama model to turn a rough idea (German or English) into a precise English image prompt. The conversation is kept in the browser across refreshes and model switches. Each model can have its own system prompt, sampling options and `keep_alive` setting.
- **Workflow library:** reads your own ComfyUI workflows from a folder, shows missing models and unusual save targets, and opens them in ComfyUI through its native template mechanism. Originals are never modified.
- **Quick access:** buttons for outputs, LoRAs, models, workflows, logs and config. Paths are fixed in config, so the browser can never open arbitrary folders.
- **Offline by default:** services start with offline environment flags (`HF_HUB_OFFLINE`, `OLLAMA_NO_CLOUD`, `--disable-api-nodes`, …).
- **Security basics:** per-session token for state-changing requests, origin checks, no redirects for local HTTP calls and size limits on every response.

## How it fits together

```text
 Browser ── http://127.0.0.1:8765 ──► Flask app (app.py)
                                        │
            ┌───────────────────────────┼─────────────────────────────┐
            ▼                           ▼                             ▼
   services.py                    prompt_coach.py               workflows.py
   start/stop/health              local_llm.py ──► Ollama       catalog + inspection
   PowerShell process guard       /api/chat                     ──► ComfyUI templates
```

It is the manual front end to my automated pipeline, [Local Asset Forge](https://github.com/Draitz/local-asset-forge).

## Setup (Windows)

The studio expects a workspace folder like this. Override the location with the `LOCAL_AI_WORKSPACE` environment variable.

```text
<workspace>/
├── apps/
│   ├── local-ai-studio/   ← this repository
│   └── comfyui/           ← your ComfyUI installation (with its own .venv)
├── models/
├── workflows/             ← your ComfyUI workflow JSON files
├── outputs/
└── logs/
```

```powershell
cd <workspace>\apps\local-ai-studio
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.\scripts\Start-Studio.ps1
```

Configuration lives in `config/`:

| File | Purpose |
|---|---|
| `paths.json` | Outputs, models, workflows and logs folders (`{workspace}` placeholder) |
| `services.json` | How each service is started and checked |
| `prompt_coach.json` | Ollama models for the prompt coach (default: `qwen3:8b`, `gemma3:12b`) |
| `workflow_registry.json` | Optional display names and categories for your workflows |

## Tests

```powershell
.venv\Scripts\python -m unittest discover -s tests
node tests\test_prompt_text_ui.cjs
```

The Python tests exercise the real PowerShell process guards and Windows paths, so they are meant to run on Windows. The UI tests run anywhere with Node.js.

## Tech

Python · Flask · vanilla JavaScript · PowerShell · Ollama HTTP API · ComfyUI

## License

[MIT](LICENSE)
